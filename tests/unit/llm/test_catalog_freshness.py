# pyright: strict
"""Tests for provider catalog freshness warnings and upcoming notices (#78)."""

from __future__ import annotations

from datetime import date

from distill.llm.provider_catalog import (
    CATALOG_STALE_AFTER_DAYS,
    catalog_freshness_status,
    stale_provider_catalogs,
    upcoming_catalog_notices,
)


def test_catalog_freshness_boundary_and_local_providers() -> None:
    assert CATALOG_STALE_AFTER_DAYS == 30
    assert catalog_freshness_status("ollama", as_of=date(2026, 12, 22)) is None
    assert catalog_freshness_status("lmstudio", as_of=date(2026, 12, 22)) is None
    assert catalog_freshness_status("agent", as_of=date(2026, 12, 22)) is None

    # Exact 30d vs 31d boundary on openrouter (verified 2026-10-06).
    day_30 = catalog_freshness_status("openrouter", as_of=date(2026, 11, 5))
    assert day_30 is not None
    assert day_30.age_days == 30
    assert day_30.stale is False

    day_31 = catalog_freshness_status("openrouter", as_of=date(2026, 11, 6))
    assert day_31 is not None
    assert day_31.age_days == 31
    assert day_31.stale is True

    # On 2026-12-22: xai/gemini/anthropic are 16d old (fresh); openrouter is 77d (stale).
    stale = stale_provider_catalogs(as_of=date(2026, 12, 22))
    assert [item.provider for item in stale] == ["openrouter"]
    assert stale[0].age_days == 77
    assert stale[0].to_dict()["stale"] is True

    # Future verification date clamps age_days to 0.
    future = catalog_freshness_status("gemini", as_of=date(2026, 12, 1))
    assert future is not None
    assert future.age_days == 0
    assert future.stale is False


def test_upcoming_catalog_notices_dates_and_filters() -> None:
    dec22 = upcoming_catalog_notices(as_of=date(2026, 12, 22))
    assert [(n.provider, n.model, n.effective_date, n.days_until) for n in dec22] == [
        ("gemini", "gemini-3.8-flash", "2026-12-31", 9),
        ("gemini", "gemini-4-*", "2027-01-12", 21),
    ]
    assert dec22[0].to_dict()["kind"] == "pricing_change"

    jan01 = upcoming_catalog_notices(as_of=date(2027, 1, 1))
    assert [(n.provider, n.model, n.effective_date) for n in jan01] == [
        ("gemini", "gemini-4-*", "2027-01-12"),
        ("anthropic", "claude-opus-4-5", "2027-01-22"),
    ]

    assert upcoming_catalog_notices(as_of=date(2027, 2, 1)) == []

    # Provider and model filters including Gemini 4 prefix matching.
    gem4 = upcoming_catalog_notices(
        provider="gemini",
        model="gemini-4-hydrogen",
        as_of=date(2026, 12, 22),
    )
    assert [n.model for n in gem4] == ["gemini-4-*"]

    exact = upcoming_catalog_notices(
        provider="anthropic",
        model="claude-opus-4-5",
        as_of=date(2027, 1, 1),
    )
    assert [n.model for n in exact] == ["claude-opus-4-5"]

    none_match = upcoming_catalog_notices(
        provider="xai",
        model="grok-4.6",
        as_of=date(2026, 12, 22),
    )
    assert none_match == []
