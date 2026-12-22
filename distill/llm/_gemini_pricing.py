# pyright: strict
"""Date-windowed Gemini pricing helpers shared by ``distill.llm.cost``."""

from __future__ import annotations

from datetime import date

GEMINI_4_CACHE_WRITE_START = date(2027, 1, 12)
GEMINI_4_CACHE_WRITE_MIN_INPUT = 4_096
GEMINI_4_CACHE_WRITE_MULTIPLIER = 1.25
GEMINI_4_CACHE_WRITE_MODELS = frozenset(
    {
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
    }
)


def is_gemini_4_cache_write_model(model: str) -> bool:
    """Return whether *model* is a direct Gemini 4 route subject to cache-write pricing."""
    route_id = model.strip().lower()
    if "/" in route_id or "batch" in route_id:
        return False
    return route_id in GEMINI_4_CACHE_WRITE_MODELS or any(
        route_id.startswith(f"{name}-") for name in GEMINI_4_CACHE_WRITE_MODELS
    )


def gemini_4_input_multiplier(model: str, input_tokens: int, *, reference_date: date) -> float:
    """Return the conservative input-rate multiplier for Gemini 4 cache writes."""
    if (
        is_gemini_4_cache_write_model(model)
        and input_tokens >= GEMINI_4_CACHE_WRITE_MIN_INPUT
        and reference_date >= GEMINI_4_CACHE_WRITE_START
    ):
        return GEMINI_4_CACHE_WRITE_MULTIPLIER
    return 1.0
