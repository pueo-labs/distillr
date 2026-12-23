"""Shared types for parent and child transcription boundaries."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


def _empty_notes() -> list[str]:
    return []


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    """One timed transcript segment compatible with caption-evidence.v1."""

    start_ms: int
    end_ms: int
    text: str

    def to_dict(self) -> dict[str, int | str]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
        }


@dataclass(slots=True)
class TranscriptionResult:
    text: str
    provider: str
    model: str
    language: str = ""
    duration_s: float = 0.0
    notes: list[str] = field(default_factory=_empty_notes)
    segments: tuple[TranscriptSegment, ...] = ()


ProgressCallback = Callable[[float, float, int], None]


class LocalTranscriptionUnavailable(RuntimeError):
    """The local transcription route cannot safely complete the request."""
