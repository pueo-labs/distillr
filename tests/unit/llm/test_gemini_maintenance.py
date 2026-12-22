from datetime import date

import pytest

from distill.llm import cost, model_policy
from distill.llm.provider_catalog import validate_provider_route
from distill.llm.router import ConfigurationError, RouterConfig


@pytest.mark.parametrize(
    "day,model,expected",
    [
        (date(2026, 11, 30), "gemini-4-argon", {"input": 2.0, "output": 10.0}),
        (date(2026, 12, 1), "gemini-4-argon", {"input": 4.0, "output": 20.0}),
        (date(2026, 12, 31), "gemini-3.8-flash", {"input": 0.75, "output": 3.75}),
        (date(2027, 1, 1), "gemini-3.8-flash", {"input": 1.5, "output": 7.5}),
    ],
)
def test_published_price_boundaries(day, model, expected, monkeypatch):
    monkeypatch.setattr(cost, "_pricing_reference_date", lambda: day)
    assert cost.get_pricing(model) == expected
    assert cost.compute_cost(model, 1_000_000, 1_000_000) == sum(expected.values())


def test_shutdown_refuses_new_execution_but_preserves_historical_cost(monkeypatch):
    slug = "deep-research-pro-preview-12-2025"
    assert not model_policy.scheduled_model_refusal(slug, today=date(2026, 10, 22))
    refusal = model_policy.scheduled_model_refusal(slug, today=date(2026, 10, 23))
    assert "deep-research-preview-04-2026" in refusal
    assert cost.has_known_pricing(slug)
    monkeypatch.setattr("distill.llm.model_policy.scheduled_model_refusal", lambda _: refusal)
    with pytest.raises(ConfigurationError, match="2026-10-23"):
        RouterConfig(provider="gemini", model=slug).resolve("analysis")


def test_argon_cutover_requires_explicit_carbon_selection(monkeypatch):
    assert not model_policy.scheduled_model_refusal("gemini-4-argon", today=date(2026, 12, 14))
    refusal = model_policy.scheduled_model_refusal("Gemini-4-Argon", today=date(2026, 12, 15))
    assert "gemini-4-carbon" in refusal

    scheduled_refusal = model_policy.scheduled_model_refusal

    def cutover(model):
        return scheduled_refusal(model, today=date(2026, 12, 15))

    monkeypatch.setattr("distill.llm.model_policy.scheduled_model_refusal", cutover)
    with pytest.raises(ConfigurationError, match="2026-12-15"):
        RouterConfig(provider="gemini", model="gemini-4-argon").resolve("analysis")
    with pytest.raises(ValueError, match="gemini-4-carbon"):
        validate_provider_route("gemini", "gemini-4-argon")

    assert validate_provider_route("gemini", "gemini-4-carbon") == ("gemini", "gemini-4-carbon")
    assert RouterConfig(provider="ollama", model="gemini-4-argon").resolve("analysis") == (
        "ollama",
        "gemini-4-argon",
    )
    monkeypatch.setattr(cost, "_pricing_reference_date", lambda: date(2026, 12, 15))
    assert cost.has_known_pricing("gemini-4-argon")
    assert cost.compute_cost("gemini-4-carbon", 1_000_000, 1_000_000) == 24.0


@pytest.mark.parametrize(
    "model,replacement",
    [
        ("gemini-2.5-pro", "gemini-3.8-flash"),
        ("gemini-2.5-flash", "gemini-3.5-flash-lite"),
    ],
)
def test_gemini_2_5_cutover_refuses_new_routes_but_keeps_historical_pricing(
    model: str, replacement: str
) -> None:
    assert not model_policy.scheduled_model_refusal(model, today=date(2026, 11, 30))
    refusal = model_policy.scheduled_model_refusal(model, today=date(2026, 12, 1))
    assert replacement in refusal
    assert "2026-12-01" in refusal
    assert cost.has_known_pricing(model)
    with pytest.raises(ValueError, match=replacement):
        validate_provider_route("gemini", model)
    with pytest.raises(ConfigurationError, match=replacement):
        RouterConfig(provider="gemini", model=model).resolve("analysis")
