"""Corpus-grounded question answering with verify-gated promotion.

Design: ``docs/design/ask-loop.md``. Retrieval reuses the shipped lexical
rank (`search_corpus`), the answer is grounded-only with mandatory citations,
the write-time verify hook grounds its numbers against the retrieved bodies,
and ``save=True`` promotes a *clean* answer into the corpus as a first-class
insight -- invariant 8 ("verification gates re-ingestion") enforced in code:
any unsupported load-bearing claim refuses the promotion, never silently.
"""

# pyright: strict

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from distill._console import console
from distill.config import DistillConfig
from distill.library.paths import (
    ProvenanceFields,
    artifact_path,
    base_frontmatter,
    render_markdown_artifact,
    slugify_title,
    strip_frontmatter,
    tags_for,
    write_markdown_artifact,
)
from distill.llm import call as llm_call
from distill.llm.router import RouterConfig
from distill.pipeline._section_rank import (
    LeafSection,
    extract_section_span,
    rank_leaf_sections,
    split_leaf_sections,
)
from distill.pipeline.citation_refs import (
    artifact_citation_handles,
    citation_refusal_reason,
    extract_source_citations,
)
from distill.pipeline.costs import CostTracker, TokenUsage, estimate_ask_workflow_cost
from distill.pipeline.search import (
    MAX_SEARCH_QUERY_CHARS,
    SearchResult,
    append_section_xrefs,
    read_search_result,
    search_all_topics,
    search_all_topics_queries,
    search_corpus,
    search_corpus_queries,
)
from distill.pipeline.verify import (
    VerifyOutcome,
    entailment_checker_available,
    run_verify_hook,
    write_verified_artifact,
)
from distill.prompts.ask import ask_prompt
from distill.prompts.registry import PROMPT_IDS

__all__ = [
    "MAX_ASK_ANSWER_CHARS",
    "MAX_ASK_EXTRA_QUERIES",
    "MAX_ASK_QUESTION_CHARS",
    "AskResult",
    "ask_corpus",
    "fuse_search_results_rrf",
]

PROMPT_ID = PROMPT_IDS["ask"]
_TOP_K = 6
_MAX_SOURCE_CHARS = 6_000
MAX_ASK_EXTRA_QUERIES = 5
MAX_ASK_QUESTION_CHARS = 4_096
MAX_ASK_ANSWER_CHARS = 64_000
_RRF_K = 60
_RRF_PRIMARY_WEIGHT = 2.0
_RRF_VARIANT_WEIGHT = 1.0
_SAVE_VERIFIER_REFUSAL = (
    "save requires semantic verification; install distillr[entailment] and ensure "
    "the pinned local checker can load"
)


@dataclass(slots=True)
class AskResult:
    """Everything one ask run produced."""

    question: str
    answer_path: Path | None
    answer_text: str
    sources: list[str] = field(  # pyright: ignore[reportUnknownVariableType] -- default_factory=list reads as list[Unknown] under strict; the annotation is the real element type
        default_factory=list
    )  # artifact stems, cited order
    answer_refused_reason: str = ""
    saved_insight_path: Path | None = None
    save_refused_reason: str = ""
    no_coverage: bool = False
    estimated_cost: float | None = None
    queries_used: list[str] = field(  # pyright: ignore[reportUnknownVariableType] -- default_factory=list reads as list[Unknown] under strict; the annotation is the real element type
        default_factory=list
    )
    citation_sections: dict[str, str] = field(  # pyright: ignore[reportUnknownVariableType] -- default_factory=dict reads as dict[Unknown, Unknown] under strict; the annotation is the real type
        default_factory=dict
    )
    # Handles whose selected label was fully available in the bounded prompt,
    # or represents a pipeline-selected full-artifact/document-head sentinel.
    # This separate list does not change the exact receipt/CLI mapping.
    citation_sections_delivered: list[str] = field(  # pyright: ignore[reportUnknownVariableType]
        default_factory=list
    )


def _stem(rel_path: str) -> str:
    return Path(rel_path).stem


_SYNTHESIS_ARTIFACT_TYPES = frozenset({"synthesis", "corpus"})
_MAX_SYNTHESIS_SLOTS = 1


def _select_ask_results(results: list[SearchResult], *, limit: int) -> list[SearchResult]:
    """Keep up to ``limit`` hits while capping derived syntheses to at most one slot."""
    selected: list[SearchResult] = []
    synthesis_count = 0
    for hit in results:
        if hit.artifact_type in _SYNTHESIS_ARTIFACT_TYPES:
            if synthesis_count >= _MAX_SYNTHESIS_SLOTS:
                continue
            synthesis_count += 1
        selected.append(hit)
        if len(selected) >= limit:
            break
    return selected


def _origin_label(result: SearchResult) -> str:
    if result.origin == "derived" and result.artifact_type in _SYNTHESIS_ARTIFACT_TYPES:
        return "derived (topic synthesis)"
    return result.origin


_MAX_INTRO_CHARS = 800
_DOCUMENT_HEAD_LABEL = "document head"
_FULL_ARTIFACT_LABEL = "full artifact"


def _candidate_leaf_sections(body: str) -> tuple[LeafSection, ...]:
    """Return leaf sections eligible to win excerpt selection.

    When a document has ``##`` or deeper subheadings, exclude the leading
    level-1 title preamble because the 800-character intro prefix already
    preserves the title and receipt metadata.
    """
    sections = split_leaf_sections(body)
    if not sections:
        return ()
    if any(sec.level >= 2 for sec in sections):
        return tuple(sec for sec in sections if not (sec.level == 1 and sec.start_line == 0))
    return sections


def _best_matching_section(body: str, query: str) -> LeafSection | None:
    candidates = _candidate_leaf_sections(body)
    if not candidates:
        return None
    ranked = rank_leaf_sections(query, candidates, heading_tf_bonus=2, min_token_len=2)
    if not ranked or ranked[0][1] <= 0.0:
        return None
    return candidates[ranked[0][0]]


def _select_source_excerpt_details(
    body: str,
    question: str,
    *,
    max_chars: int = _MAX_SOURCE_CHARS,
    extra_queries: Sequence[str] = (),
) -> tuple[str, str, bool]:
    """Return excerpt, exact selected label, and whether that label is deliverable."""
    if len(body) <= max_chars:
        return body, _FULL_ARTIFACT_LABEL, True
    combined_query = " ".join(part for part in (question, *extra_queries) if part.strip())
    winner = _best_matching_section(body, combined_query)
    if winner is None:
        return body[:max_chars], _DOCUMENT_HEAD_LABEL, True

    lines = body.split("\n")
    primary = extract_section_span(lines, winner)
    focused, _ = append_section_xrefs(
        body,
        primary,
        primary_heading=winner.heading,
        max_xrefs=2,
    )

    intro = body[:_MAX_INTRO_CHARS].strip()
    prefix = (
        f"{intro}\n\n...\n\n"
        if intro and focused not in intro and not focused.startswith(intro[:120])
        else ""
    )
    # The first focused line is the original heading. A short normalized
    # label can follow a very long whitespace run, so label length alone does
    # not prove the heading survived the actual excerpt boundary.
    heading_line_chars = len(focused.partition("\n")[0])
    heading_delivered = len(prefix) + heading_line_chars <= max_chars
    return (prefix + focused)[:max_chars], winner.heading, heading_delivered


def _select_source_excerpt_with_section(
    body: str,
    question: str,
    *,
    max_chars: int = _MAX_SOURCE_CHARS,
    extra_queries: Sequence[str] = (),
) -> tuple[str, str]:
    """Return ``(excerpt, selected_section)`` using leaf-section BM25 plus cross-references."""
    excerpt, section, _delivered = _select_source_excerpt_details(
        body, question, max_chars=max_chars, extra_queries=extra_queries
    )
    return excerpt, section


def _select_source_excerpt(  # pyright: ignore[reportUnusedFunction] -- exercised directly by unit tests and #145 repro
    body: str, question: str, *, max_chars: int = _MAX_SOURCE_CHARS
) -> str:
    """Return a bounded excerpt, preferring the best-matching leaf section plus cross-references."""
    excerpt, _ = _select_source_excerpt_with_section(body, question, max_chars=max_chars)
    return excerpt


def _normalize_extra_queries(question: str, queries: Sequence[str] | None) -> tuple[str, ...]:
    """Validate, strip, and deduplicate optional caller-supplied lexical query variants."""
    if not queries:
        return ()
    seen = {question.strip().casefold()}
    cleaned: list[str] = []
    for raw in queries:
        item = raw.strip()
        if not item:
            continue
        if len(item) > MAX_SEARCH_QUERY_CHARS:
            raise ValueError(f"query variant exceeds {MAX_SEARCH_QUERY_CHARS} characters")
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
        if len(cleaned) >= MAX_ASK_EXTRA_QUERIES:
            break
    return tuple(cleaned)


def fuse_search_results_rrf(
    ranked_lists: Sequence[tuple[float, Sequence[SearchResult]]],
    *,
    k: int = _RRF_K,
    limit: int = _TOP_K + 3,
) -> list[SearchResult]:
    """Fuse weighted search result lists with deterministic reciprocal rank fusion."""
    scores: dict[str, float] = {}
    first_seen: dict[str, SearchResult] = {}
    for weight, results in ranked_lists:
        if weight <= 0.0:
            continue
        for rank, hit in enumerate(results, start=1):
            scores[hit.path] = scores.get(hit.path, 0.0) + weight / (k + rank)
            if hit.path not in first_seen:
                first_seen[hit.path] = hit
    ordered_paths = sorted(scores, key=lambda path: (-scores[path], path))
    return [first_seen[path] for path in ordered_paths[:limit]]


def _run_corpus_search(
    config: DistillConfig, topic: str, query: str, *, limit: int
) -> list[SearchResult]:
    return (
        search_all_topics(config, query, limit=limit)
        if topic == "all"
        else search_corpus(config, topic, query, limit=limit)
    )


def _record_delivered_section(
    delivered_section_handles: set[str] | None,
    stem: str,
    heading_delivered: bool,
    handle_counts: Counter[str],
) -> None:
    if delivered_section_handles is not None and heading_delivered and handle_counts[stem] == 1:
        delivered_section_handles.add(stem)


def _gather_sources(
    config: DistillConfig,
    topic: str,
    question: str,
    *,
    extra_queries: Sequence[str] = (),
    origins: dict[str, str] | None = None,
    paths: dict[str, str] | None = None,
    sections: dict[str, str] | None = None,
    delivered_section_handles: set[str] | None = None,
    snapshots: list[SearchResult] | None = None,
    source_receipts: list[tuple[str, str]] | None = None,
) -> tuple[list[str], str, str]:
    """Retrieve top-K artifacts; return (stems, prompt block, concatenated receipt)."""
    search_limit = _TOP_K + 3
    if extra_queries:
        all_queries = [question, *extra_queries]
        grouped_hits = (
            search_all_topics_queries(config, all_queries, limit=search_limit)
            if topic == "all"
            else search_corpus_queries(config, topic, all_queries, limit=search_limit)
        )
        ranked_lists: list[tuple[float, Sequence[SearchResult]]] = [
            (_RRF_PRIMARY_WEIGHT, grouped_hits[0])
        ]
        for variant_hits in grouped_hits[1:]:
            ranked_lists.append((_RRF_VARIANT_WEIGHT, variant_hits))
        raw_results = fuse_search_results_rrf(ranked_lists, k=_RRF_K, limit=search_limit)
    else:
        raw_results = _run_corpus_search(config, topic, question, limit=search_limit)
    results = _select_ask_results(raw_results, limit=_TOP_K)
    stems: list[str] = []
    blocks: list[str] = []
    receipt_parts: list[str] = []
    handles = artifact_citation_handles(result.path for result in results)
    handle_counts = Counter(handles.values())
    for r in results:
        content = read_search_result(config, r)
        if content is None:
            continue
        body = strip_frontmatter(content)
        body, chosen_section, heading_delivered = _select_source_excerpt_details(
            body, question, max_chars=_MAX_SOURCE_CHARS, extra_queries=extra_queries
        )
        stem = handles[r.path]
        stems.append(stem)
        if origins is not None:
            origins[stem] = r.origin
        if paths is not None:
            paths[stem] = r.path
        if sections is not None:
            sections[stem] = chosen_section
        _record_delivered_section(delivered_section_handles, stem, heading_delivered, handle_counts)
        if snapshots is not None:
            snapshots.append(r)
        if source_receipts is not None:
            source_receipts.append((stem, body))
        blocks.append(f"[{stem}]\nArtifact: {r.path}\nOrigin: {_origin_label(r)}\n{body}")
        receipt_parts.append(body)
    return stems, "\n\n---\n\n".join(blocks), "\n\n".join(receipt_parts)


def _ask_workflow_budget_usd(config: DistillConfig) -> float | None:
    return config.workflow_budget_usd("ask")


def _enforce_ask_projected_budget(
    config: DistillConfig,
    *,
    source_chars: int,
    question_chars: int,
    router_config: RouterConfig,
) -> float:
    from distill.pipeline.costs import ProjectedBudgetExceededError

    projected = estimate_ask_workflow_cost(
        source_chars,
        question_chars=question_chars,
        router_config=router_config,
    )
    budget = _ask_workflow_budget_usd(config)
    if budget is None:
        return projected
    if projected > budget:
        raise ProjectedBudgetExceededError(projected, budget)
    return projected


def _save_verifier_refusal(save: bool) -> str:
    if not save or entailment_checker_available():
        return ""
    return _SAVE_VERIFIER_REFUSAL


def _promote_verified_answer(
    result: AskResult,
    outcome: VerifyOutcome | None,
    *,
    insight_dir: Path,
    slug: str,
    answer_md: str,
    question: str,
    topic: str,
    model: str,
    cited_sources: list[str],
) -> None:
    """Promote one answer only after complete strict semantic verification.

    The verification sidecar is committed first. Corpus discovery can therefore
    never observe a newly promoted insight whose verification record failed to
    reach durable storage.
    """
    if outcome is None:
        result.save_refused_reason = "verify strict: required semantic verification did not run"
        return
    if outcome.refused:
        result.save_refused_reason = outcome.summary_line
        return
    insight_path = artifact_path(insight_dir, "insights", identity=slug)
    frontmatter = base_frontmatter(
        artifact_type="insights",
        title=question,
        topic=topic,
        source="distill-answer",
        source_id=slug,
        tags=tags_for(topic, "answer"),
        synthesis_scope="derived-answer",
        extra={
            "question": question,
            "cited_sources": cited_sources,
            "verification_required": True,
        },
        provenance=ProvenanceFields(
            model=model,
            model_version=model,
            temperature=0.0,
            prompt_id=PROMPT_ID,
        ),
    )
    promoted_content = render_markdown_artifact(
        "insights",
        answer_md,
        frontmatter=frontmatter,
    )
    write_verified_artifact(
        insight_dir,
        insight_path,
        promoted_content,
        outcome=outcome,
        verify_identity=slug,
        source_name="(retrieved corpus excerpts)",
    )
    result.saved_insight_path = insight_path


def ask_corpus(
    question: str,
    *,
    topic: str,
    config: DistillConfig,
    save: bool = False,
    tracker: CostTracker | None = None,
    queries: Sequence[str] | None = None,
) -> AskResult:
    """Answer *question* from *topic*'s corpus; optionally promote the answer."""
    extra_queries = _normalize_extra_queries(question, queries)
    queries_used = [question, *extra_queries]
    origins: dict[str, str] = {}
    paths: dict[str, str] = {}
    sections: dict[str, str] = {}
    delivered_section_handles: set[str] = set()
    snapshots: list[SearchResult] = []
    source_receipts: list[tuple[str, str]] = []
    stems, sources_block, receipt = _gather_sources(
        config,
        topic,
        question,
        extra_queries=extra_queries,
        origins=origins,
        paths=paths,
        sections=sections,
        delivered_section_handles=delivered_section_handles,
        snapshots=snapshots,
        source_receipts=source_receipts,
    )
    if not stems:
        return AskResult(
            question=question,
            answer_path=None,
            answer_text="",
            no_coverage=True,
            queries_used=queries_used,
        )
    rc = RouterConfig()
    projected_cost = _enforce_ask_projected_budget(
        config,
        source_chars=len(sources_block),
        question_chars=len(question),
        router_config=rc,
    )
    save_refusal = (
        "cross-topic answers cannot be promoted into a single topic; pass a specific --topic to use --save"
        if save and topic == "all"
        else _save_verifier_refusal(save)
    )
    if save_refusal:
        return AskResult(
            question=question,
            answer_path=None,
            answer_text="",
            save_refused_reason=save_refusal,
            estimated_cost=projected_cost,
        )
    response = llm_call(
        rc,
        workload_tag="qa",
        prompt=ask_prompt(topic=topic, question=question, sources_block=sources_block),
        call_type="ask",
        usage_tracker=tracker,
    )
    if tracker is not None:
        tracker.record(TokenUsage.from_response(response, call_type="ask"))
    answer = response.text.strip()
    if any(read_search_result(config, snapshot) is None for snapshot in snapshots):
        refusal = "retrieved artifacts changed during answer generation; nothing was written"
        return AskResult(
            question=question,
            answer_path=None,
            answer_text=answer[:MAX_ASK_ANSWER_CHARS],
            answer_refused_reason=refusal,
            save_refused_reason=refusal if save else "",
            estimated_cost=projected_cost,
        )
    if len(answer) > MAX_ASK_ANSWER_CHARS:
        refusal = f"answer exceeds the {MAX_ASK_ANSWER_CHARS}-character artifact limit"
        return AskResult(
            question=question,
            answer_path=None,
            answer_text=answer[:MAX_ASK_ANSWER_CHARS],
            answer_refused_reason=refusal,
            save_refused_reason=refusal if save else "",
            estimated_cost=projected_cost,
        )
    answer_citations = extract_source_citations(answer)
    cited = [citation for citation in answer_citations if citation in stems]
    cited_sections = {s: sections[s] for s in cited if s in sections}
    cited_delivered = [s for s in cited if s in delivered_section_handles]
    if _looks_like_no_coverage(answer):
        refusal = "answer states the corpus does not cover the question; nothing to write"
        return AskResult(
            question=question,
            answer_path=None,
            answer_text=answer,
            sources=cited,
            answer_refused_reason=refusal,
            save_refused_reason=refusal if save else "",
            estimated_cost=projected_cost,
            queries_used=queries_used,
            citation_sections=cited_sections,
            citation_sections_delivered=cited_delivered,
        )
    citation_refusal = citation_refusal_reason(
        answer_citations,
        cited,
        stems,
        subject="answer",
        action="write",
    )
    if citation_refusal:
        return AskResult(
            question=question,
            answer_path=None,
            answer_text=answer,
            sources=cited,
            answer_refused_reason=citation_refusal,
            save_refused_reason=citation_refusal if save else "",
            estimated_cost=projected_cost,
            queries_used=queries_used,
            citation_sections=cited_sections,
            citation_sections_delivered=cited_delivered,
        )

    slug = slugify_title(question, source_id="ask")
    answers_dir = (
        (config.library_dir / "answers")
        if topic == "all"
        else (config.topic_dir(topic) / "answers")
    )
    answer_md = "\n".join(
        [
            f"# {question}",
            "",
            answer,
            "",
            "## Sources",
            "",
            *(
                f"- [[{s if _stem(paths[s]) == s else paths[s].removesuffix('.md') + '|' + s}]] (origin: {origins.get(s, 'unknown')})"
                for s in (cited or stems)
            ),
            "",
            "Citation identities and origin do not prove semantic support. Default verification checks numeric tokens; prose requires the optional semantic checker.",
            "",
        ]
    )
    answer_path = write_markdown_artifact(
        answers_dir,
        "answer",
        answer_md,
        identity=slug,
        frontmatter=base_frontmatter(
            artifact_type="answer",
            title=question,
            topic=topic,
            source="distill-answer",
            source_id=slug,
            tags=tags_for(topic, "answer"),
            extra={
                "question": question,
                "retrieval_queries": queries_used,
                "cited_sources": cited or stems,
                "citation_origins": {s: origins.get(s, "unknown") for s in cited or stems},
                "citation_paths": {s: paths[s] for s in cited or stems},
                "citation_sections": {s: sections[s] for s in (cited or stems) if s in sections},
            },
            provenance=ProvenanceFields(
                model=response.model,
                model_version=response.model,
                temperature=0.0,
                prompt_id=PROMPT_ID,
            ),
        ),
    )
    result = AskResult(
        question=question,
        answer_path=answer_path,
        answer_text=answer,
        sources=cited or stems,
        estimated_cost=projected_cost,
        queries_used=queries_used,
        citation_sections={s: sections[s] for s in (cited or stems) if s in sections},
        citation_sections_delivered=[s for s in (cited or stems) if s in delivered_section_handles],
    )

    # Verify the artifact that will be written or promoted, including the
    # question heading, not only the raw model span.
    outcome = run_verify_hook(
        answers_dir,
        answer_md,
        receipt,
        mode="strict" if save else "warn",
        identity=slug,
        insight_name=answer_path.name,
        source_name="(retrieved corpus excerpts)",
        require_entailment=save,
        source_receipts=source_receipts or None,
    )
    if outcome is not None:
        style = "red" if save else "yellow"
        console.print(f"  [{style}]{outcome.summary_line}[/{style}]")

    if not save:
        return result

    # Promotion is strict by definition. The answer and its sidecar remain
    # inspectable when any numeric or semantic gate refuses re-ingestion.
    insight_dir = answers_dir / slug
    _promote_verified_answer(
        result,
        outcome,
        insight_dir=insight_dir,
        slug=slug,
        answer_md=answer_md,
        question=question,
        topic=topic,
        model=response.model,
        cited_sources=cited or stems,
    )
    return result


_NO_COVERAGE_RE = re.compile(
    r"corpus does not cover|corpus doesn'?t cover|not covered by (the|this) corpus",
    re.IGNORECASE,
)


def _looks_like_no_coverage(answer: str) -> bool:
    """Cheap guard: don't promote an answer whose substance is 'no coverage'."""
    head = answer[:300]
    return bool(_NO_COVERAGE_RE.search(head))
