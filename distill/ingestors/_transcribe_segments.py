# pyright: strict
"""Segment-draining and timestamp-clamping helpers for local Whisper decode."""

from __future__ import annotations

import math
import time
from collections.abc import Iterable
from typing import Any

from distill.ingestors._transcribe_types import (
    LocalTranscriptionUnavailable,
    ProgressCallback,
    TranscriptSegment,
)


def segment_ms(value: object, *, fallback: int) -> int:
    """Convert a finite non-negative second timestamp to rounded milliseconds."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return fallback
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0:
        return fallback
    return round(numeric * 1000.0)


def drain_segments_with_timings(
    segments: Iterable[Any],
    *,
    progress: ProgressCallback | None,
    progress_interval_s: float,
    total_audio_s: float,
    preserve_timestamps: bool = False,
) -> tuple[list[str], int, float, tuple[TranscriptSegment, ...]]:
    """Materialize Whisper's segment generator with optional bounded timings."""
    text_parts: list[str] = []
    timed_segments: list[TranscriptSegment] = []
    word_count = 0
    last_seg_end = 0.0
    last_progress_at = time.monotonic()
    try:
        for seg in segments:
            chunk = (getattr(seg, "text", "") or "").strip()
            if chunk:
                text_parts.append(chunk)
                word_count += len(chunk.split())
                if preserve_timestamps:
                    start_ms = segment_ms(getattr(seg, "start", None), fallback=0)
                    end_ms = max(start_ms, segment_ms(getattr(seg, "end", None), fallback=start_ms))
                    timed_segments.append(
                        TranscriptSegment(start_ms=start_ms, end_ms=end_ms, text=chunk)
                    )
            last_seg_end = float(getattr(seg, "end", last_seg_end) or last_seg_end)
            if (
                progress is not None
                and (time.monotonic() - last_progress_at) >= progress_interval_s
            ):
                progress(last_seg_end, total_audio_s, word_count)
                last_progress_at = time.monotonic()
    except RuntimeError as exc:
        msg = str(exc).lower()
        if "out of memory" in msg or "cuda" in msg:
            raise LocalTranscriptionUnavailable(
                f"CUDA out of memory during decode after {word_count} words "
                f"({last_seg_end:.0f}s of {total_audio_s:.0f}s). Free VRAM, "
                "lower batch size, or set DISTILL_TRANSCRIBE=cloud."
            ) from exc
        raise
    return text_parts, word_count, last_seg_end, tuple(timed_segments)


def drain_segments(
    segments: Iterable[Any],
    *,
    progress: ProgressCallback | None,
    progress_interval_s: float,
    total_audio_s: float,
) -> tuple[list[str], int, float]:
    """Materialize Whisper's segment generator into text strings and counters."""
    text_parts, word_count, last_seg_end, _ = drain_segments_with_timings(
        segments,
        progress=progress,
        progress_interval_s=progress_interval_s,
        total_audio_s=total_audio_s,
        preserve_timestamps=False,
    )
    return text_parts, word_count, last_seg_end
