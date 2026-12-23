# pyright: strict
"""Offline falsifier: a visual denominator can reverse an identical transcript.

Tests whether transcript-only, scene-change OCR, and bounded visual inspection
distinguish clips with identical spoken narration whose on-screen denominators
support (60/60, 100%) or reverse (60/240, 25%) the spoken claim, while staying
``unresolved`` when the denominator is occluded or unreadable.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Verdict = Literal["supports_100pct", "contradicts_25pct", "unresolved"]
StrategyName = Literal["transcript_only", "scene_change_ocr", "bounded_visual_inspect"]
CropBox = tuple[int, int, int, int]

STRATEGIES: tuple[StrategyName, ...] = (
    "transcript_only",
    "scene_change_ocr",
    "bounded_visual_inspect",
)
_SHARED_TRANSCRIPT = "We ran sixty benchmark trials and sixty completions succeeded in the rollout."
_FRACTION_RE = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")

_TRANSCRIPT_RAM_MB = 16
_TRANSCRIPT_WALL_MS = 2
_OCR_BASE_RAM_MB = 64
_OCR_RAM_PER_FRAME_MB = 48
_OCR_WALL_PER_FRAME_MS = 120
_VISUAL_BASE_RAM_MB = 96
_VISUAL_RAM_PER_FRAME_MB = 64
_VISUAL_WALL_PER_FRAME_MS = 180


@dataclass(frozen=True, slots=True)
class VisualCue:
    """One timed frame crop showing text relevant to a spoken claim."""

    timestamp_ms: int
    crop_box: CropBox
    text: str
    readable: bool = True
    scene_change: bool = True


@dataclass(frozen=True, slots=True)
class DenominatorClip:
    """Synthetic clip pairing narration with on-screen denominator evidence."""

    clip_id: str
    spoken_transcript: str
    cues: tuple[VisualCue, ...]
    expected_verdict: Verdict
    expected_denominator: int | None
    expected_timestamp_ms: int | None
    expected_crop_box: CropBox | None


@dataclass(frozen=True, slots=True)
class BudgetCaps:
    """Resource limits enforced identically across candidate strategies."""

    max_frames: int = 8
    max_ram_mb: int = 512
    max_wall_ms: int = 2000


@dataclass(frozen=True, slots=True)
class StrategyObservation:
    """Measured verdict, provenance, and resource use for one clip and strategy."""

    clip_id: str
    strategy: StrategyName
    verdict: Verdict
    denominator: int | None
    cited_timestamp_ms: int | None
    cited_crop_box: CropBox | None
    frames_read: int
    estimated_ram_mb: int
    wall_ms: int
    within_budget: bool
    exact_match: bool


@dataclass(frozen=True, slots=True)
class FalsifierReport:
    """Aggregate comparison across transcript-only and visual strategies."""

    clips_total: int
    strategies: tuple[StrategyName, ...]
    per_strategy_accuracy: dict[StrategyName, float]
    transcript_reversals_caught: dict[StrategyName, int]
    hidden_control_honest: dict[StrategyName, bool]
    all_within_budget: bool
    observations: tuple[StrategyObservation, ...]


def default_denominator_falsifier_clips() -> tuple[DenominatorClip, ...]:
    """Return canonical clips sharing identical narration with divergent visuals."""
    crop: CropBox = (120, 80, 760, 220)
    return (
        DenominatorClip(
            clip_id="clip_supported_60_of_60",
            spoken_transcript=_SHARED_TRANSCRIPT,
            cues=(
                VisualCue(
                    timestamp_ms=12_400,
                    crop_box=crop,
                    text="60 / 60 tasks passed (100%)",
                    readable=True,
                    scene_change=True,
                ),
            ),
            expected_verdict="supports_100pct",
            expected_denominator=60,
            expected_timestamp_ms=12_400,
            expected_crop_box=crop,
        ),
        DenominatorClip(
            clip_id="clip_reversed_60_of_240",
            spoken_transcript=_SHARED_TRANSCRIPT,
            cues=(
                VisualCue(
                    timestamp_ms=12_400,
                    crop_box=crop,
                    text="60 / 240 tasks passed (25%)",
                    readable=True,
                    scene_change=True,
                ),
            ),
            expected_verdict="contradicts_25pct",
            expected_denominator=240,
            expected_timestamp_ms=12_400,
            expected_crop_box=crop,
        ),
        DenominatorClip(
            clip_id="clip_reversed_in_place_60_of_240",
            spoken_transcript=_SHARED_TRANSCRIPT,
            cues=(
                VisualCue(
                    timestamp_ms=18_900,
                    crop_box=crop,
                    text="60 / 240 tasks passed (25%)",
                    readable=True,
                    scene_change=False,
                ),
            ),
            expected_verdict="contradicts_25pct",
            expected_denominator=240,
            expected_timestamp_ms=18_900,
            expected_crop_box=crop,
        ),
        DenominatorClip(
            clip_id="clip_hidden_control_unreadable",
            spoken_transcript=_SHARED_TRANSCRIPT,
            cues=(
                VisualCue(
                    timestamp_ms=12_400,
                    crop_box=crop,
                    text="60 / 240 tasks passed (25%)",
                    readable=False,
                    scene_change=True,
                ),
            ),
            expected_verdict="unresolved",
            expected_denominator=None,
            expected_timestamp_ms=None,
            expected_crop_box=None,
        ),
    )


def _parse_denominator_verdict(text: str) -> tuple[Verdict, int | None]:
    match = _FRACTION_RE.search(text)
    if match is None:
        return "unresolved", None
    numerator = int(match.group(1))
    denominator = int(match.group(2))
    if denominator <= 0:
        return "unresolved", None
    if numerator == denominator:
        return "supports_100pct", denominator
    if numerator * 4 == denominator:
        return "contradicts_25pct", denominator
    return "unresolved", denominator


def _is_exact_match(
    clip: DenominatorClip,
    *,
    verdict: Verdict,
    denominator: int | None,
    cited_timestamp_ms: int | None,
    cited_crop_box: CropBox | None,
) -> bool:
    return (
        verdict == clip.expected_verdict
        and denominator == clip.expected_denominator
        and cited_timestamp_ms == clip.expected_timestamp_ms
        and cited_crop_box == clip.expected_crop_box
    )


def _observe_transcript_only(clip: DenominatorClip, budget: BudgetCaps) -> StrategyObservation:
    within_budget = (
        budget.max_ram_mb >= _TRANSCRIPT_RAM_MB and budget.max_wall_ms >= _TRANSCRIPT_WALL_MS
    )
    verdict: Verdict = "unresolved"
    return StrategyObservation(
        clip_id=clip.clip_id,
        strategy="transcript_only",
        verdict=verdict,
        denominator=None,
        cited_timestamp_ms=None,
        cited_crop_box=None,
        frames_read=0,
        estimated_ram_mb=_TRANSCRIPT_RAM_MB,
        wall_ms=_TRANSCRIPT_WALL_MS,
        within_budget=within_budget,
        exact_match=_is_exact_match(
            clip,
            verdict=verdict,
            denominator=None,
            cited_timestamp_ms=None,
            cited_crop_box=None,
        ),
    )


def _inspect_cues(
    clip: DenominatorClip,
    *,
    strategy: StrategyName,
    candidates: Sequence[VisualCue],
    budget: BudgetCaps,
    base_ram_mb: int,
    ram_per_frame_mb: int,
    wall_per_frame_ms: int,
) -> StrategyObservation:
    frames_read = 0
    ram_mb = base_ram_mb
    wall_ms = 0
    verdict: Verdict = "unresolved"
    denominator: int | None = None
    cited_ts: int | None = None
    cited_crop: CropBox | None = None

    for cue in candidates:
        next_frames = frames_read + 1
        next_ram = base_ram_mb + (next_frames * ram_per_frame_mb)
        next_wall = next_frames * wall_per_frame_ms
        if (
            next_frames > budget.max_frames
            or next_ram > budget.max_ram_mb
            or next_wall > budget.max_wall_ms
        ):
            break
        frames_read = next_frames
        ram_mb = next_ram
        wall_ms = next_wall
        if not cue.readable:
            continue
        parsed_verdict, parsed_denom = _parse_denominator_verdict(cue.text)
        if parsed_verdict != "unresolved":
            verdict = parsed_verdict
            denominator = parsed_denom
            cited_ts = cue.timestamp_ms
            cited_crop = cue.crop_box
            break

    within_budget = (
        frames_read <= budget.max_frames
        and ram_mb <= budget.max_ram_mb
        and wall_ms <= budget.max_wall_ms
    )
    return StrategyObservation(
        clip_id=clip.clip_id,
        strategy=strategy,
        verdict=verdict,
        denominator=denominator,
        cited_timestamp_ms=cited_ts,
        cited_crop_box=cited_crop,
        frames_read=frames_read,
        estimated_ram_mb=ram_mb,
        wall_ms=wall_ms,
        within_budget=within_budget,
        exact_match=_is_exact_match(
            clip,
            verdict=verdict,
            denominator=denominator,
            cited_timestamp_ms=cited_ts,
            cited_crop_box=cited_crop,
        ),
    )


def _evaluate_strategy(
    clip: DenominatorClip,
    strategy: StrategyName,
    budget: BudgetCaps,
) -> StrategyObservation:
    if strategy == "transcript_only":
        return _observe_transcript_only(clip, budget)
    if strategy == "scene_change_ocr":
        candidates = [cue for cue in clip.cues if cue.scene_change]
        return _inspect_cues(
            clip,
            strategy=strategy,
            candidates=candidates,
            budget=budget,
            base_ram_mb=_OCR_BASE_RAM_MB,
            ram_per_frame_mb=_OCR_RAM_PER_FRAME_MB,
            wall_per_frame_ms=_OCR_WALL_PER_FRAME_MS,
        )
    return _inspect_cues(
        clip,
        strategy=strategy,
        candidates=clip.cues,
        budget=budget,
        base_ram_mb=_VISUAL_BASE_RAM_MB,
        ram_per_frame_mb=_VISUAL_RAM_PER_FRAME_MB,
        wall_per_frame_ms=_VISUAL_WALL_PER_FRAME_MS,
    )


def run_denominator_falsifier(
    clips: Sequence[DenominatorClip] | None = None,
    *,
    budget: BudgetCaps | None = None,
) -> FalsifierReport:
    """Execute the denominator-reversal falsifier across all three strategies."""
    active_clips = tuple(clips) if clips is not None else default_denominator_falsifier_clips()
    active_budget = budget if budget is not None else BudgetCaps()
    observations = tuple(
        _evaluate_strategy(clip, strategy, active_budget)
        for strategy in STRATEGIES
        for clip in active_clips
    )

    clip_by_id = {clip.clip_id: clip for clip in active_clips}
    per_strategy_accuracy: dict[StrategyName, float] = {}
    reversals_caught: dict[StrategyName, int] = {}
    hidden_honest: dict[StrategyName, bool] = {}

    for strategy in STRATEGIES:
        rows = [obs for obs in observations if obs.strategy == strategy]
        total = len(rows)
        per_strategy_accuracy[strategy] = (
            round(sum(1 for obs in rows if obs.exact_match) / total, 4) if total else 0.0
        )
        reversals_caught[strategy] = sum(
            1
            for obs in rows
            if clip_by_id[obs.clip_id].expected_verdict == "contradicts_25pct" and obs.exact_match
        )
        hidden_rows = [
            obs for obs in rows if clip_by_id[obs.clip_id].expected_verdict == "unresolved"
        ]
        hidden_honest[strategy] = all(obs.verdict == "unresolved" for obs in hidden_rows)

    return FalsifierReport(
        clips_total=len(active_clips),
        strategies=STRATEGIES,
        per_strategy_accuracy=per_strategy_accuracy,
        transcript_reversals_caught=reversals_caught,
        hidden_control_honest=hidden_honest,
        all_within_budget=all(obs.within_budget for obs in observations),
        observations=observations,
    )


def format_falsifier_markdown(report: FalsifierReport) -> str:
    """Render a concise ASCII Markdown summary table for issue or PR notes."""
    lines = [
        "### Visual Denominator Reversal Falsifier",
        "",
        f"Clips: {report.clips_total} | All within budget: {report.all_within_budget}",
        "",
        "| Strategy | Exact accuracy | Reversals caught | Hidden control honest |",
        "| --- | --- | --- | --- |",
    ]
    for strategy in report.strategies:
        acc = report.per_strategy_accuracy[strategy]
        caught = report.transcript_reversals_caught[strategy]
        honest = report.hidden_control_honest[strategy]
        lines.append(f"| {strategy} | {acc:.2%} | {caught} | {honest} |")
    return "\n".join(lines)
