# pyright: strict
"""Offline chance-support measurement tests for the numeric verification tier (#103)."""

from __future__ import annotations

from pathlib import Path

from distill.eval.verify_chance_support import (
    load_topic_insights,
    measure_chance_support,
)

_EXAMPLE_TOPIC = (
    Path(__file__).resolve().parents[3] / "examples" / "library" / "topics" / "claim-verification"
)


def test_measure_chance_support_on_shipped_claim_verification_corpus() -> None:
    insights = load_topic_insights(_EXAMPLE_TOPIC)
    assert len(insights) == 6

    report = measure_chance_support(insights)
    payload = report.to_dict()

    assert report.insight_count == 6
    assert report.single_total > 0
    assert report.pooled_total > 0
    assert 0.0 <= report.single_rate <= 1.0
    assert 0.0 <= report.pooled_rate <= 1.0
    # Pooled unrelated receipts can only match at least as often as single receipts.
    assert report.pooled_rate >= report.single_rate
    assert {"decimal", "percent", "year", "integer"}.issubset(report.single_by_kind)
    assert payload["insight_count"] == 6
    assert "single_receipt" in payload
    assert "pooled_unrelated" in payload


def test_measure_chance_support_empty_and_single_insight(tmp_path: Path) -> None:
    assert load_topic_insights(tmp_path / "missing") == []

    empty = measure_chance_support([])
    assert empty.single_rate == 0.0
    assert empty.pooled_rate == 0.0

    only_one = measure_chance_support([("a", "Reached 72.6% accuracy in 2026.")])
    assert only_one.single_total == 0
    assert only_one.pooled_total == 0
