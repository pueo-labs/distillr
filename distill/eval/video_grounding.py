# pyright: strict
"""Offline multi-event visual grounding benchmark for video evidence (Issue #67).

Separates "all necessary evidence intervals captured" from final-answer
correctness on a frozen synthetic slide timeline containing a baseline, a later
correction between periodic picks, a repeated-slide decoy, and an unrelated
transition decoy. No downloads, model calls, or external dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "EventWindow",
    "MultiEventCase",
    "SamplingOutcome",
    "SamplingStrategy",
    "SyntheticFrame",
    "default_multi_event_case",
    "evaluate_multi_event_strategies",
    "select_frames_for_strategy",
]

SamplingStrategy = Literal[
    "uniform",
    "scene_change",
    "retrieve_then_inspect",
    "transcript_only",
]


@dataclass(frozen=True, slots=True)
class EventWindow:
    """One answer-critical time interval that must be observed for full support."""

    event_id: str
    start_ms: int
    end_ms: int
    required_fact: str


@dataclass(frozen=True, slots=True)
class SyntheticFrame:
    """One synthetic video frame on a deterministic timeline."""

    timestamp_ms: int
    scene_changed: bool
    is_decoy: bool
    visible_fact: str


@dataclass(frozen=True, slots=True)
class MultiEventCase:
    """Frozen multi-event slide fixture with baseline, correction, and decoys."""

    case_id: str
    duration_ms: int
    frame_budget: int
    required_events: tuple[EventWindow, ...]
    timeline: tuple[SyntheticFrame, ...]
    expected_conclusion: str
    transcript_only_sufficient: bool


@dataclass(frozen=True, slots=True)
class SamplingOutcome:
    """Per-strategy grounding metrics separating interval capture from answer."""

    strategy: SamplingStrategy
    frames_decoded: int
    sampled_timestamps_ms: tuple[int, ...]
    captured_event_ids: tuple[str, ...]
    missing_event_ids: tuple[str, ...]
    all_necessary_intervals_captured: bool
    answer_supported: bool
    false_completion: bool


def default_multi_event_case() -> MultiEventCase:
    """Synthetic 240s slide deck with baseline and correction between 60s picks."""
    return MultiEventCase(
        case_id="synthetic-baseline-and-correction-v1",
        duration_ms=240_000,
        frame_budget=4,
        required_events=(
            EventWindow(
                event_id="baseline",
                start_ms=20_000,
                end_ms=35_000,
                required_fact="Baseline throughput: 12 req/s (n=12 sites)",
            ),
            EventWindow(
                event_id="correction",
                start_ms=145_000,
                end_ms=160_000,
                required_fact="Correction: 5 of 12 sites completed; 7 excluded",
            ),
        ),
        timeline=(
            SyntheticFrame(0, True, False, "Title slide"),
            SyntheticFrame(25_000, True, False, "Baseline throughput: 12 req/s (n=12 sites)"),
            SyntheticFrame(60_000, False, True, "Title slide"),
            SyntheticFrame(90_000, True, True, "Unrelated architecture diagram"),
            SyntheticFrame(110_000, True, True, "Unrelated sponsor transition"),
            SyntheticFrame(120_000, False, True, "Title slide"),
            SyntheticFrame(150_000, True, False, "Correction: 5 of 12 sites completed; 7 excluded"),
            SyntheticFrame(180_000, True, True, "Unrelated demo transition"),
            SyntheticFrame(210_000, False, True, "Closing slide"),
        ),
        expected_conclusion="5 of 12 sites completed (baseline 12 req/s before 7-site exclusion)",
        transcript_only_sufficient=False,
    )


def _select_uniform(case: MultiEventCase, budget: int) -> tuple[SyntheticFrame, ...]:
    step = case.duration_ms // budget
    targets = tuple(i * step for i in range(budget))
    selected: list[SyntheticFrame] = []
    seen_ts: set[int] = set()
    for target in targets:
        nearest = min(case.timeline, key=lambda frame: abs(frame.timestamp_ms - target))
        if nearest.timestamp_ms not in seen_ts:
            seen_ts.add(nearest.timestamp_ms)
            selected.append(nearest)
    return tuple(selected)


def _select_retrieve_then_inspect(
    case: MultiEventCase,
    budget: int,
    cue_anchor_timestamps_ms: Sequence[int],
) -> tuple[SyntheticFrame, ...]:
    picked: list[SyntheticFrame] = []
    seen: set[int] = set()
    for anchor_ms in cue_anchor_timestamps_ms:
        if len(picked) >= budget:
            break
        nearest = min(case.timeline, key=lambda frame: abs(frame.timestamp_ms - anchor_ms))
        if nearest.timestamp_ms not in seen:
            seen.add(nearest.timestamp_ms)
            picked.append(nearest)
    for frame in case.timeline:
        if len(picked) >= budget:
            break
        if frame.scene_changed and frame.timestamp_ms not in seen:
            seen.add(frame.timestamp_ms)
            picked.append(frame)
    return tuple(picked)


def select_frames_for_strategy(
    case: MultiEventCase,
    strategy: SamplingStrategy,
    *,
    cue_anchor_timestamps_ms: Sequence[int] = (),
) -> tuple[SyntheticFrame, ...]:
    """Select up to ``case.frame_budget`` frames under one deterministic strategy."""
    budget = max(0, case.frame_budget)
    if strategy == "transcript_only" or budget == 0:
        return ()
    if strategy == "uniform":
        return _select_uniform(case, budget)
    if strategy == "scene_change":
        changed = [frame for frame in case.timeline if frame.scene_changed]
        return tuple(changed[:budget])
    return _select_retrieve_then_inspect(case, budget, cue_anchor_timestamps_ms)


def evaluate_multi_event_strategies(
    case: MultiEventCase,
    *,
    cue_anchor_timestamps_ms: Sequence[int] = (24_000, 152_000),
    claimed_correct_answer: bool = True,
) -> dict[SamplingStrategy, SamplingOutcome]:
    """Evaluate all four strategies at the same decoded-frame budget."""
    results: dict[SamplingStrategy, SamplingOutcome] = {}
    for strategy in ("uniform", "scene_change", "retrieve_then_inspect", "transcript_only"):
        frames = select_frames_for_strategy(
            case,
            strategy,
            cue_anchor_timestamps_ms=cue_anchor_timestamps_ms,
        )
        captured: list[str] = []
        missing: list[str] = []
        for event in case.required_events:
            hit = any(event.start_ms <= frame.timestamp_ms <= event.end_ms for frame in frames)
            if hit:
                captured.append(event.event_id)
            else:
                missing.append(event.event_id)
        all_captured = not missing
        supported = (
            case.transcript_only_sufficient if strategy == "transcript_only" else all_captured
        )
        false_completion = claimed_correct_answer and not supported
        results[strategy] = SamplingOutcome(
            strategy=strategy,
            frames_decoded=len(frames),
            sampled_timestamps_ms=tuple(frame.timestamp_ms for frame in frames),
            captured_event_ids=tuple(captured),
            missing_event_ids=tuple(missing),
            all_necessary_intervals_captured=all_captured,
            answer_supported=supported,
            false_completion=false_completion,
        )
    return results
