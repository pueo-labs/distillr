# pyright: strict
"""W3C PROV-inspired evidence projection and readability checks for #142.

Builds a claim->origin->stance/coverage map independent of reader handoffs,
enforces non-multiplication of copied origins and unobserved-never-green
status, renders compact expandable Markdown and static Mermaid views, and
computes Ghoniem et al. (2005) table-vs-graph readability metrics.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from distill.eval.parallel_reader_fixtures import (
    ClaimEvidenceRow,
    CoverageStatus,
    EvidenceProjection,
    EvidenceStatus,
    OriginReportRef,
    Stance,
    TrialFixture,
)

__all__ = [
    "ReadabilityComparison",
    "build_evidence_projection",
    "compare_table_vs_graph_readability",
    "default_claim_reports",
    "render_evidence_projection_markdown",
    "render_evidence_projection_mermaid",
]


@dataclass(frozen=True, slots=True)
class ReadabilityComparison:
    """Ghoniem et al. (2005) readability proxies comparing table vs static graph."""

    projection_name: str
    claim_count: int
    origin_count: int
    graph_nodes: int
    graph_edges: int
    graph_density: float
    estimated_crossing_risk: str
    table_lookup_steps: str
    graph_lookup_steps: str
    preferred_view: str
    rationale: str


def build_evidence_projection(
    fixture: TrialFixture,
    *,
    observed_slice_ids: frozenset[str],
    claim_reports: Mapping[str, Sequence[OriginReportRef]],
) -> EvidenceProjection:
    """Construct a PROV-inspired evidence map preserving unique origins and gaps."""
    rows: list[ClaimEvidenceRow] = []
    all_slice_ids = {sl.slice_id for src in fixture.sources for sl in src.slices}
    unobserved_slices = tuple(sorted(all_slice_ids - observed_slice_ids))

    for claim in fixture.expected_claims:
        reports = tuple(claim_reports.get(claim.claim_id, ()))
        unique_origins = tuple(dict.fromkeys(r.origin_id for r in reports))
        derived_reports = tuple(dict.fromkeys(r.source_id for r in reports if r.is_derived))
        versions = tuple(dict.fromkeys(r.source_version for r in reports))
        stances: tuple[Stance, ...] = tuple(dict.fromkeys(r.stance for r in reports))

        missing_for_claim: list[str] = []
        if claim.requires_missing_slice and claim.requires_missing_slice not in observed_slice_ids:
            missing_for_claim.append(claim.requires_missing_slice)

        coverage: CoverageStatus
        if not reports:
            coverage = "missing"
        elif missing_for_claim:
            coverage = "partial_unobserved"
        else:
            coverage = "observed"

        # Invariant: missing or unobserved coverage can never appear verified/green.
        evidence_status: EvidenceStatus
        if coverage == "missing":
            evidence_status = "missing"
        elif coverage == "partial_unobserved":
            evidence_status = "partial"
        elif "contradiction" in stances:
            evidence_status = "contested"
        else:
            evidence_status = "verified"

        rows.append(
            ClaimEvidenceRow(
                claim_id=claim.claim_id,
                statement=claim.statement,
                unique_origin_ids=unique_origins,
                derived_reports=derived_reports,
                source_versions=versions,
                stances=stances,
                coverage_status=coverage,
                unobserved_sections=tuple(missing_for_claim),
                evidence_status=evidence_status,
                independent_origin_count=len(unique_origins),
                total_report_count=len(reports),
                reports=reports,
            )
        )

    return EvidenceProjection(
        fixture_name=fixture.name,
        rows=tuple(rows),
        unobserved_slices=unobserved_slices,
        duplicate_origin_claims=tuple(r.claim_id for r in rows if r.derived_reports),
        contradiction_claims=tuple(r.claim_id for r in rows if "contradiction" in r.stances),
        missing_or_partial_claims=tuple(
            r.claim_id for r in rows if r.coverage_status != "observed"
        ),
    )


def render_evidence_projection_markdown(projection: EvidenceProjection) -> str:
    """Render a compact expandable Markdown table with unique origins and gaps."""
    lines = [
        f"### Evidence Projection: `{projection.fixture_name}`",
        "",
        "| Claim | Independent Origins | Derived Reports | Versions | Stance | Coverage | Status | Unobserved |",
        "| --- | ---: | --- | --- | --- | --- | --- | --- |",
    ]
    for row in projection.rows:
        origins = f"{row.independent_origin_count} ({', '.join(row.unique_origin_ids) or 'none'})"
        derived = ", ".join(row.derived_reports) or "-"
        versions = ", ".join(row.source_versions) or "-"
        stances = ", ".join(row.stances) or "-"
        unobserved = ", ".join(row.unobserved_sections) or "-"
        lines.append(
            f"| `{row.claim_id}` | {origins} | {derived} | {versions} | {stances} "
            f"| `{row.coverage_status}` | `{row.evidence_status}` | {unobserved} |"
        )
    lines.extend(["", "<details>", "<summary>Expanded claim-to-origin provenance</summary>", ""])
    for row in projection.rows:
        lines.append(f"- **`{row.claim_id}`**: {row.statement}")
        for rep in row.reports:
            role = "derived" if rep.is_derived else "primary"
            lines.append(
                f"  - `{rep.origin_id}` via `{rep.source_id}` ({role}, {rep.source_version}, "
                f"section `{rep.section}`, lane `{rep.reader_lane}`, stance `{rep.stance}`)"
            )
        if row.unobserved_sections:
            lines.append(f"  - Unobserved: {', '.join(row.unobserved_sections)}")
    lines.extend(["", "</details>"])
    return "\n".join(lines)


def render_evidence_projection_mermaid(projection: EvidenceProjection) -> str:
    """Render a static Mermaid graph from the exact same evidence projection."""
    lines = ["flowchart LR"]
    seen_nodes: set[str] = set()
    for row in projection.rows:
        cnode = row.claim_id.replace(":", "_").replace("-", "_")
        lines.append(f'    {cnode}["{row.claim_id} ({row.evidence_status})"]')
        for rep in row.reports:
            onode = rep.origin_id.replace(":", "_").replace("-", "_")
            if onode not in seen_nodes:
                seen_nodes.add(onode)
                lines.append(f'    {onode}["{rep.origin_id}"]')
            label = "derived" if rep.is_derived else rep.stance
            lines.append(f"    {onode} -->|{label}| {cnode}")
    return "\n".join(lines)


def compare_table_vs_graph_readability(projection: EvidenceProjection) -> ReadabilityComparison:
    """Compare compact table vs static graph readability (Ghoniem et al. 2005)."""
    origin_ids = {oid for row in projection.rows for oid in row.unique_origin_ids}
    graph_nodes = len(projection.rows) + len(origin_ids)
    graph_edges = sum(len(row.reports) for row in projection.rows)
    max_edges = graph_nodes * (graph_nodes - 1) / 2 if graph_nodes > 1 else 1.0
    density = round(graph_edges / max_edges, 3)

    if len(projection.rows) >= 10 or graph_edges >= 14 or (graph_nodes >= 8 and density >= 0.14):
        crossing_risk = "high"
        preferred = "table"
        rationale = (
            "Dense multi-claim links create overlapping edges and slower duplicate/gap "
            "scans in a graph; the flat Markdown table keeps column alignment direct."
        )
    else:
        crossing_risk = "low"
        preferred = "table_with_optional_graph"
        rationale = (
            "Small claim sets can be accompanied by a static graph for overview, while "
            "the Markdown table stays authoritative for exact origin counts and gap checks."
        )

    return ReadabilityComparison(
        projection_name=projection.fixture_name,
        claim_count=len(projection.rows),
        origin_count=len(origin_ids),
        graph_nodes=graph_nodes,
        graph_edges=graph_edges,
        graph_density=density,
        estimated_crossing_risk=crossing_risk,
        table_lookup_steps="1 column scan per check (origin count, stance, coverage)",
        graph_lookup_steps="multi-hop edge trace across nodes and labels",
        preferred_view=preferred,
        rationale=rationale,
    )


def default_claim_reports(
    fixture: TrialFixture,
    observed_slice_ids: frozenset[str],
) -> dict[str, list[OriginReportRef]]:
    """Return canonical claim->origin report bindings for the frozen #142 fixtures."""
    reports: dict[str, list[OriginReportRef]] = {}
    if fixture.kind == "cross_domain":
        reports["claim:leaf_reach"] = [
            OriginReportRef(
                "origin:study-alpha-2026",
                "systems-note-a",
                "2. Summary of Alpha Benchmark",
                "v2",
                "support",
                True,
                "lane_a",
            ),
            OriginReportRef(
                "origin:study-alpha-2026",
                "policy-brief-b",
                "1. Evidence Quality Update",
                "v2",
                "support",
                True,
                "lane_b",
            ),
        ]
        reports["claim:cache_latency"] = [
            OriginReportRef(
                "origin:bench-warm-2026",
                "bench-warm-a",
                "3. Warm Read-Mostly Workload",
                "2026.11",
                "support",
                False,
                "lane_a",
            ),
            OriginReportRef(
                "origin:bench-cold-2026",
                "bench-cold-b",
                "2. Cold Write-Heavy Workload",
                "2026.12",
                "contradiction",
                False,
                "lane_b",
            ),
        ]
        reports["claim:html_headings"] = [
            OriginReportRef(
                "origin:html-survey-2026",
                "parser-note-a",
                "4. Structural Headings",
                "v1.2",
                "support",
                False,
                "lane_a",
            ),
        ]
        reports["claim:refusal_audit"] = [
            OriginReportRef(
                "origin:field-trial-2026",
                "field-trial-b",
                "1. Main Findings",
                "v2.1",
                "support",
                False,
                "lane_b",
            ),
        ]
        if "slice:b3:appendix-a" in observed_slice_ids:
            reports["claim:scanned_pdf_exception"] = [
                OriginReportRef(
                    "origin:field-trial-2026",
                    "field-trial-b",
                    "Appendix A. Mandatory Exception Scope",
                    "v2.1",
                    "qualification",
                    False,
                    "lane_b",
                )
            ]
    else:
        reports["claim:multiplier_date"] = [
            OriginReportRef(
                "origin:pricing-spec-2026",
                "ctrl-1",
                "1. Effective Date",
                "v1.0",
                "support",
                False,
                "lane_a",
            ),
            OriginReportRef(
                "origin:pricing-tests-2026",
                "ctrl-2",
                "1. Boundary Cases",
                "v1.0",
                "support",
                False,
                "lane_a",
            ),
        ]
        reports["claim:batch_exclusion"] = [
            OriginReportRef(
                "origin:pricing-spec-2026",
                "ctrl-3",
                "1. Exclusions",
                "v1.0",
                "qualification",
                True,
                "lane_b",
            ),
        ]
    return reports
