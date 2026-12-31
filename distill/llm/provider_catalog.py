# pyright: strict
"""Known analysis providers and selectable model catalog for CLI routing.

The pricing table remains the cost source of truth. This module projects a
human-facing catalog of routes Distill can configure for analysis work.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from distill.llm._gemini_pricing import (
    GEMINI_4_CACHE_WRITE_MODELS,
    GEMINI_4_CACHE_WRITE_START,
)
from distill.llm.cost import (
    GEMINI_FLASH_INTRO_PRICING_END,
    PRICING,
    PRICING_SOURCE_URLS,
    PRICING_VERIFIED_ON,
    PROVIDER_PRICING_VERIFIED_ON,
    get_pricing,
)
from distill.llm.model_policy import (
    ANTHROPIC_OPUS_45_RETIREMENT_DATE,
    ANTHROPIC_RETIRED_MODELS,
    RETIRED_MODELS,
    is_xai_media_generation_model,
    model_lifecycle_refusal,
)

_CLOUD_MODEL_PREFIXES: tuple[tuple[str, str], ...] = (
    ("grok-", "xai"),
    ("gemini-", "gemini"),
    ("deep-research", "gemini"),
    ("claude-", "anthropic"),
    ("gpt-", "openai"),
    ("deepseek/", "openrouter"),
    ("z-ai/", "openrouter"),
    ("qwen/", "openrouter"),
)

__all__ = [
    "CATALOG_STALE_AFTER_DAYS",
    "DEFAULT_MODEL_FOR_PROVIDER",
    "PROVIDER_HELP",
    "PROVIDER_KEY_REQUIREMENTS",
    "ROUTABLE_PROVIDERS",
    "UPCOMING_NOTICE_HORIZON_DAYS",
    "CatalogFreshness",
    "CatalogNotice",
    "catalog_freshness_status",
    "default_model_for_provider",
    "infer_cloud_provider_for_model",
    "known_models_for_provider",
    "normalize_provider_name",
    "price_summary",
    "pricing_audit_for_provider",
    "stale_provider_catalogs",
    "upcoming_catalog_notices",
    "validate_provider_route",
]

CATALOG_STALE_AFTER_DAYS: int = 30
UPCOMING_NOTICE_HORIZON_DAYS: int = 30
NoticeKind = Literal["pricing_change", "retirement"]


@dataclass(frozen=True, slots=True)
class CatalogFreshness:
    """Verification age and staleness status for one provider pricing catalog."""

    provider: str
    verified_on: str
    age_days: int
    stale: bool
    stale_after_days: int
    source: str

    def to_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "verified_on": self.verified_on,
            "age_days": self.age_days,
            "stale": self.stale,
            "stale_after_days": self.stale_after_days,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class CatalogNotice:
    """Scheduled pricing change or retirement notice within the warning horizon."""

    kind: NoticeKind
    provider: str
    model: str
    effective_date: str
    days_until: int
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "effective_date": self.effective_date,
            "days_until": self.days_until,
            "message": self.message,
        }


ROUTABLE_PROVIDERS: tuple[str, ...] = (
    "xai",
    "gemini",
    "anthropic",
    "openrouter",
    "ollama",
    "lmstudio",
    "llamacpp",
    "agent",
)

PROVIDER_HELP: dict[str, str] = {
    "xai": "xAI Grok cloud API (default)",
    "gemini": "Google Gemini cloud API",
    "anthropic": "Anthropic Claude API (metered opt-in)",
    "openrouter": "OpenRouter multi-model API (metered opt-in)",
    "ollama": "Local Ollama server (loopback)",
    "lmstudio": "Local LM Studio server (loopback)",
    "llamacpp": "Owned local llama.cpp server (loopback, admission receipt required)",
    "agent": "Deferred host-session worker (host-managed billing)",
}

PROVIDER_KEY_REQUIREMENTS: dict[str, tuple[str | None, str | None]] = {
    "xai": ("xai_api_key", "XAI_API_KEY"),
    "gemini": ("gemini_api_key", "GEMINI_API_KEY"),
    "anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    "openrouter": ("openrouter_api_key", "OPENROUTER_API_KEY"),
    "agent": (None, None),
    "ollama": (None, None),
    "lmstudio": (None, None),
    "llamacpp": (None, None),
}

DEFAULT_MODEL_FOR_PROVIDER: dict[str, str] = {
    "xai": "grok-4.6",
    "gemini": "gemini-3.8-flash",
    "anthropic": "claude-sonnet-5",
    "openrouter": "deepseek/deepseek-v4.1-flash",
}

_PROVIDER_MODEL_PREFIXES: dict[str, tuple[str, ...]] = {
    "xai": ("grok-",),
    "gemini": ("gemini-",),
    "anthropic": ("claude-",),
}

_CATALOG_EXCLUDED_PREFIXES: tuple[str, ...] = (
    "deep-research",
    "gemini-deep-research",
    "gpt-",
)

_CATALOG_EXCLUDED_IDS: frozenset[str] = frozenset(
    {
        # OpenRouter spelling and historical aliases are priced, but the native
        # Messages API uses hyphenated minor versions.
        "claude-haiku-4",
        "claude-opus-5.5",
        "claude-sonnet-5.5",
        "claude-fable-5.1",
        "claude-mythos-5.1",
        # Compatibility-only alias. Google's current public model id includes
        # the preview suffix, so do not offer the shorter historical spelling.
        "gemini-3.1-pro",
        # Compatibility-only spelling retained for older Distill configs. The
        # current xAI slug includes the dated 0309 segment.
        "grok-4.20-non-reasoning",
    }
)


def normalize_provider_name(provider: str) -> str:
    """Return a normalized routable provider id or raise ``ValueError``."""
    name = provider.strip().lower()
    aliases = {
        "google": "gemini",
        "grok": "xai",
        "claude": "anthropic",
    }
    name = aliases.get(name, name)
    if name == "openai":
        raise ValueError(
            "OpenAI is reserved as a direct analysis provider. "
            "For metered OpenAI analysis, choose openrouter with an openai/... model. "
            "OPENAI_API_KEY supports the separate transcription integration."
        )
    if name not in ROUTABLE_PROVIDERS:
        valid = ", ".join(ROUTABLE_PROVIDERS)
        raise ValueError(f"Unknown provider '{provider}'. Choose: {valid}.")
    return name


def default_model_for_provider(provider: str) -> str:
    """Default analysis model for a cloud provider, or empty for local/agent."""
    return DEFAULT_MODEL_FOR_PROVIDER.get(normalize_provider_name(provider), "")


def _cloud_provider_for_model(model: str) -> str:
    normalized = model.strip().casefold()
    for prefix, provider in _CLOUD_MODEL_PREFIXES:
        if normalized.startswith(prefix):
            return provider
    return ""


def infer_cloud_provider_for_model(model: str) -> str:
    """Infer xai/gemini/anthropic/openrouter from a known cloud model id; else empty."""
    expected = _cloud_provider_for_model(model)
    if expected in {"xai", "gemini", "anthropic", "openrouter"}:
        return expected
    return ""


def known_models_for_provider(provider: str) -> list[str]:
    """Return catalog model ids for *provider* (cloud registry only)."""
    name = normalize_provider_name(provider)
    if name == "openrouter":
        models = [
            "deepseek/deepseek-v4.1-flash",
            "deepseek/deepseek-v4-pro-0813",
            "deepseek/deepseek-v4-flash",
            "deepseek/deepseek-v4-pro",
            "deepseek/deepseek-v3.2",
            "deepseek/deepseek-chat",
            "deepseek/deepseek-r1",
            "z-ai/glm-5.3-flash",
            "z-ai/glm-5.3",
            "z-ai/glm-5.3-flashx",
            "z-ai/glm-5.3-prime",
            "qwen/qwen3.8-flash",
            "qwen/qwen3.8-max-0902",
            "qwen/qwen3.8-max-prime",
            "qwen/qwen3.8-omni-flash",
            "x-ai/grok-4.7",
            "google/gemini-3.8-flash",
            "anthropic/claude-opus-5.5",
            "anthropic/claude-sonnet-5.5",
        ]
        preferred = default_model_for_provider(name)
        models.sort(key=lambda item: (0 if item == preferred else 1, item))
        return models

    if name == "gemini":
        return [
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-4-carbon",
        ]

    prefixes = _PROVIDER_MODEL_PREFIXES.get(name)
    if not prefixes:
        return []

    models: list[str] = []
    for model_id in PRICING:
        if model_id in _CATALOG_EXCLUDED_IDS:
            continue
        if model_id in RETIRED_MODELS or model_id in ANTHROPIC_RETIRED_MODELS:
            continue
        if is_xai_media_generation_model(model_id):
            continue
        if any(model_id.startswith(prefix) for prefix in _CATALOG_EXCLUDED_PREFIXES):
            continue
        if not model_id.startswith(prefixes):
            continue
        models.append(model_id)

    preferred = default_model_for_provider(name)
    models.sort(key=lambda item: (0 if item == preferred else 1, item))
    return models


def price_summary(model: str) -> str:
    """Short human price string for a catalog model."""
    rates = get_pricing(model)
    if "per_query" in rates:
        return f"~${rates['per_query']:.2f}/query"
    input_rate = rates.get("input", 0.0)
    output_rate = rates.get("output", 0.0)
    summary = f"${input_rate:.2f}/${output_rate:.2f} per 1M"
    threshold = rates.get("long_context_min_input")
    if threshold is None:
        return summary
    long_input = rates.get("long_input", input_rate)
    long_output = rates.get("long_output", output_rate)
    return f"{summary}; ${long_input:.2f}/${long_output:.2f} at {int(threshold):,}+ prompt tokens"


def pricing_audit_for_provider(provider: str) -> dict[str, str]:
    """Return the registry review date and authoritative source for a provider."""

    name = normalize_provider_name(provider)
    source = PRICING_SOURCE_URLS.get(name, "")
    if not source:
        return {}
    return {
        "verified_on": PROVIDER_PRICING_VERIFIED_ON.get(name, PRICING_VERIFIED_ON),
        "source": source,
    }


def catalog_freshness_status(
    provider: str,
    *,
    as_of: date | None = None,
    stale_after_days: int = CATALOG_STALE_AFTER_DAYS,
) -> CatalogFreshness | None:
    """Return pricing verification age and staleness (> threshold days) for a provider."""
    audit = pricing_audit_for_provider(provider)
    if not audit:
        return None
    name = normalize_provider_name(provider)
    today = as_of or datetime.now(UTC).date()
    verified_date = date.fromisoformat(audit["verified_on"])
    age_days = max(0, (today - verified_date).days)
    return CatalogFreshness(
        provider=name,
        verified_on=audit["verified_on"],
        age_days=age_days,
        stale=age_days > stale_after_days,
        stale_after_days=stale_after_days,
        source=audit["source"],
    )


def stale_provider_catalogs(
    *,
    as_of: date | None = None,
    stale_after_days: int = CATALOG_STALE_AFTER_DAYS,
) -> list[CatalogFreshness]:
    """Return freshness rows for every routable cloud catalog older than threshold."""
    stale: list[CatalogFreshness] = []
    for name in ROUTABLE_PROVIDERS:
        status = catalog_freshness_status(name, as_of=as_of, stale_after_days=stale_after_days)
        if status is not None and status.stale:
            stale.append(status)
    return stale


def _model_matches_notice(query: str, pattern: str) -> bool:
    normalized = query.strip().lower()
    if pattern == "gemini-4-*":
        return normalized in GEMINI_4_CACHE_WRITE_MODELS or any(
            normalized.startswith(f"{name}-") for name in GEMINI_4_CACHE_WRITE_MODELS
        )
    return normalized == pattern.lower()


def upcoming_catalog_notices(
    *,
    provider: str | None = None,
    model: str | None = None,
    as_of: date | None = None,
    horizon_days: int = UPCOMING_NOTICE_HORIZON_DAYS,
) -> list[CatalogNotice]:
    """Return scheduled pricing transitions and retirements due within *horizon_days*."""
    today = as_of or datetime.now(UTC).date()
    provider_filter = normalize_provider_name(provider) if provider else None
    schedule: tuple[tuple[NoticeKind, str, str, date, str], ...] = (
        (
            "pricing_change",
            "gemini",
            "gemini-3.8-flash",
            GEMINI_FLASH_INTRO_PRICING_END,
            "Intro pricing ends; standard rates apply on the next day.",
        ),
        (
            "pricing_change",
            "gemini",
            "gemini-4-*",
            GEMINI_4_CACHE_WRITE_START,
            "Gemini 4 cache writes (>= 4,096 input tokens) carry a 1.25x input multiplier.",
        ),
        (
            "retirement",
            "anthropic",
            "claude-opus-4-5",
            ANTHROPIC_OPUS_45_RETIREMENT_DATE,
            "Published Claude API retirement date; select claude-opus-5-5 explicitly.",
        ),
    )
    notices: list[CatalogNotice] = []
    for kind, item_provider, item_model, effective_date, message in schedule:
        days_until = (effective_date - today).days
        if not (0 <= days_until <= horizon_days):
            continue
        if provider_filter is not None and item_provider != provider_filter:
            continue
        if model is not None and not _model_matches_notice(model, item_model):
            continue
        notices.append(
            CatalogNotice(
                kind=kind,
                provider=item_provider,
                model=item_model,
                effective_date=effective_date.isoformat(),
                days_until=days_until,
                message=message,
            )
        )
    notices.sort(key=lambda item: (item.days_until, item.provider, item.model))
    return notices


def validate_provider_route(provider: str, model: str) -> tuple[str, str]:
    """Normalize and validate a provider+model pair for configuration."""
    name = normalize_provider_name(provider)
    model_id = model.strip()
    if not model_id:
        raise ValueError("Model id is required.")
    if model_id != model_id.strip() or len(model_id) > 512:
        raise ValueError("The configured model identifier is invalid.")
    if any(ord(character) < 32 or ord(character) == 127 for character in model_id):
        raise ValueError("The configured model identifier is invalid.")

    if is_xai_media_generation_model(model_id):
        from distill.llm.model_policy import xai_media_generation_refusal

        raise ValueError(xai_media_generation_refusal(model_id))

    if name == "openrouter":
        from distill.llm.openrouter_policy import validate_openrouter_model_id

        return name, validate_openrouter_model_id(model_id)

    if refusal := model_lifecycle_refusal(name, model_id):
        raise ValueError(refusal)

    expected = _cloud_provider_for_model(model_id)
    if expected == "openai":
        raise ValueError(
            "Provider 'openai' is not implemented yet. "
            "Use xai, gemini, anthropic, openrouter, agent, ollama, or lmstudio."
        )
    if name in {"xai", "gemini", "anthropic"} and expected and expected != name:
        raise ValueError(f"Model '{model_id}' belongs to provider '{expected}', not '{name}'.")
    return name, model_id
