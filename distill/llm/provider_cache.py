# pyright: strict
"""Provider cache-key and construction helpers that avoid storing raw credentials."""

from __future__ import annotations

import hashlib
from typing import Any


def build_openrouter(api_key: str, *, zdr: bool) -> Any:
    """Construct the optional provider without extending the router factory."""

    from distill.llm.providers.openrouter import OpenRouterProvider

    return OpenRouterProvider(api_key, zdr=zdr)


def validate_llamacpp_route(model_id: str, configured_endpoint: str) -> None:
    """Validate an opt-in llamacpp route against its local admission receipt."""
    from distill.llm.llamacpp_admission import (
        LlamaCppAdmissionError,
        load_admission_receipt,
        normalize_loopback_endpoint,
    )

    receipt = load_admission_receipt()
    if configured_endpoint and normalize_loopback_endpoint(configured_endpoint) != receipt.endpoint:
        raise LlamaCppAdmissionError(
            "Configured LLAMACPP_BASE_URL does not match admission receipt endpoint."
        )
    if model_id != receipt.model_id:
        raise LlamaCppAdmissionError(
            f"Configured model '{model_id}' does not match admitted resident model "
            f"'{receipt.model_id}'."
        )


def llamacpp_runtime_binding() -> str:
    """Return the runtime cache binding digest for the current llamacpp receipt."""
    from distill.llm.llamacpp_admission import load_admission_receipt, runtime_cache_binding

    return runtime_cache_binding(load_admission_receipt())


def build_provider_instance(
    provider_name: str,
    *,
    ops_dir: str,
    xai_api_key: str,
    gemini_api_key: str,
    anthropic_api_key: str,
    openrouter_api_key: str,
    openrouter_zdr: bool,
    local_endpoint: str,
    config_error_cls: type[Exception],
) -> Any:
    """Construct one provider instance for ``distill.llm.router._get_provider``."""
    if provider_name == "xai":
        from distill.llm.providers.grok import GrokProvider

        return GrokProvider(xai_api_key)
    if provider_name == "gemini":
        from distill.llm.providers.gemini import GeminiProvider

        return GeminiProvider(gemini_api_key)
    if provider_name == "anthropic":
        from distill.llm.providers.anthropic import AnthropicProvider

        return AnthropicProvider(anthropic_api_key)
    if provider_name == "openrouter":
        return build_openrouter(openrouter_api_key, zdr=openrouter_zdr)
    if provider_name == "agent":
        from distill.llm.providers.agent import AgentProvider

        return AgentProvider(ops_dir)
    if provider_name == "openai":
        raise config_error_cls(
            f"Provider '{provider_name}' is not implemented yet. "
            "Use xai, gemini, anthropic, openrouter, agent, ollama, lmstudio, or llamacpp."
        )
    if provider_name == "ollama":
        from distill.llm.providers.ollama import OllamaProvider

        return OllamaProvider(base_url=local_endpoint)
    if provider_name == "lmstudio":
        from distill.llm.providers.lmstudio import LMStudioProvider

        return LMStudioProvider(base_url=local_endpoint)
    if provider_name == "llamacpp":
        from distill.llm.providers.llamacpp import LlamaCppProvider

        return LlamaCppProvider(base_url=local_endpoint)
    valid = "xai, gemini, anthropic, openrouter, agent, ollama, lmstudio, llamacpp"
    raise config_error_cls(f"Unknown provider '{provider_name}'. Valid providers: {valid}")


def provider_cache_key(
    provider_name: str,
    *,
    ops_dir: str,
    xai_api_key: str,
    gemini_api_key: str,
    anthropic_api_key: str,
    openrouter_api_key: str = "",
    openrouter_zdr: bool = True,
    local_endpoint: str = "",
    runtime_binding: str = "",
) -> str:
    """Return a provider cache key without embedding raw credentials."""
    if provider_name == "agent":
        return f"{provider_name}:{ops_dir}"
    if provider_name == "llamacpp":
        # Never cache llamacpp by endpoint string alone; bind to verified runtime identity.
        material = f"{local_endpoint}|{runtime_binding}"
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
        return f"{provider_name}:{digest}"
    if provider_name in {"ollama", "lmstudio"}:
        digest = hashlib.sha256(local_endpoint.encode("utf-8")).hexdigest()[:16]
        return f"{provider_name}:{digest}"
    secrets = {
        "xai": xai_api_key,
        "gemini": gemini_api_key,
        "anthropic": anthropic_api_key,
        "openrouter": openrouter_api_key,
    }
    secret = secrets.get(provider_name)
    if secret is None:
        return provider_name
    digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16] if secret else "none"
    suffix = f":zdr={str(openrouter_zdr).lower()}" if provider_name == "openrouter" else ""
    return f"{provider_name}:{digest}{suffix}"
