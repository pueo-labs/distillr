"""Tests for the offline visual denominator reversal falsifier (#67)."""

from __future__ import annotations

from distill.eval.video_denominator_falsifier import (
    BudgetCaps,
    DenominatorClip,
    VisualCue,
    default_denominator_falsifier_clips,
    format_falsifier_markdown,
    run_denominator_falsifier,
)


def test_default_clips_share_identical_spoken_transcript() -> None:
    clips = default_denominator_falsifier_clips()
    assert len(clips) == 4
    assert len({clip.spoken_transcript for clip in clips}) == 1


def test_default_falsifier_compares_strategies_under_matched_budget() -> None:
    report = run_denominator_falsifier()
    assert report.clips_total == 4
    assert report.all_within_budget is True

    assert report.per_strategy_accuracy["transcript_only"] == 0.25
    assert report.transcript_reversals_caught["transcript_only"] == 0
    assert report.hidden_control_honest["transcript_only"] is True

    assert report.per_strategy_accuracy["scene_change_ocr"] == 0.75
    assert report.transcript_reversals_caught["scene_change_ocr"] == 1
    assert report.hidden_control_honest["scene_change_ocr"] is True

    assert report.per_strategy_accuracy["bounded_visual_inspect"] == 1.0
    assert report.transcript_reversals_caught["bounded_visual_inspect"] == 2
    assert report.hidden_control_honest["bounded_visual_inspect"] is True

    in_place_visual = next(
        obs
        for obs in report.observations
        if obs.strategy == "bounded_visual_inspect"
        and obs.clip_id == "clip_reversed_in_place_60_of_240"
    )
    assert in_place_visual.verdict == "contradicts_25pct"
    assert in_place_visual.denominator == 240
    assert in_place_visual.cited_timestamp_ms == 18_900
    assert in_place_visual.cited_crop_box == (120, 80, 760, 220)


def test_budget_caps_and_unparseable_cues_fail_closed() -> None:
    clip_non_fraction = DenominatorClip(
        clip_id="no_fraction",
        spoken_transcript="Same narration.",
        cues=(
            VisualCue(timestamp_ms=1_000, crop_box=(0, 0, 10, 10), text="no ratio here"),
            VisualCue(timestamp_ms=2_000, crop_box=(0, 0, 10, 10), text="5 / 0 invalid"),
            VisualCue(timestamp_ms=3_000, crop_box=(0, 0, 10, 10), text="10 / 30 partial"),
        ),
        expected_verdict="unresolved",
        expected_denominator=None,
        expected_timestamp_ms=None,
        expected_crop_box=None,
    )
    report_unparseable = run_denominator_falsifier([clip_non_fraction])
    assert report_unparseable.all_within_budget is True
    assert all(obs.verdict == "unresolved" for obs in report_unparseable.observations)

    tight_budget = BudgetCaps(max_frames=0, max_ram_mb=8, max_wall_ms=1)
    report_tight = run_denominator_falsifier(budget=tight_budget)
    assert report_tight.all_within_budget is False
    assert all(obs.frames_read == 0 for obs in report_tight.observations)
    assert all(obs.verdict == "unresolved" for obs in report_tight.observations)

    frame_capped = BudgetCaps(max_frames=0, max_ram_mb=512, max_wall_ms=2000)
    report_frame_capped = run_denominator_falsifier(budget=frame_capped)
    assert report_frame_capped.all_within_budget is True
    assert report_frame_capped.transcript_reversals_caught["bounded_visual_inspect"] == 0

    empty_report = run_denominator_falsifier([])
    assert empty_report.clips_total == 0
    assert empty_report.per_strategy_accuracy["bounded_visual_inspect"] == 0.0


def test_format_falsifier_markdown_is_plain_ascii() -> None:
    text = format_falsifier_markdown(run_denominator_falsifier())
    assert "### Visual Denominator Reversal Falsifier" in text
    assert "| bounded_visual_inspect | 100.00% | 2 | True |" in text
    assert "\u2014" not in text
    assert "\u2013" not in text
