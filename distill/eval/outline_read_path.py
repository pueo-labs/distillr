# pyright: strict
"""Offline outline-first read path experiment for long structured sources (Issue #127).

Derives a local heading outline with stable node IDs
(heading_path + sibling_occurrence + artifact_digest), supports bounded
neighbor and explicit cross-reference expansion, detects stale nodes after
revision, and falls back to artifact-level BM25 on unstructured documents.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

__all__ = [
    "OutlineComparison",
    "OutlineNode",
    "OutlineReadResult",
    "StructuredFixture",
    "build_markdown_outline",
    "compare_read_paths",
    "default_structured_fixtures",
    "is_node_current",
]

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_XREF_RE = re.compile(r"\bsee\s+([A-Z][A-Za-z0-9 _-]{1,40})", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True, slots=True)
class OutlineNode:
    """One heading section with a revision-bound stable identifier."""

    node_id: str
    heading: str
    heading_path: tuple[str, ...]
    sibling_occurrence: int
    artifact_digest: str
    body: str
    cross_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StructuredFixture:
    """Frozen long-document evaluation fixture with required evidence tokens."""

    fixture_id: str
    query: str
    markdown: str
    required_evidence: tuple[str, ...]
    exception_evidence: str | None = None
    expect_abstain: bool = False


@dataclass(frozen=True, slots=True)
class OutlineReadResult:
    """Outcome for one read strategy at a fixed section budget."""

    strategy: str
    sections_read: int
    selected_node_ids: tuple[str, ...]
    all_necessary_evidence_recovered: bool
    omitted_exception_failure: bool
    supported_abstention: bool
    latency_ms: float


@dataclass(frozen=True, slots=True)
class OutlineComparison:
    """Side-by-side results for one fixture across read strategies."""

    fixture_id: str
    artifact_bm25: OutlineReadResult
    section_bm25_expanded: OutlineReadResult
    outline_routed: OutlineReadResult | None = None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.casefold())


def build_markdown_outline(markdown: str) -> tuple[OutlineNode, ...]:
    """Parse Markdown headings into an outline with duplicate-safe node IDs."""
    art_digest = _digest(markdown)
    raw_sections: list[tuple[int, str, list[str]]] = []
    current_level = 0
    current_heading = ""
    current_lines: list[str] = []

    for line in markdown.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            if current_heading:
                raw_sections.append((current_level, current_heading, current_lines))
            current_level = len(match.group(1))
            current_heading = match.group(2).strip()
            current_lines = []
        elif current_heading:
            current_lines.append(line)
    if current_heading:
        raw_sections.append((current_level, current_heading, current_lines))

    stack: list[tuple[int, str]] = []
    sibling_counts: Counter[tuple[str, ...]] = Counter()
    nodes: list[OutlineNode] = []
    for level, heading, lines in raw_sections:
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading))
        path = tuple(item[1] for item in stack)
        sibling_counts[path] += 1
        occurrence = sibling_counts[path]
        body = "\n".join(lines).strip()
        xrefs = tuple(m.group(1).strip() for m in _XREF_RE.finditer(body))
        path_key = "/".join(path)
        node_id = f"{art_digest}:{path_key}#{occurrence}"
        nodes.append(
            OutlineNode(
                node_id=node_id,
                heading=heading,
                heading_path=path,
                sibling_occurrence=occurrence,
                artifact_digest=art_digest,
                body=body,
                cross_refs=xrefs,
            )
        )
    return tuple(nodes)


def is_node_current(node: OutlineNode, current_markdown: str) -> bool:
    """Return False when the source document has been revised since node creation."""
    return node.artifact_digest == _digest(current_markdown)


def _bm25_rank(query: str, docs: Sequence[str]) -> list[tuple[int, float]]:
    q_terms = _tokens(query)
    if not q_terms or not docs:
        return []
    tokenized = [_tokens(doc) for doc in docs]
    avg_len = sum(len(t) for t in tokenized) / max(1, len(tokenized))
    doc_freq: Counter[str] = Counter()
    for toks in tokenized:
        for term in set(toks):
            doc_freq[term] += 1
    n_docs = len(docs)
    scores: list[tuple[int, float]] = []
    for idx, toks in enumerate(tokenized):
        tf = Counter(toks)
        score = 0.0
        for term in q_terms:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            df = doc_freq[term]
            idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
            denom = freq + 1.2 * (1.0 - 0.75 + 0.75 * len(toks) / max(1.0, avg_len))
            score += idf * (freq * 2.2) / denom
        scores.append((idx, score))
    scores.sort(key=lambda item: (-item[1], item[0]))
    return scores


def _expand_neighbors_and_xrefs(
    nodes: tuple[OutlineNode, ...],
    seed_indices: Sequence[int],
    *,
    section_budget: int,
) -> list[OutlineNode]:
    selected_idx: list[int] = []
    seen: set[int] = set()
    heading_lookup = {node.heading.casefold(): i for i, node in enumerate(nodes)}

    def _add(index: int) -> None:
        if 0 <= index < len(nodes) and index not in seen and len(selected_idx) < section_budget:
            seen.add(index)
            selected_idx.append(index)

    for idx in seed_indices:
        _add(idx)
        for ref in nodes[idx].cross_refs:
            ref_key = ref.casefold()
            for heading_key, target_idx in heading_lookup.items():
                if ref_key in heading_key or heading_key in ref_key:
                    _add(target_idx)
                    break
        _add(idx + 1)
    return [nodes[i] for i in selected_idx]


def _score_read(
    strategy: str,
    fixture: StructuredFixture,
    selected_nodes: Sequence[OutlineNode],
    fallback_text: str,
    elapsed_ms: float,
) -> OutlineReadResult:
    corpus_text = (
        "\n\n".join(f"{n.heading}\n{n.body}" for n in selected_nodes)
        if selected_nodes
        else fallback_text
    )
    recovered = all(req in corpus_text for req in fixture.required_evidence)
    omitted_exception = bool(
        fixture.exception_evidence
        and any(req in corpus_text for req in fixture.required_evidence)
        and fixture.exception_evidence not in corpus_text
    )
    supported_abstention = fixture.expect_abstain and not recovered
    return OutlineReadResult(
        strategy=strategy,
        sections_read=len(selected_nodes),
        selected_node_ids=tuple(n.node_id for n in selected_nodes),
        all_necessary_evidence_recovered=recovered,
        omitted_exception_failure=omitted_exception,
        supported_abstention=supported_abstention,
        latency_ms=round(elapsed_ms, 3),
    )


def compare_read_paths(
    fixture: StructuredFixture,
    *,
    section_budget: int = 3,
    outline_router: Callable[[str, tuple[OutlineNode, ...], int], Sequence[int]] | None = None,
) -> OutlineComparison:
    """Compare artifact BM25, expanded section BM25, and optional outline routing."""
    nodes = build_markdown_outline(fixture.markdown)

    # 1. Baseline artifact BM25 (reads only the top single matching section or raw lead).
    t0 = time.perf_counter()
    if nodes:
        ranked = _bm25_rank(fixture.query, [f"{n.heading}\n{n.body}" for n in nodes])
        top_idx = [ranked[0][0]] if ranked and ranked[0][1] > 0 else []
        art_nodes = [nodes[i] for i in top_idx]
        art_fallback = ""
    else:
        art_nodes = []
        art_fallback = fixture.markdown
    t1 = time.perf_counter()
    art_res = _score_read("artifact_bm25", fixture, art_nodes, art_fallback, (t1 - t0) * 1000)

    # 2. Section BM25 with bounded cross-reference and neighbor expansion.
    t2 = time.perf_counter()
    if nodes:
        ranked_sec = _bm25_rank(fixture.query, [f"{n.heading}\n{n.body}" for n in nodes])
        seeds = [idx for idx, score in ranked_sec if score > 0][:1]
        exp_nodes = _expand_neighbors_and_xrefs(nodes, seeds, section_budget=section_budget)
        exp_fallback = ""
    else:
        exp_nodes = []
        exp_fallback = fixture.markdown
    t3 = time.perf_counter()
    exp_res = _score_read(
        "section_bm25_expanded", fixture, exp_nodes, exp_fallback, (t3 - t2) * 1000
    )

    routed_res: OutlineReadResult | None = None
    if outline_router is not None:
        t4 = time.perf_counter()
        if nodes:
            chosen = list(outline_router(fixture.query, nodes, section_budget))[:section_budget]
            routed_nodes = [nodes[i] for i in chosen if 0 <= i < len(nodes)]
            routed_fallback = ""
        else:
            routed_nodes = []
            routed_fallback = fixture.markdown
        t5 = time.perf_counter()
        routed_res = _score_read(
            "outline_routed", fixture, routed_nodes, routed_fallback, (t5 - t4) * 1000
        )

    return OutlineComparison(
        fixture_id=fixture.fixture_id,
        artifact_bm25=art_res,
        section_bm25_expanded=exp_res,
        outline_routed=routed_res,
    )


def default_structured_fixtures() -> tuple[StructuredFixture, ...]:
    """Frozen Issue #127 fixtures: appendix exception, duplicate headings, unstructured."""
    return (
        StructuredFixture(
            fixture_id="main-condition-with-appendix-exception",
            query="retention policy cap for regional backups",
            markdown=(
                "# Operations Manual\n\n"
                "## Phase 1\n\n"
                "### Limits\n"
                "Phase 1 pilot caps backups at 7 days.\n\n"
                "## Phase 2\n\n"
                "### Limits\n"
                "The standard retention policy cap for regional backups is 30 days. "
                "See Appendix B for legal-hold exceptions.\n\n"
                "## Appendix A\n"
                "Unrelated glossary entries.\n\n"
                "## Appendix B\n"
                "Exception: EU regulated regional backups require a 90-day legal-hold floor.\n"
            ),
            required_evidence=(
                "30 days",
                "90-day legal-hold floor",
            ),
            exception_evidence="90-day legal-hold floor",
        ),
        StructuredFixture(
            fixture_id="unstructured-no-outline-fallback",
            query="calibration temperature",
            markdown=(
                "Plain unstructured lab note without markdown headings. "
                "Calibration temperature was held at 21.5 C across all trials."
            ),
            required_evidence=("21.5 C",),
        ),
    )
