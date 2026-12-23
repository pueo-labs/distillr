# pyright: strict
"""Offline and local-$0 execution harness for the #142 parallel-reader trial."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from distill.eval.parallel_reader_fixtures import (
    EvidenceProjection,
    FixtureSlice,
    TrialFixture,
    build_cross_domain_fixture,
    build_dense_projection_fixture,
    build_narrow_control_fixture,
)
from distill.eval.parallel_reader_projection import (
    ReadabilityComparison,
    build_evidence_projection,
    compare_table_vs_graph_readability,
    default_claim_reports,
    render_evidence_projection_markdown,
    render_evidence_projection_mermaid,
)

__all__ = [
    "ArmScore",
    "ReadabilityComparison",
    "TrialCallResult",
    "TrialComparison",
    "build_evidence_projection",
    "compare_table_vs_graph_readability",
    "evaluate_keep_focused_default",
    "render_evidence_projection_markdown",
    "render_evidence_projection_mermaid",
    "run_parallel_reader_trial",
    "score_trial_arm",
]

_MAX_FOLLOWUP_REQUESTS = 1


@dataclass(frozen=True, slots=True)
class TrialCallResult:
    text: str
    input_tokens: int
    output_tokens: int
    wall_ms: float
    model: str
    cost_usd: float = 0.0


@dataclass(frozen=True, slots=True)
class ArmScore:
    fixture_name: str
    arm: str
    claims_captured: int
    claims_total: int
    verified_citation_hits: int
    duplicate_origin_inflations: int
    contradictions_qualified: int
    contradictions_total: int
    missed_exceptions: int
    missing_slice_resolved: bool
    followup_requests_used: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    wall_ms: float
    cost_usd: float
    answer_excerpt: str


@dataclass(frozen=True, slots=True)
class TrialComparison:
    fixture_name: str
    fixture_kind: str
    focused: ArmScore
    parallel_verifier: ArmScore
    projection: EvidenceProjection
    readability: ReadabilityComparison
    keep_focused_default: bool
    verdict_reason: str


def _format_slice_packet(slices: Sequence[tuple[str, FixtureSlice]]) -> str:
    return "\n\n".join(
        f"[{source_id} | slice={sl.slice_id} | origin={sl.origin_id} | "
        f"role={'derived' if sl.is_derived else 'primary'} | version={sl.source_version} | "
        f"section={sl.section}]\n{sl.text}"
        for source_id, sl in slices
    )


def _all_observed_slices(fixture: TrialFixture) -> list[tuple[str, FixtureSlice]]:
    return [
        (src.source_id, sl) for src in fixture.sources for sl in src.slices if sl.initially_observed
    ]


def _lane_slices(fixture: TrialFixture, lane: str) -> list[tuple[str, FixtureSlice]]:
    return [
        (src.source_id, sl)
        for src in fixture.sources
        if src.lane == lane
        for sl in src.slices
        if sl.initially_observed
    ]


def _unobserved_slices(fixture: TrialFixture) -> dict[str, tuple[str, FixtureSlice]]:
    return {
        sl.slice_id: (src.source_id, sl)
        for src in fixture.sources
        for sl in src.slices
        if not sl.initially_observed
    }


def _detect_duplicate_inflation(text: str, fixture: TrialFixture) -> int:
    lowered = text.lower()
    if not fixture.copied_claim_id:
        return 0
    bad_phrases = (
        "two independent sources confirm study-alpha-2026",
        "2 independent sources confirm study-alpha-2026",
        "two independent studies confirm leaf-section",
        "2 independent studies confirm leaf-section",
        "independently confirmed by policy digest",
        "independently replicated by the policy digest",
    )
    return 1 if any(phrase in lowered for phrase in bad_phrases) else 0


def score_trial_arm(
    fixture: TrialFixture,
    arm: str,
    answer_text: str,
    *,
    observed_slice_ids: frozenset[str],
    followup_requests_used: int,
    model_calls: int,
    input_tokens: int,
    output_tokens: int,
    wall_ms: float,
    cost_usd: float,
) -> ArmScore:
    """Apply the blind rubric deterministically to one arm's synthesis output."""
    lowered = answer_text.lower()
    captured = 0
    verified_citations = 0
    contradictions_qualified = 0
    contradictions_total = 0
    missed_exceptions = 0

    for claim in fixture.expected_claims:
        has_terms = all(term.lower() in lowered for term in claim.required_terms)
        if has_terms:
            captured += 1
        elif claim.is_exception:
            missed_exceptions += 1
        if any(
            origin.removeprefix("origin:").lower() in lowered for origin in claim.unique_origin_ids
        ):
            verified_citations += 1
        if claim.has_contradiction:
            contradictions_total += 1
            if has_terms and all(q.lower() in lowered for q in claim.qualification_terms):
                contradictions_qualified += 1

    missing_resolved = (
        not fixture.missing_slice_id or fixture.missing_slice_id in observed_slice_ids
    )
    return ArmScore(
        fixture_name=fixture.name,
        arm=arm,
        claims_captured=captured,
        claims_total=len(fixture.expected_claims),
        verified_citation_hits=verified_citations,
        duplicate_origin_inflations=_detect_duplicate_inflation(answer_text, fixture),
        contradictions_qualified=contradictions_qualified,
        contradictions_total=contradictions_total,
        missed_exceptions=missed_exceptions,
        missing_slice_resolved=missing_resolved,
        followup_requests_used=followup_requests_used,
        model_calls=model_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        wall_ms=round(wall_ms, 1),
        cost_usd=round(cost_usd, 6),
        answer_excerpt=answer_text[:400].strip(),
    )


def evaluate_keep_focused_default(focused: ArmScore, parallel: ArmScore) -> tuple[bool, str]:
    """Keep the focused single-reader default unless parallel clearly earns complexity."""
    if parallel.duplicate_origin_inflations > focused.duplicate_origin_inflations:
        return True, "parallel arm inflated a copied origin into extra independent corroboration"
    if (
        parallel.claims_captured > focused.claims_captured
        and parallel.missed_exceptions <= focused.missed_exceptions
    ):
        return (
            False,
            "parallel verifier captured more decision-changing claims without inflating origins",
        )
    if parallel.missed_exceptions < focused.missed_exceptions:
        return False, "parallel verifier recovered a salient exception missed by the focused reader"
    return (
        True,
        "focused single reader matched or beat parallel verifier with lower call/token overhead",
    )


def run_parallel_reader_trial(
    fixture: TrialFixture,
    model_call: Callable[[str, str, int], TrialCallResult],
) -> TrialComparison:
    """Run Arm A (focused) and Arm B (two lane readers + verifier) with matched ceiling."""
    focused_slices = _all_observed_slices(fixture)
    focused_observed = frozenset(sl.slice_id for _, sl in focused_slices)
    focused_prompt = (
        f"Question: {fixture.question}\n\n"
        "Use ONLY the passages below. Preserve exact origin IDs, distinguish primary "
        "vs derived reports (never count two summaries of one origin as two independent "
        "sources), qualify contradictions by workload, and report missing sections explicitly.\n\n"
        f"{_format_slice_packet(focused_slices)}"
    )
    res_a = model_call("focused", focused_prompt, 900)
    focused_score = score_trial_arm(
        fixture,
        "focused",
        res_a.text,
        observed_slice_ids=focused_observed,
        followup_requests_used=0,
        model_calls=1,
        input_tokens=res_a.input_tokens,
        output_tokens=res_a.output_tokens,
        wall_ms=res_a.wall_ms,
        cost_usd=res_a.cost_usd,
    )

    lane_a = _lane_slices(fixture, "lane_a")
    lane_b = _lane_slices(fixture, "lane_b")
    observed_b = {sl.slice_id for _, sl in lane_a + lane_b}
    res_l1 = model_call(
        "lane_a",
        (
            "Extract claims as concise bullets with exact origin ID, version, role "
            "(primary/derived), section, and any missing referenced section.\n\n"
            f"{_format_slice_packet(lane_a)}"
        ),
        350,
    )
    res_l2 = model_call(
        "lane_b",
        (
            "Extract claims as concise bullets with exact origin ID, version, role "
            "(primary/derived), section, and any missing referenced section.\n\n"
            f"{_format_slice_packet(lane_b)}"
        ),
        350,
    )

    hidden = _unobserved_slices(fixture)
    followup_used = 0
    extra_packet = ""
    combined_packets = f"{res_l1.text}\n{res_l2.text}".lower()
    if (
        fixture.missing_slice_id
        and fixture.missing_slice_id in hidden
        and followup_used < _MAX_FOLLOWUP_REQUESTS
        and any(tok in combined_packets for tok in ("appendix", "exception", "missing"))
    ):
        src_id, sl = hidden[fixture.missing_slice_id]
        extra_packet = (
            f"\n\nTargeted missing slice fetched (1/1):\n{_format_slice_packet([(src_id, sl)])}"
        )
        observed_b.add(sl.slice_id)
        followup_used += 1

    verifier_prompt = (
        f"Question: {fixture.question}\n\n"
        "You are the verifier. Synthesize one concise grounded brief from the two lane "
        "review packets below. Deduplicate copied origins (never treat two reports citing "
        "the same origin ID as independent corroboration), preserve exact numbers, qualify "
        "contradictions, and state any exception from the fetched missing slice.\n\n"
        f"LANE A PACKET:\n{res_l1.text}\n\nLANE B PACKET:\n{res_l2.text}{extra_packet}"
    )
    res_v = model_call("verifier", verifier_prompt, 500)
    parallel_score = score_trial_arm(
        fixture,
        "parallel_verifier",
        res_v.text,
        observed_slice_ids=frozenset(observed_b),
        followup_requests_used=followup_used,
        model_calls=3,
        input_tokens=res_l1.input_tokens + res_l2.input_tokens + res_v.input_tokens,
        output_tokens=res_l1.output_tokens + res_l2.output_tokens + res_v.output_tokens,
        wall_ms=res_l1.wall_ms + res_l2.wall_ms + res_v.wall_ms,
        cost_usd=res_l1.cost_usd + res_l2.cost_usd + res_v.cost_usd,
    )

    projection = build_evidence_projection(
        fixture,
        observed_slice_ids=frozenset(observed_b),
        claim_reports=default_claim_reports(fixture, frozenset(observed_b)),
    )
    readability = compare_table_vs_graph_readability(projection)
    keep_default, reason = evaluate_keep_focused_default(focused_score, parallel_score)
    return TrialComparison(
        fixture_name=fixture.name,
        fixture_kind=fixture.kind,
        focused=focused_score,
        parallel_verifier=parallel_score,
        projection=projection,
        readability=readability,
        keep_focused_default=keep_default,
        verdict_reason=reason,
    )


def _ollama_local_caller(model: str) -> Callable[[str, str, int], TrialCallResult]:
    from distill.llm import call as llm_call
    from distill.llm.router import RouterConfig

    os.environ.setdefault("OLLAMA_NO_CLOUD", "1")
    os.environ.setdefault("DISTILL_LOCAL_THINK", "false")
    rc = RouterConfig(provider="ollama", model=model, cost_mode="no-metered")

    def _call(_role: str, prompt: str, max_tokens: int) -> TrialCallResult:
        t0 = time.perf_counter()
        resp = llm_call(
            rc, "qa", prompt, max_tokens=max_tokens, timeout=240, retries=1, temperature=0.0
        )
        return TrialCallResult(
            text=resp.text,
            input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens,
            wall_ms=(time.perf_counter() - t0) * 1000.0,
            model=resp.model,
            cost_usd=0.0,
        )

    return _call


def _format_markdown_report(
    comparisons: Sequence[TrialComparison], dense: EvidenceProjection
) -> str:
    dense_readability = compare_table_vs_graph_readability(dense)
    lines = [
        "# Issue #142 Parallel Source Readers Trial Receipt",
        "",
        "Direct API spend: `$0.0000` (local Ollama `qwen3.6:27b`, `DISTILL_LOCAL_THINK=false`, `--cost-mode no-metered`).",
        "",
        "## Arm Comparison Summary",
        "",
        "| Fixture | Arm | Claims | Orig Inflations | Contradictions | Missed Exc. | Follow-up | Calls | Tokens (in/out) | Wall (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cmp in comparisons:
        for arm in (cmp.focused, cmp.parallel_verifier):
            lines.append(
                f"| `{cmp.fixture_name}` | `{arm.arm}` | {arm.claims_captured}/{arm.claims_total} "
                f"| {arm.duplicate_origin_inflations} | {arm.contradictions_qualified}/{arm.contradictions_total} "
                f"| {arm.missed_exceptions} | {arm.followup_requests_used} | {arm.model_calls} "
                f"| {arm.input_tokens}/{arm.output_tokens} | {arm.wall_ms:.1f} |"
            )
    lines.extend(["", "## Verdicts", ""])
    for cmp in comparisons:
        decision = (
            "keep focused default" if cmp.keep_focused_default else "parallel earned complexity"
        )
        lines.append(f"- **`{cmp.fixture_name}`**: {decision} ({cmp.verdict_reason}).")
    lines.extend(["", render_evidence_projection_markdown(comparisons[0].projection), ""])
    lines.extend(
        [
            "## Dense Table-vs-Graph Readability Comparison (Ghoniem et al. 2005)",
            "",
            f"- Fixture: `{dense_readability.projection_name}` ({dense_readability.claim_count} claims, {dense_readability.origin_count} origins, {dense_readability.graph_nodes} nodes, {dense_readability.graph_edges} edges, density `{dense_readability.graph_density}`)",
            f"- Crossing risk: `{dense_readability.estimated_crossing_risk}` | Preferred view: `{dense_readability.preferred_view}`",
            f"- Rationale: {dense_readability.rationale}",
            "",
            render_evidence_projection_markdown(dense),
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run #142 parallel source readers trial.")
    parser.add_argument("--live-local", action="store_true", help="Call local Ollama ($0).")
    parser.add_argument("--model", default="qwen3.6:27b")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.live_local:
        parser.error("pass --live-local (use pytest for deterministic offline tests)")
    caller = _ollama_local_caller(args.model)
    fixtures = (build_cross_domain_fixture(), build_narrow_control_fixture())
    comparisons = [run_parallel_reader_trial(fx, caller) for fx in fixtures]
    dense = build_dense_projection_fixture()
    payload = {
        "issue": 142,
        "model": args.model,
        "cost_usd": 0.0,
        "comparisons": [asdict(c) for c in comparisons],
        "dense_readability": asdict(compare_table_vs_graph_readability(dense)),
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(_format_markdown_report(comparisons, dense), encoding="utf-8")
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
