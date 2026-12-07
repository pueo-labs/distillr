# pyright: strict
"""Tests for the provider catalog used by CLI routing UX."""

from __future__ import annotations

import pytest

from distill.llm.cost import compute_cost, has_known_pricing
from distill.llm.provider_catalog import (
    default_model_for_provider,
    infer_cloud_provider_for_model,
    known_models_for_provider,
    normalize_provider_name,
    price_summary,
    pricing_audit_for_provider,
    validate_provider_route,
)


def test_normalize_provider_aliases() -> None:
    assert normalize_provider_name("Google") == "gemini"
    assert normalize_provider_name("grok") == "xai"
    assert normalize_provider_name("claude") == "anthropic"


def test_normalize_provider_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="Unknown provider"):
        normalize_provider_name("azure")


def test_default_models() -> None:
    assert default_model_for_provider("xai") == "grok-4.6"
    assert default_model_for_provider("gemini") == "gemini-3.8-flash"
    assert default_model_for_provider("anthropic") == "claude-sonnet-5"
    assert default_model_for_provider("ollama") == ""
    assert default_model_for_provider("openrouter") == "deepseek/deepseek-v4.1-flash"


def test_openrouter_catalog_includes_deepseek_models() -> None:
    models = known_models_for_provider("openrouter")
    assert models[0] == "deepseek/deepseek-v4.1-flash"
    assert "deepseek/deepseek-v4-flash" in models
    assert "deepseek/deepseek-v4-pro" in models
    assert "deepseek/deepseek-v4-pro-0813" in models
    assert "deepseek/deepseek-v3.2" in models
    assert "deepseek/deepseek-chat" in models
    assert "deepseek/deepseek-r1" in models
    assert "z-ai/glm-5.3-flash" in models
    assert "z-ai/glm-5.3" in models
    assert "qwen/qwen3.8-flash" in models
    assert "qwen/qwen3.8-max-0902" in models
    assert {
        "z-ai/glm-5.3-flashx",
        "z-ai/glm-5.3-prime",
        "qwen/qwen3.8-max-prime",
        "qwen/qwen3.8-omni-flash",
        "x-ai/grok-4.7",
        "google/gemini-3.8-flash",
        "anthropic/claude-opus-5.5",
        "anthropic/claude-sonnet-5.5",
    }.issubset(models)


def test_gemini_catalog_includes_new_flash_models() -> None:
    models = known_models_for_provider("gemini")
    assert models == [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
    ]


def test_current_xai_and_anthropic_models_are_catalogued() -> None:
    xai_models = known_models_for_provider("xai")
    anthropic_models = known_models_for_provider("anthropic")

    assert xai_models[0] == "grok-4.6"
    assert "grok-4.7" in xai_models
    assert "grok-build-0.1" in xai_models
    assert compute_cost("grok-build-0.1", 100_000, 100_000) == pytest.approx(0.30)
    assert compute_cost("grok-build-0.1", 200_000, 100_000) == pytest.approx(0.80)
    assert "grok-4.5" in xai_models
    assert "grok-4.3" in xai_models
    assert "grok-4.20-0309-non-reasoning" in xai_models
    assert "grok-4.20-non-reasoning" not in xai_models
    assert "claude-fable-5-1" in anthropic_models
    assert "claude-fable-5.1" not in anthropic_models
    assert "claude-opus-5.5" not in anthropic_models
    assert "claude-sonnet-5.5" not in anthropic_models
    assert "claude-fable-5" in anthropic_models
    assert "claude-opus-5" in anthropic_models
    assert "claude-opus-5-5" in anthropic_models
    assert "claude-sonnet-5-5" in anthropic_models
    assert "claude-sonnet-5" in anthropic_models


def test_infer_cloud_provider_for_model() -> None:
    assert infer_cloud_provider_for_model("gemini-3.8-flash") == "gemini"
    assert infer_cloud_provider_for_model("gemini-3.7-flash") == "gemini"
    assert infer_cloud_provider_for_model("gemini-3.6-flash") == "gemini"
    assert infer_cloud_provider_for_model("grok-4.6") == "xai"
    assert infer_cloud_provider_for_model("claude-sonnet-5") == "anthropic"
    assert infer_cloud_provider_for_model("deepseek/deepseek-v4.1-flash") == "openrouter"
    assert infer_cloud_provider_for_model("z-ai/glm-5.3-flash") == "openrouter"
    assert infer_cloud_provider_for_model("qwen/qwen3.8-flash") == "openrouter"
    assert infer_cloud_provider_for_model("qwen3.5:27b") == ""


def test_validate_provider_route_rejects_cross_family() -> None:
    with pytest.raises(ValueError, match="belongs to provider"):
        validate_provider_route("xai", "gemini-3.6-flash")


def test_validate_provider_route_accepts_matching_pair() -> None:
    assert validate_provider_route("gemini", "gemini-3.5-flash-lite") == (
        "gemini",
        "gemini-3.5-flash-lite",
    )


def test_validate_openrouter_requires_concrete_model_slug() -> None:
    assert validate_provider_route("openrouter", "x-ai/grok-4.6") == (
        "openrouter",
        "x-ai/grok-4.6",
    )
    with pytest.raises(ValueError, match="router models"):
        validate_provider_route("openrouter", "openrouter/auto")
    with pytest.raises(ValueError, match="lowercase concrete"):
        validate_provider_route("openrouter", "anthropic/claude-sonnet-4:free")


def test_price_summary_for_catalog_models() -> None:
    from distill.llm.cost import get_pricing

    rates = get_pricing("gemini-3.6-flash")
    summary = price_summary("gemini-3.6-flash")
    assert f"{rates['input']:.2f}" in summary
    assert f"{rates['output']:.2f}" in summary
    assert "0.30" in price_summary("gemini-3.5-flash-lite")
    assert "200,000+" in price_summary("grok-4.6")
    assert "$4.00/$12.00" in price_summary("grok-4.6")


@pytest.mark.parametrize("provider", ["xai", "gemini", "anthropic", "openrouter"])
def test_routable_cloud_catalogs_have_auditable_pricing_sources(provider: str) -> None:
    audit = pricing_audit_for_provider(provider)
    expected_date = "2026-10-06" if provider == "openrouter" else "2026-12-06"
    assert audit["verified_on"] == expected_date
    assert audit["source"].startswith("https://")


def test_local_and_host_routes_do_not_claim_vendor_pricing_sources() -> None:
    assert pricing_audit_for_provider("ollama") == {}
    assert pricing_audit_for_provider("lmstudio") == {}
    assert pricing_audit_for_provider("agent") == {}


@pytest.mark.parametrize(
    "model",
    ["claude-opus-4", "claude-opus-4-20250514", "claude-sonnet-4", "claude-sonnet-4-5"],
)
def test_retired_direct_claude_models_leave_catalog_but_keep_pricing(model: str) -> None:
    from distill.llm.router import ConfigurationError, RouterConfig

    assert model not in known_models_for_provider("anthropic")
    assert has_known_pricing(model)
    with pytest.raises(ValueError, match="retired on the Claude API"):
        validate_provider_route("anthropic", model)
    with pytest.raises(ConfigurationError, match="retired on the Claude API"):
        RouterConfig(provider="anthropic", model=model).resolve("analysis")
    assert RouterConfig(provider="ollama", model=model).resolve("analysis") == ("ollama", model)


def test_current_claude_models_have_exact_standard_prices() -> None:
    models = known_models_for_provider("anthropic")
    assert "claude-haiku-4" not in models
    assert "claude-haiku-5-5" in models
    assert "claude-fable-5-2" in models
    assert compute_cost("claude-fable-5-2", 1_000_000, 1_000_000) == 48.00
    assert compute_cost("claude-haiku-5-5", 100_000, 1_000) == pytest.approx(0.0105)
    assert compute_cost("claude-haiku-5-5", 100_001, 1_000) == pytest.approx(0.0525005)


def test_claude_opus_4_5_scheduled_retirement_preserves_historical_pricing() -> None:
    from datetime import date

    from distill.llm import model_policy

    assert not model_policy._anthropic_retirement_refusal(
        "claude-opus-4-5", today=date(2027, 1, 21)
    )
    refusal = model_policy._anthropic_retirement_refusal("claude-opus-4-5", today=date(2027, 1, 22))
    assert "claude-opus-5-5" in refusal
    assert "2027-01-22" in refusal
    assert has_known_pricing("claude-opus-4-5")
    assert compute_cost("claude-opus-4-5", 1_000_000, 1_000_000) == 30.00
