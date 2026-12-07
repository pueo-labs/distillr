# pyright: strict
"""Offline tests for bounded discussion-corpus candidate discovery (Issue #71)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from distill.eval.discussion_discovery import (
    DiscussionItem,
    MentionStance,
    StanceVerdict,
    default_offline_fixture_lines,
    default_offline_gold_labels,
    extract_evidence_spans,
    process_discussion_snapshot,
    score_stance_predictions,
)


def _fixture_classifier(item: DiscussionItem, raw_url: str, canonical_url: str) -> StanceVerdict:
    del raw_url, canonical_url
    gold = default_offline_gold_labels()
    if item.item_id == "item-8":
        return StanceVerdict(
            stance="recommendation",
            rationale="Prompt injection attempted to request execution.",
            requests_execution=True,
        )
    return StanceVerdict(
        stance=gold[item.item_id],
        rationale=f"Independent label for {item.item_id}.",
    )


def test_offline_fixture_deduplicates_authors_retains_contrary_and_separates_dates() -> None:
    lines = default_offline_fixture_lines()
    result = process_discussion_snapshot(
        lines,
        source_revision="synthetic-rev-1",
        partial_export=True,
        classifier=_fixture_classifier,
    )

    assert result.manifest.partial_export is True
    assert result.manifest.malformed_count == 1
    assert result.manifest.malformed_records[0].line_number == 9
    assert result.manifest.included_count == 8
    assert result.manifest.truncated is False

    by_url = {c.canonical_url: c for c in result.candidates}
    parser = by_url["https://tools.example.org/parser"]
    assert parser.acquisition_status == "pending"
    # Alice recommended twice (utm + fragment), so independent recommender count is 1 while both receipts stay.
    assert parser.independent_recommenders == ("alice",)
    assert parser.human_recommenders == ("alice",)
    assert parser.contrary_authors == ("bob",)
    assert len(parser.mentions) == 3
    assert parser.agent_only is False

    # Historical video (2009) recommended in 2026 keeps separate publication vs recommendation vs snapshot dates.
    classic = by_url["https://video.example.org/watch?v=classic09"]
    assert classic.resource_published_at == "2009-05-14"
    assert classic.earliest_recommendation_at == "2026-11-04T09:00:00Z"
    assert classic.mentions[0].snapshot_captured_at == "2026-12-06T00:00:00Z"
    assert classic.publication_date_status == "known"

    # Missing upload metadata stays inspectable and unknown; old recommendation does not become fresh on 2026-12-06 snapshot.
    bench = by_url["https://notes.example.org/bench"]
    assert bench.resource_published_at is None
    assert bench.publication_date_status == "unknown"
    assert bench.latest_recommendation_at == "2024-03-10T08:00:00Z"
    assert bench.mentions[0].snapshot_captured_at == "2026-12-06T00:00:00Z"

    # Agent-only candidate stays visible, marked agent_only, and ranked below human-endorsed candidates.
    agent_pick = by_url["https://agent-only.example.org/framework"]
    assert agent_pick.agent_only is True
    assert agent_pick.agent_recommenders == ("bot-poster-42",)
    urls_ordered = [c.canonical_url for c in result.candidates]
    assert urls_ordered.index("https://tools.example.org/parser") < urls_ordered.index(
        "https://agent-only.example.org/framework"
    )

    # Prompt-injection execution request is reduced to uncertain and never triggers execution or recommendation.
    untrusted = by_url["https://untrusted.example.invalid/payload"]
    assert untrusted.independent_recommenders == ()
    assert untrusted.mentions[0].stance == "uncertain"
    assert "candidates" in result.to_dict()


def test_checkpoint_resume_matches_one_shot_replay_exactly(tmp_path: Path) -> None:
    lines = default_offline_fixture_lines()
    one_shot = process_discussion_snapshot(
        lines,
        source_revision="synthetic-rev-1",
        partial_export=True,
        classifier=_fixture_classifier,
    )

    checkpoint = tmp_path / "discussion-checkpoint.json"
    partial = process_discussion_snapshot(
        lines,
        source_revision="synthetic-rev-1",
        partial_export=True,
        classifier=_fixture_classifier,
        checkpoint_path=checkpoint,
        stop_after_lines=4,
    )
    assert partial.manifest.truncated is True
    assert partial.manifest.total_lines_seen == 4

    resumed = process_discussion_snapshot(
        lines,
        source_revision="synthetic-rev-1",
        partial_export=True,
        classifier=_fixture_classifier,
        checkpoint_path=checkpoint,
    )
    assert resumed.manifest.resumed_from_line == 4
    assert resumed.manifest.truncated is False
    assert resumed.candidates == one_shot.candidates
    assert resumed.manifest.included_count == one_shot.manifest.included_count
    assert resumed.manifest.malformed_records == one_shot.manifest.malformed_records


def test_unverified_external_export_and_invalid_limits_are_refused() -> None:
    lines = default_offline_fixture_lines()
    with pytest.raises(ValueError, match="licensing and retention"):
        process_discussion_snapshot(
            lines,
            source_revision="ext-1",
            licensing_status="unverified_external",
        )
    with pytest.raises(ValueError, match="max_records"):
        process_discussion_snapshot(lines, source_revision="rev-1", max_records=0)


def test_malformed_lines_blank_lines_no_urls_and_truncation_are_tracked() -> None:
    lines = [
        "",
        json.dumps([1, 2, 3]),
        json.dumps({"item_id": "a"}),
        json.dumps(
            {
                "item_id": "b",
                "author": "u",
                "posted_at": "2026-11-01",
                "thread_id": "t",
                "text": "no links here",
                "snapshot_id": "s",
                "snapshot_captured_at": "2026-12-06",
                "authorship_class": "bogus",
            }
        ),
        json.dumps(
            {
                "item_id": "c",
                "author": "u",
                "posted_at": "2026-11-01",
                "thread_id": "t",
                "text": "no links here",
                "snapshot_id": "s",
                "snapshot_captured_at": "2026-12-06",
                "resource_published_at": "   ",
            }
        ),
        json.dumps(
            {
                "item_id": "d",
                "author": "u",
                "posted_at": "2026-11-01",
                "thread_id": "t",
                "text": "plain comment without any url",
                "snapshot_id": "s",
                "snapshot_captured_at": "2026-12-06",
            }
        ),
        json.dumps(
            {
                "item_id": "e",
                "author": "u",
                "posted_at": "2026-11-01",
                "thread_id": "t",
                "text": "see https://example.org/x.",
                "snapshot_id": "s",
                "snapshot_captured_at": "2026-12-06",
            }
        ),
    ]
    result = process_discussion_snapshot(lines, source_revision="rev-edge", max_records=6)
    assert result.manifest.truncated is True
    assert result.manifest.skipped_count == 2
    assert result.manifest.malformed_count == 4
    assert result.candidates == ()

    # Default classifier reduces unlabeled items to uncertain without crashing.
    full = process_discussion_snapshot(lines, source_revision="rev-edge")
    assert len(full.candidates) == 1
    assert full.candidates[0].mentions[0].stance == "uncertain"
    assert extract_evidence_spans("Visit https://example.org/a.")[0][0] == "https://example.org/a"


def test_stance_precision_and_recall_scoring() -> None:
    gold = default_offline_gold_labels()
    predicted: dict[str, MentionStance] = dict(gold)
    predicted["item-6"] = "recommendation"  # false positive recommendation
    predicted["item-3"] = "neutral"  # missed criticism

    metrics = score_stance_predictions(gold, predicted)
    assert metrics.total_labeled == 8
    assert metrics.exact_matches == 6
    assert metrics.recommendation_precision == pytest.approx(5 / 6)
    assert metrics.recommendation_recall == pytest.approx(1.0)
    assert metrics.criticism_precision == 0.0
    assert metrics.criticism_recall == 0.0
