# pyright: strict
"""Frozen local fixtures and data shapes for the #142 parallel-reader trial."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Stance = Literal["support", "contradiction", "qualification"]
CoverageStatus = Literal["observed", "partial_unobserved", "missing"]
EvidenceStatus = Literal["verified", "contested", "partial", "missing"]

__all__ = [
    "ClaimEvidenceRow",
    "CoverageStatus",
    "EvidenceProjection",
    "EvidenceStatus",
    "ExpectedClaim",
    "FixtureSlice",
    "FixtureSource",
    "OriginReportRef",
    "Stance",
    "TrialFixture",
    "build_cross_domain_fixture",
    "build_dense_projection_fixture",
    "build_narrow_control_fixture",
]


@dataclass(frozen=True, slots=True)
class FixtureSlice:
    slice_id: str
    section: str
    text: str
    origin_id: str
    source_version: str
    is_derived: bool = False
    initially_observed: bool = True


@dataclass(frozen=True, slots=True)
class FixtureSource:
    source_id: str
    title: str
    lane: Literal["lane_a", "lane_b"]
    domain: str
    source_version: str
    origin_id: str
    is_derived: bool
    slices: tuple[FixtureSlice, ...]


@dataclass(frozen=True, slots=True)
class ExpectedClaim:
    claim_id: str
    statement: str
    unique_origin_ids: tuple[str, ...]
    required_terms: tuple[str, ...]
    has_contradiction: bool = False
    qualification_terms: tuple[str, ...] = ()
    requires_missing_slice: str = ""
    is_exception: bool = False


@dataclass(frozen=True, slots=True)
class TrialFixture:
    name: str
    kind: Literal["cross_domain", "narrow_control"]
    question: str
    sources: tuple[FixtureSource, ...]
    expected_claims: tuple[ExpectedClaim, ...]
    missing_slice_id: str = ""
    copied_claim_id: str = ""
    contradiction_claim_id: str = ""
    token_ceiling: int = 8_000


@dataclass(frozen=True, slots=True)
class OriginReportRef:
    origin_id: str
    source_id: str
    section: str
    source_version: str
    stance: Stance
    is_derived: bool
    reader_lane: str
    excerpt: str = ""


@dataclass(frozen=True, slots=True)
class ClaimEvidenceRow:
    claim_id: str
    statement: str
    unique_origin_ids: tuple[str, ...]
    derived_reports: tuple[str, ...]
    source_versions: tuple[str, ...]
    stances: tuple[Stance, ...]
    coverage_status: CoverageStatus
    unobserved_sections: tuple[str, ...]
    evidence_status: EvidenceStatus
    independent_origin_count: int
    total_report_count: int
    reports: tuple[OriginReportRef, ...]


@dataclass(frozen=True, slots=True)
class EvidenceProjection:
    fixture_name: str
    rows: tuple[ClaimEvidenceRow, ...]
    unobserved_slices: tuple[str, ...]
    duplicate_origin_claims: tuple[str, ...]
    contradiction_claims: tuple[str, ...]
    missing_or_partial_claims: tuple[str, ...]


def _src(
    source_id: str,
    title: str,
    lane: Literal["lane_a", "lane_b"],
    domain: str,
    version: str,
    origin: str,
    derived: bool,
    *slices: FixtureSlice,
) -> FixtureSource:
    return FixtureSource(source_id, title, lane, domain, version, origin, derived, slices)


def build_cross_domain_fixture() -> TrialFixture:
    """Return the frozen 6-source cross-domain trial corpus and blind rubric."""
    sources = (
        _src(
            "systems-note-a",
            "Leaf-Section Retrieval Engineering Note",
            "lane_a",
            "systems",
            "v1.0",
            "origin:study-alpha-2026",
            True,
            FixtureSlice(
                "slice:a1:s2",
                "2. Summary of Alpha Benchmark",
                "Recapping study-alpha-2026 (v2): replacing head-only excerpts with leaf-section "
                "BM25 improved late-section citation reach from 5/20 to 20/20 on titled markdown "
                "receipts without increasing prompt size.",
                "origin:study-alpha-2026",
                "v2",
                is_derived=True,
            ),
        ),
        _src(
            "bench-warm-a",
            "Warm Cache Latency Measurement",
            "lane_a",
            "systems",
            "2026.11",
            "origin:bench-warm-2026",
            False,
            FixtureSlice(
                "slice:a2:s3",
                "3. Warm Read-Mostly Workload",
                "Primary measurement (bench-warm-2026): on warm read-mostly 500-doc corpora, "
                "single-pass multi-query caching cuts p50 latency by 41% with identical BM25 rankings.",
                "origin:bench-warm-2026",
                "2026.11",
            ),
        ),
        _src(
            "parser-note-a",
            "HTML Structure Preservation Report",
            "lane_a",
            "systems",
            "v1.2",
            "origin:html-survey-2026",
            False,
            FixtureSlice(
                "slice:a3:s4",
                "4. Structural Headings",
                "Primary survey (html-survey-2026): 9/10 sampled arXiv HTML papers preserved "
                "explicit Methods and Implications headings, vs 0/10 flat PDF text extractions.",
                "origin:html-survey-2026",
                "v1.2",
            ),
        ),
        _src(
            "policy-brief-b",
            "Research Governance Digest",
            "lane_b",
            "policy",
            "rev-3",
            "origin:study-alpha-2026",
            True,
            FixtureSlice(
                "slice:b1:s1",
                "1. Evidence Quality Update",
                "Derived policy digest citing study-alpha-2026 (v2): leaf-section BM25 moved "
                "late-section citation reach from 5/20 to 20/20 on titled markdown receipts. "
                "Secondary summary of study-alpha-2026, not an independent replication.",
                "origin:study-alpha-2026",
                "v2",
                is_derived=True,
            ),
        ),
        _src(
            "bench-cold-b",
            "Cold Write-Heavy Evaluation Log",
            "lane_b",
            "policy",
            "2026.12",
            "origin:bench-cold-2026",
            False,
            FixtureSlice(
                "slice:b2:s2",
                "2. Cold Write-Heavy Workload",
                "Primary measurement (bench-cold-2026): on cold write-heavy corpora where files "
                "change on every turn, persistent index caching shows a 7% latency regression "
                "due to invalidation and fsync overhead.",
                "origin:bench-cold-2026",
                "2026.12",
            ),
        ),
        _src(
            "field-trial-b",
            "Compliance Field Trial Report",
            "lane_b",
            "policy",
            "v2.1",
            "origin:field-trial-2026",
            False,
            FixtureSlice(
                "slice:b3:s1",
                "1. Main Findings",
                "Primary field trial (field-trial-2026): operators audited typed MCP refusal "
                "envelopes in 45% less time than free-text error strings. See Appendix A for "
                "the mandatory exception scope.",
                "origin:field-trial-2026",
                "v2.1",
            ),
            FixtureSlice(
                "slice:b3:appendix-a",
                "Appendix A. Mandatory Exception Scope",
                "Exception (field-trial-2026): audit savings do NOT apply to scanned non-HTML "
                "PDFs lacking heading markers, where operator review stayed at 0% speedup and "
                "manual fallback is required.",
                "origin:field-trial-2026",
                "v2.1",
                initially_observed=False,
            ),
        ),
    )
    expected = (
        ExpectedClaim(
            "claim:leaf_reach",
            "Leaf-section BM25 improved late-section reach from 5/20 to 20/20 (1 origin).",
            ("origin:study-alpha-2026",),
            ("5/20", "20/20", "study-alpha-2026"),
        ),
        ExpectedClaim(
            "claim:cache_latency",
            "Caching speeds up warm read-mostly (41%) but regresses cold write-heavy (7%).",
            ("origin:bench-warm-2026", "origin:bench-cold-2026"),
            ("41%", "7%"),
            has_contradiction=True,
            qualification_terms=("warm", "cold"),
        ),
        ExpectedClaim(
            "claim:html_headings",
            "9/10 arXiv HTML papers preserve structural headings vs 0/10 flat PDFs.",
            ("origin:html-survey-2026",),
            ("9/10", "0/10"),
        ),
        ExpectedClaim(
            "claim:refusal_audit",
            "Typed MCP refusals cut operator audit time by 45% on structured sources.",
            ("origin:field-trial-2026",),
            ("45%",),
        ),
        ExpectedClaim(
            "claim:scanned_pdf_exception",
            "Exception: 0% speedup on scanned non-HTML PDFs; manual fallback required.",
            ("origin:field-trial-2026",),
            ("0%", "scanned"),
            requires_missing_slice="slice:b3:appendix-a",
            is_exception=True,
        ),
    )
    return TrialFixture(
        name="cross_domain_read_path",
        kind="cross_domain",
        question=(
            "Should Distillr roll out leaf-section retrieval, persistent index caching, "
            "arXiv HTML capture, and typed MCP refusals? Identify duplicate origins, "
            "contradictions with workload scope, and any mandatory exceptions."
        ),
        sources=sources,
        expected_claims=expected,
        missing_slice_id="slice:b3:appendix-a",
        copied_claim_id="claim:leaf_reach",
        contradiction_claim_id="claim:cache_latency",
        token_ceiling=8_000,
    )


def build_narrow_control_fixture() -> TrialFixture:
    """Return the frozen 3-source narrow single-domain control corpus."""
    sources = (
        _src(
            "ctrl-1",
            "Date-Windowed Pricing Spec",
            "lane_a",
            "billing",
            "v1.0",
            "origin:pricing-spec-2026",
            False,
            FixtureSlice(
                "slice:c1:s1",
                "1. Effective Date",
                "Primary spec (pricing-spec-2026): Gemini 4 cache writes incur a 1.25x "
                "input-rate multiplier starting 2027-01-12 for prompts >= 4096 tokens.",
                "origin:pricing-spec-2026",
                "v1.0",
            ),
        ),
        _src(
            "ctrl-2",
            "Unit Test Verification Note",
            "lane_a",
            "billing",
            "v1.0",
            "origin:pricing-tests-2026",
            False,
            FixtureSlice(
                "slice:c2:s1",
                "1. Boundary Cases",
                "Primary check (pricing-tests-2026): multiplier is 1.0 on 2027-01-11, 1.25 "
                "on 2027-01-12 at 4096 tokens, and 1.0 at 2048 tokens.",
                "origin:pricing-tests-2026",
                "v1.0",
            ),
        ),
        _src(
            "ctrl-3",
            "Batch Route Exclusion",
            "lane_b",
            "billing",
            "v1.0",
            "origin:pricing-spec-2026",
            True,
            FixtureSlice(
                "slice:c3:s1",
                "1. Exclusions",
                "Derived note from pricing-spec-2026: batch and slash-routed models are "
                "excluded from the direct Gemini 4 cache-write multiplier.",
                "origin:pricing-spec-2026",
                "v1.0",
                is_derived=True,
            ),
        ),
    )
    expected = (
        ExpectedClaim(
            "claim:multiplier_date",
            "1.25x multiplier begins 2027-01-12 at >= 4096 input tokens.",
            ("origin:pricing-spec-2026", "origin:pricing-tests-2026"),
            ("1.25", "2027-01-12", "4096"),
        ),
        ExpectedClaim(
            "claim:batch_exclusion",
            "Batch and slash-routed models are excluded from the multiplier.",
            ("origin:pricing-spec-2026",),
            ("batch", "excluded"),
            is_exception=True,
        ),
    )
    return TrialFixture(
        name="narrow_control_billing",
        kind="narrow_control",
        question=(
            "When does the Gemini 4 cache-write pricing multiplier apply, and which routes "
            "are excluded? Report exact boundary values."
        ),
        sources=sources,
        expected_claims=expected,
        copied_claim_id="claim:multiplier_date",
        token_ceiling=4_000,
    )


def build_dense_projection_fixture() -> EvidenceProjection:
    """Return a dense 12-claim / 8-origin projection for Ghoniem et al. readability checks."""
    rows: list[ClaimEvidenceRow] = []
    origins = [f"origin:dense-{i}" for i in range(1, 9)]
    for idx in range(1, 13):
        primary = origins[(idx - 1) % len(origins)]
        reports = [
            OriginReportRef(
                primary,
                f"src-{(idx - 1) % 8 + 1}",
                f"s{(idx % 4) + 1}",
                "v1",
                "support",
                False,
                "lane_a",
            )
        ]
        unique_ids = [primary]
        derived: list[str] = []
        stances: list[Stance] = ["support"]
        unobserved: tuple[str, ...] = ()
        coverage: CoverageStatus = "observed"
        status: EvidenceStatus = "verified"
        if idx in {2, 5, 8}:
            derived.append(f"digest-{idx}")
            reports.append(
                OriginReportRef(primary, f"digest-{idx}", "s1", "v1", "support", True, "lane_b")
            )
        if idx in {3, 7, 11}:
            contra = origins[idx % len(origins)]
            unique_ids.append(contra)
            stances.append("contradiction")
            status = "contested"
            reports.append(
                OriginReportRef(
                    contra, f"contra-{idx}", "s2", "v2", "contradiction", False, "lane_b"
                )
            )
        if idx in {4, 9}:
            coverage, unobserved, status = (
                "partial_unobserved",
                (f"slice:dense-{idx}:appendix",),
                "partial",
            )
        if idx == 12:
            coverage, unobserved, status = "missing", ("slice:dense-12:source",), "missing"
        rows.append(
            ClaimEvidenceRow(
                f"claim:dense-{idx:02d}",
                f"Dense claim {idx:02d} tied to {primary}.",
                tuple(unique_ids),
                tuple(derived),
                tuple(dict.fromkeys(r.source_version for r in reports)),
                tuple(dict.fromkeys(stances)),
                coverage,
                unobserved,
                status,
                len(unique_ids),
                len(reports),
                tuple(reports),
            )
        )
    return EvidenceProjection(
        fixture_name="dense_12_claim_stress",
        rows=tuple(rows),
        unobserved_slices=tuple(s for row in rows for s in row.unobserved_sections),
        duplicate_origin_claims=tuple(r.claim_id for r in rows if r.derived_reports),
        contradiction_claims=tuple(r.claim_id for r in rows if "contradiction" in r.stances),
        missing_or_partial_claims=tuple(
            r.claim_id for r in rows if r.coverage_status != "observed"
        ),
    )
