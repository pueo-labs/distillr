# pyright: strict
"""Offline chance-support measurement for the deterministic numeric verifier.

Measures how often extracted numeric claims from one insight accidentally match
an unrelated insight (single-receipt) or a pool of unrelated insights (as
``run_synthesis_verify`` checks). Runs deterministically over a fixed corpus
with no model calls or network access.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from distill.pipeline.verify import (
    NumericClaim,
    _claim_dedup_key,  # pyright: ignore[reportPrivateUsage]
    _extract_source_bank,  # pyright: ignore[reportPrivateUsage]
    _is_supported_in_bank,  # pyright: ignore[reportPrivateUsage]
    extract_numeric_claims,
)

__all__ = [
    "ChanceSupportReport",
    "KindChanceStats",
    "load_topic_insights",
    "measure_chance_support",
]


@dataclass(frozen=True, slots=True)
class KindChanceStats:
    """Chance-support counts for one numeric claim kind."""

    matched: int
    total: int

    @property
    def rate(self) -> float:
        return (self.matched / self.total) if self.total else 0.0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "matched": self.matched,
            "total": self.total,
            "rate": round(self.rate, 4),
        }


@dataclass(frozen=True, slots=True)
class ChanceSupportReport:
    """Single-receipt and pooled-receipt false-acceptance measurements."""

    insight_count: int
    single_matched: int
    single_total: int
    single_by_kind: dict[str, KindChanceStats]
    pooled_matched: int
    pooled_total: int
    pooled_by_kind: dict[str, KindChanceStats]

    @property
    def single_rate(self) -> float:
        return (self.single_matched / self.single_total) if self.single_total else 0.0

    @property
    def pooled_rate(self) -> float:
        return (self.pooled_matched / self.pooled_total) if self.pooled_total else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "insight_count": self.insight_count,
            "single_receipt": {
                "matched": self.single_matched,
                "total": self.single_total,
                "rate": round(self.single_rate, 4),
                "by_kind": {k: v.to_dict() for k, v in sorted(self.single_by_kind.items())},
            },
            "pooled_unrelated": {
                "matched": self.pooled_matched,
                "total": self.pooled_total,
                "rate": round(self.pooled_rate, 4),
                "by_kind": {k: v.to_dict() for k, v in sorted(self.pooled_by_kind.items())},
            },
        }


def load_topic_insights(topic_dir: Path) -> list[tuple[str, str]]:
    """Load sorted ``(relative_name, text)`` pairs for all ``*_Insights.md`` files."""
    if not topic_dir.is_dir():
        return []
    pairs: list[tuple[str, str]] = []
    for path in sorted(topic_dir.rglob("*_Insights.md")):
        if path.is_file():
            pairs.append((path.relative_to(topic_dir).as_posix(), path.read_text(encoding="utf-8")))
    return pairs


def _distinct_claims(insight_text: str) -> list[NumericClaim]:
    seen: set[tuple[str, str, int]] = set()
    distinct: list[NumericClaim] = []
    for claim in extract_numeric_claims(insight_text):
        key = _claim_dedup_key(claim)
        if key in seen:
            continue
        seen.add(key)
        distinct.append(claim)
    return distinct


def _finalize_kind_stats(
    matched_by_kind: Mapping[str, int],
    total_by_kind: Mapping[str, int],
) -> dict[str, KindChanceStats]:
    return {
        kind: KindChanceStats(matched=matched_by_kind.get(kind, 0), total=total)
        for kind, total in sorted(total_by_kind.items())
    }


def measure_chance_support(insights: Sequence[tuple[str, str]]) -> ChanceSupportReport:
    """Measure unrelated-receipt chance-support rates across a set of insights."""
    parsed = [(name, text, _distinct_claims(text)) for name, text in insights]
    banks = [_extract_source_bank(text) for _, text, _ in parsed]

    single_matched = 0
    single_total = 0
    single_m_kind: dict[str, int] = {}
    single_t_kind: dict[str, int] = {}

    pooled_matched = 0
    pooled_total = 0
    pooled_m_kind: dict[str, int] = {}
    pooled_t_kind: dict[str, int] = {}

    for idx, (_name, _text, claims) in enumerate(parsed):
        other_indices = [other for other in range(len(parsed)) if other != idx]
        if not other_indices or not claims:
            continue
        pooled_bank = _extract_source_bank("\n\n".join(parsed[other][1] for other in other_indices))
        for claim in claims:
            pooled_total += 1
            pooled_t_kind[claim.kind] = pooled_t_kind.get(claim.kind, 0) + 1
            if _is_supported_in_bank(claim, pooled_bank):
                pooled_matched += 1
                pooled_m_kind[claim.kind] = pooled_m_kind.get(claim.kind, 0) + 1
            for other in other_indices:
                single_total += 1
                single_t_kind[claim.kind] = single_t_kind.get(claim.kind, 0) + 1
                if _is_supported_in_bank(claim, banks[other]):
                    single_matched += 1
                    single_m_kind[claim.kind] = single_m_kind.get(claim.kind, 0) + 1

    return ChanceSupportReport(
        insight_count=len(parsed),
        single_matched=single_matched,
        single_total=single_total,
        single_by_kind=_finalize_kind_stats(single_m_kind, single_t_kind),
        pooled_matched=pooled_matched,
        pooled_total=pooled_total,
        pooled_by_kind=_finalize_kind_stats(pooled_m_kind, pooled_t_kind),
    )
