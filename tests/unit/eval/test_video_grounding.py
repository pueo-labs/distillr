"""Offline multi-event visual grounding benchmark tests (Issue #67)."""

from distill.eval.video_grounding import (
    default_multi_event_case,
    evaluate_multi_event_strategies,
    select_frames_for_strategy,
)


def test_multi_event_grounding_separates_interval_capture_from_lucky_answers():
    case = default_multi_event_case()
    outcomes = evaluate_multi_event_strategies(case)

    # Uniform 60s sampling misses both between-pick events (25s and 150s).
    uniform = outcomes["uniform"]
    assert uniform.frames_decoded <= case.frame_budget
    assert uniform.all_necessary_intervals_captured is False
    assert uniform.answer_supported is False
    assert uniform.false_completion is True

    # Scene-change exhausts budget on title, baseline, and decoy before 150s correction.
    scene = outcomes["scene_change"]
    assert scene.frames_decoded == case.frame_budget
    assert "baseline" in scene.captured_event_ids
    assert "correction" in scene.missing_event_ids
    assert scene.all_necessary_intervals_captured is False
    assert scene.false_completion is True

    # Retrieve-then-inspect captures both required windows at the same frame budget.
    rti = outcomes["retrieve_then_inspect"]
    assert rti.frames_decoded == case.frame_budget
    assert rti.all_necessary_intervals_captured is True
    assert rti.answer_supported is True
    assert rti.false_completion is False

    # Transcript-only control decodes 0 frames and stays unsupported when visuals are required.
    transcript_only = outcomes["transcript_only"]
    assert transcript_only.frames_decoded == 0
    assert transcript_only.answer_supported is False
    assert transcript_only.false_completion is True


def test_select_frames_respects_zero_budget_and_anchor_overflow():
    case = default_multi_event_case()
    zero_case = type(case)(
        case_id=case.case_id,
        duration_ms=case.duration_ms,
        frame_budget=0,
        required_events=case.required_events,
        timeline=case.timeline,
        expected_conclusion=case.expected_conclusion,
        transcript_only_sufficient=True,
    )
    assert select_frames_for_strategy(zero_case, "uniform") == ()
    outcomes = evaluate_multi_event_strategies(zero_case, claimed_correct_answer=False)
    assert outcomes["transcript_only"].answer_supported is True
    assert outcomes["transcript_only"].false_completion is False

    # More anchors than budget stops cleanly at frame_budget.
    capped = select_frames_for_strategy(
        case,
        "retrieve_then_inspect",
        cue_anchor_timestamps_ms=(0, 25_000, 90_000, 150_000, 180_000),
    )
    assert len(capped) == case.frame_budget
