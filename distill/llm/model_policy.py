# pyright: strict
"""Model capability policy helpers for provider routing."""

from __future__ import annotations

from datetime import UTC, date, datetime

XAI_MEDIA_GENERATION_MODEL_PREFIXES: tuple[str, ...] = (
    "grok-imagine-image",
    "grok-imagine-video",
)

RETIREMENT_DATE = "May 15, 2026"
RETIRED_MODELS: dict[str, str] = {
    "grok-4-1-fast-reasoning": "grok-4.6",
    "grok-4-1-fast-non-reasoning": "grok-4.20-0309-non-reasoning",
    "grok-4-fast-reasoning": "grok-4.6",
    "grok-4-fast-non-reasoning": "grok-4.20-0309-non-reasoning",
    "grok-4-0709": "grok-4.6",
    "grok-code-fast-1": "grok-4.6",
    "grok-3": "grok-4.6",
    "grok-imagine-image-pro": "grok-imagine-image",
}


ANTHROPIC_OPUS_45_RETIREMENT_DATE = date(2027, 1, 22)

ANTHROPIC_RETIRED_MODELS: dict[str, str] = {
    "claude-opus-4": "claude-opus-4-8",
    "claude-opus-4-20250514": "claude-opus-4-8",
    "claude-sonnet-4": "claude-sonnet-5-5",
    "claude-sonnet-4-20250514": "claude-sonnet-5-5",
    "claude-sonnet-4-5": "claude-sonnet-5-5",
    "claude-sonnet-4-5-20250929": "claude-sonnet-5-5",
}


def _anthropic_retirement_refusal(model: str, *, today: date | None = None) -> str:
    """Explain an exact retired direct API model ID without rewriting the route."""
    normalized = model.strip().lower()
    replacement = ANTHROPIC_RETIRED_MODELS.get(normalized)
    if replacement is not None:
        return f"Model '{model}' is retired on the Claude API. Select '{replacement}' explicitly."
    effective_date = today or datetime.now(UTC).date()
    if (
        normalized in {"claude-opus-4-5", "claude-opus-4-5-20251101"}
        and effective_date >= ANTHROPIC_OPUS_45_RETIREMENT_DATE
    ):
        return (
            f"Model '{model}' reached its published retirement date, 2027-01-22, on the "
            "Claude API. Select 'claude-opus-5-5' explicitly. Historical receipts remain readable."
        )
    return ""


def scheduled_model_refusal(model: str, *, today: date | None = None) -> str:
    """Gate published shutdown dates without rewriting historical receipts."""
    normalized = model.strip().lower()
    effective_date = today or datetime.now(UTC).date()
    if normalized == "gemini-4-argon" and effective_date >= date(2026, 12, 15):
        return (
            f"Google redirects model '{model}' to gemini-4-carbon from 2026-12-15. "
            "Select gemini-4-carbon explicitly to use that route. "
            "Historical Argon receipts remain readable."
        )
    if normalized == "gemini-2.5-pro" and effective_date >= date(2026, 12, 1):
        return (
            f"Google deprecated and redirected model '{model}' from 2026-12-01. "
            "Select gemini-3.8-flash explicitly to use that route. "
            "Historical Gemini 2.5 receipts remain readable."
        )
    if normalized == "gemini-2.5-flash" and effective_date >= date(2026, 12, 1):
        return (
            f"Google deprecated and redirected model '{model}' from 2026-12-01. "
            "Select gemini-3.5-flash-lite explicitly to use that route. "
            "Historical Gemini 2.5 receipts remain readable."
        )
    if normalized == "deep-research-pro-preview-12-2025" and effective_date >= date(2026, 10, 23):
        return (
            f"Model '{model}' reached its published earliest shutdown date, 2026-10-23. "
            "Use deep-research-preview-04-2026 for the research workflow, or "
            "gemini-3.8-flash for text analysis. Historical receipts remain readable."
        )
    return ""


def model_lifecycle_refusal(provider: str, model: str) -> str:
    """Return a direct-provider lifecycle refusal for new requests and selections."""
    if provider == "gemini":
        return scheduled_model_refusal(model)
    if provider == "anthropic":
        return _anthropic_retirement_refusal(model)
    return ""


def is_xai_media_generation_model(model: str) -> bool:
    """Return true for xAI models that belong to media generation APIs."""
    normalized = model.strip().lower()
    return normalized.startswith(XAI_MEDIA_GENERATION_MODEL_PREFIXES)


def xai_media_generation_refusal(model: str) -> str:
    """Explain why a media model cannot be used through Distill's text route."""
    return (
        f"Model '{model}' is an xAI media generation model, not a Distill text "
        "analysis model. Distill does not call xAI image or video generation APIs; "
        "configure an xAI text model such as grok-4.6 for these workloads."
    )
