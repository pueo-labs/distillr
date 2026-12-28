# pyright: strict
"""Multi-hop withdrawal and citation-edge propagation fixture (Issue #128).

Extends the two-source correction and disagreement baseline with an offline
multi-hop case where withdrawing source A invalidates dependent claims in B
and recap C without changing B or C's text or timestamps, while preserving
citation-only mention D, independently supported narrower claims, unknown
edges, cycle safety, and immutable historical snapshot replay.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "ClaimEdge",
    "ClaimNode",
    "EdgeKind",
    "EvaluationStatus",
    "PropagationPacket",
    "SourceRecord",
    "WithdrawalCorpus",
    "build_default_withdrawal_corpus",
    "evaluate_withdrawal",
    "snapshot_digest",
]

EdgeKind = Literal[
    "relies_on",
    "mention",
    "independent_support",
    "duplicate_crosspost",
    "unknown",
]
SourceStatus = Literal["current", "withdrawn", "narrowed"]
EvaluationStatus = Literal["usable", "needs_review", "withdrawn", "unknown"]


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """One frozen source revision with explicit timestamp and status."""

    source_id: str
    revision: str
    updated_at: str
    status: SourceStatus
    text: str


@dataclass(frozen=True, slots=True)
class ClaimEdge:
    """Typed provenance edge from a claim to an upstream source or claim."""

    target_id: str
    kind: EdgeKind


@dataclass(frozen=True, slots=True)
class ClaimNode:
    """One claim anchored to a source revision with typed dependency edges."""

    claim_id: str
    source_id: str
    statement: str
    edges: tuple[ClaimEdge, ...]


@dataclass(frozen=True, slots=True)
class WithdrawalCorpus:
    """Immutable snapshot of sources and claims."""

    sources: tuple[SourceRecord, ...]
    claims: tuple[ClaimNode, ...]


@dataclass(frozen=True, slots=True)
class PropagationPacket:
    """Deterministic assessment of claim currency after an upstream withdrawal."""

    changed_source_ids: tuple[str, ...]
    claim_statuses: dict[str, EvaluationStatus]
    affected_claim_ids: tuple[str, ...]
    independent_support_counts: dict[str, int]
    snapshot_sha256: str


def snapshot_digest(corpus: WithdrawalCorpus) -> str:
    """Content digest proving historical snapshots replay unchanged."""
    payload = {
        "sources": [
            {
                "source_id": s.source_id,
                "revision": s.revision,
                "updated_at": s.updated_at,
                "status": s.status,
                "text": s.text,
            }
            for s in corpus.sources
        ],
        "claims": [
            {
                "claim_id": c.claim_id,
                "source_id": c.source_id,
                "statement": c.statement,
                "edges": [{"target_id": e.target_id, "kind": e.kind} for e in c.edges],
            }
            for c in corpus.claims
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def build_default_withdrawal_corpus(*, withdraw_a: bool = False) -> WithdrawalCorpus:
    """Build the Issue #128 synthetic corpus (A -> B -> C, mention D, independent E)."""
    status_a: SourceStatus = "withdrawn" if withdraw_a else "current"
    rev_a = "v2-withdrawn" if withdraw_a else "v1"
    updated_a = "2026-10-07T00:00:00Z" if withdraw_a else "2026-09-01T00:00:00Z"
    text_a = (
        "Withdrawn due to sign error invalidating Lemma A."
        if withdraw_a
        else "Lemma A establishes the main sign bound."
    )
    return WithdrawalCorpus(
        sources=(
            SourceRecord("source_a", rev_a, updated_a, status_a, text_a),
            # B, C, D, E, U, C_dup keep identical text and timestamps across withdrawal.
            SourceRecord("source_b", "v1", "2026-09-10T00:00:00Z", "current", "Paper B"),
            SourceRecord("source_c", "v1", "2026-09-15T00:00:00Z", "current", "Briefing C"),
            SourceRecord("source_d", "v1", "2026-09-16T00:00:00Z", "current", "Paper D"),
            SourceRecord("source_e", "v1", "2026-09-12T00:00:00Z", "current", "Independent E"),
            SourceRecord("source_u", "v1", "2026-09-17T00:00:00Z", "current", "Unclear U"),
            SourceRecord("source_c_dup", "v1", "2026-09-18T00:00:00Z", "current", "Cross-post"),
        ),
        claims=(
            ClaimNode("claim_a", "source_a", "Lemma A holds globally.", ()),
            ClaimNode(
                "claim_b_dep",
                "source_b",
                "Result B holds via Lemma A.",
                (ClaimEdge("claim_a", "relies_on"),),
            ),
            ClaimNode(
                "claim_b_narrow",
                "source_b",
                "Narrower bound B0 holds.",
                (
                    ClaimEdge("claim_a", "mention"),
                    ClaimEdge("claim_e", "independent_support"),
                ),
            ),
            ClaimNode(
                "claim_c_recap",
                "source_c",
                "Recap C summarizes Result B.",
                (ClaimEdge("claim_b_dep", "relies_on"),),
            ),
            ClaimNode(
                "claim_c_dup",
                "source_c_dup",
                "Duplicate cross-post repeating Result B.",
                (ClaimEdge("claim_b_dep", "duplicate_crosspost"),),
            ),
            ClaimNode(
                "claim_d",
                "source_d",
                "Result D holds independently and cites A for background.",
                (ClaimEdge("claim_a", "mention"),),
            ),
            ClaimNode("claim_e", "source_e", "Independent proof of B0.", ()),
            ClaimNode(
                "claim_u",
                "source_u",
                "Claim U references Lemma A with unknown relation.",
                (ClaimEdge("claim_a", "unknown"),),
            ),
        ),
    )


def _count_independent_supports(
    claim: ClaimNode,
    claims_by_id: dict[str, ClaimNode],
    sources_by_id: dict[str, SourceRecord],
) -> int:
    seen_sources: set[str] = set()
    own_source = sources_by_id.get(claim.source_id)
    if own_source is not None and own_source.status == "current":
        seen_sources.add(own_source.source_id)
    for edge in claim.edges:
        if edge.kind != "independent_support":
            continue
        target = claims_by_id.get(edge.target_id)
        if target is None:
            continue
        src = sources_by_id.get(target.source_id)
        if src is not None and src.status == "current":
            seen_sources.add(src.source_id)
    return len(seen_sources)


def _claim_statuses(
    claims: tuple[ClaimNode, ...], sources: dict[str, SourceRecord]
) -> dict[str, EvaluationStatus]:
    """Propagate review and uncertainty to a fixed point, even through cycles."""
    statuses: dict[str, EvaluationStatus] = {}
    dependents: dict[str, list[str]] = defaultdict(list)
    ids = {claim.claim_id for claim in claims}
    for claim in claims:
        source = sources.get(claim.source_id)
        if source is not None and source.status in {"withdrawn", "narrowed"}:
            statuses[claim.claim_id] = "withdrawn"
            continue
        statuses[claim.claim_id] = "unknown" if source is None else "usable"
        for edge in claim.edges:
            if edge.kind in {"mention", "independent_support"}:
                continue
            if edge.kind == "unknown" or edge.target_id not in ids:
                statuses[claim.claim_id] = "unknown"
            else:
                dependents[edge.target_id].append(claim.claim_id)

    pending = deque(cid for cid, status in statuses.items() if status != "usable")
    while pending:
        upstream = pending.popleft()
        consequence: EvaluationStatus = (
            "unknown" if statuses[upstream] == "unknown" else "needs_review"
        )
        for cid in dependents[upstream]:
            # A known withdrawal takes precedence over missing evidence.
            if statuses[cid] in ("needs_review", consequence):
                continue
            statuses[cid] = consequence
            pending.append(cid)
    return statuses


def evaluate_withdrawal(corpus: WithdrawalCorpus) -> PropagationPacket:
    """Evaluate downstream claim currency without mutating sources or timestamps."""
    sources_by_id = {source.source_id: source for source in corpus.sources}
    claims_by_id = {claim.claim_id: claim for claim in corpus.claims}
    changed_sources = tuple(
        source.source_id for source in corpus.sources if source.status in {"withdrawn", "narrowed"}
    )
    statuses = _claim_statuses(corpus.claims, sources_by_id)
    support_counts: dict[str, int] = {}
    for claim in corpus.claims:
        support_counts[claim.claim_id] = _count_independent_supports(
            claim, claims_by_id, sources_by_id
        )
    affected = tuple(
        claim.claim_id for claim in corpus.claims if statuses[claim.claim_id] == "needs_review"
    )
    return PropagationPacket(
        changed_source_ids=changed_sources,
        claim_statuses=statuses,
        affected_claim_ids=affected,
        independent_support_counts=support_counts,
        snapshot_sha256=snapshot_digest(corpus),
    )
