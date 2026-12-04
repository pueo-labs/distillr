# pyright: strict
"""Duration-based speech transcription prices and bounds."""

from __future__ import annotations

import math

# Cloud speech-to-text pricing, USD per hour of audio (batch rates). Local
# faster-whisper is free. Keyed by the provider/model string TranscriptionResult
# reports, so both are accepted.
TRANSCRIPTION_PRICING: dict[str, float] = {
    "xai-grok-stt": 0.10,
    "grok-stt": 0.10,
    "openai": 0.36,
    "whisper-1": 0.36,
    "gpt-transcribe": 0.27,
    "local": 0.0,
    "faster-whisper": 0.0,
}
MAX_TRANSCRIPTION_DURATION_SECONDS = 10 * 365 * 24 * 60 * 60


def normalize_transcription_duration(seconds: object) -> float:
    """Return a finite, nonnegative duration within the accounting bound."""

    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ValueError("transcription duration must be a real number")
    try:
        normalized = float(seconds)
    except (OverflowError, ValueError) as exc:
        raise ValueError("transcription duration is outside the supported range") from exc
    if (
        not math.isfinite(normalized)
        or normalized < 0
        or normalized > MAX_TRANSCRIPTION_DURATION_SECONDS
    ):
        raise ValueError(
            "transcription duration must be finite and between 0 and "
            f"{MAX_TRANSCRIPTION_DURATION_SECONDS} seconds"
        )
    return normalized


def _transcription_price_key(provider: str, model: str) -> str:
    return model if provider == "openai" and model else provider


def transcription_cost(provider: str, seconds: object, *, model: str = "") -> float:
    """USD for ``seconds`` of audio at ``provider``'s per-hour STT rate.

    Returns 0 for local/unknown providers. ``provider`` is the provider or model
    string from ``TranscriptionResult`` (e.g. ``"xai-grok-stt"``, ``"whisper-1"``).
    """
    duration = normalize_transcription_duration(seconds)
    rate = TRANSCRIPTION_PRICING.get(_transcription_price_key(provider, model), 0.0)
    return rate * duration / 3600.0


def has_known_transcription_pricing(provider: str, *, model: str = "") -> bool:
    """Return whether *provider* has an explicit duration-based rate."""

    return _transcription_price_key(provider, model) in TRANSCRIPTION_PRICING
