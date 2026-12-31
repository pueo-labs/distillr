# pyright: strict
"""Native owned local llama.cpp provider (opt-in, text-only, fail-closed).

Communicates strictly with an explicitly admitted physically local
``llama-server`` over loopback with ``trust_env=False`` (ambient proxy blocked),
``follow_redirects=False`` (redirects blocked), zero cloud credentials, single
physical slot enforcement, and full admission revalidation before every prompt.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol, TypeGuard

import httpx

from distill.llm.llamacpp_admission import (
    LLAMACPP_DEFAULT_URL,
    LLAMACPP_ENDPOINT_ENV,
    LlamaCppAdmissionError,
    ProcessIdentity,
    VerifiedLlamaCppRuntime,
    normalize_loopback_endpoint,
    verify_llamacpp_admission,
)
from distill.llm.providers._usage import conservative_usage
from distill.llm.types import LLM_Response
from distill.llm.usage import (
    LLMUsageAttempt,
    UsageAttemptSink,
    attach_usage_attempts,
    emit_usage_attempt,
)
from distill.parsing import strict_json_loads

__all__ = [
    "LLAMACPP_DEFAULT_URL",
    "LlamaCppLimitError",
    "LlamaCppProvider",
    "LlamaCppSlotError",
    "LlamaCppTransportError",
]

_DEFAULT_MAX_RESPONSE_BYTES = 2_000_000
_MIN_CHARS_PER_TOKEN = 3


class LlamaCppLimitError(RuntimeError):
    """Raised when a prompt, max_tokens, or response exceeds admitted llama.cpp bounds."""


class LlamaCppSlotError(RuntimeError):
    """Raised when the single physical slot is busy or unsettled after cancellation/timeout."""


class LlamaCppTransportError(RuntimeError):
    """Raised on HTTP redirect, malformed/partial JSON, or transport failure."""


class _JsonDict(Protocol):
    def get(self, key: str, default: object = None, /) -> object: ...


def _is_dict(value: object) -> TypeGuard[_JsonDict]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _estimate_prompt_tokens(prompt: str) -> int:
    raw_len = len(prompt.encode("utf-8"))
    return max(1, (raw_len + _MIN_CHARS_PER_TOKEN - 1) // _MIN_CHARS_PER_TOKEN)


def _extract_usage_tokens(
    loaded: _JsonDict,
    *,
    verified: VerifiedLlamaCppRuntime,
    prompt: str,
    max_tokens: int,
) -> tuple[int, int, str]:
    usage = loaded.get("usage")
    if _is_dict(usage):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        valid_counts = (
            not isinstance(prompt_tokens, bool)
            and isinstance(prompt_tokens, int)
            and prompt_tokens >= 0
            and not isinstance(completion_tokens, bool)
            and isinstance(completion_tokens, int)
            and completion_tokens >= 0
        )
        if valid_counts:
            assert isinstance(prompt_tokens, int) and isinstance(completion_tokens, int)  # nosec B101
            if completion_tokens > verified.max_output_tokens:
                raise LlamaCppLimitError(
                    f"llama.cpp reported completion_tokens ({completion_tokens}) exceeding "
                    f"admitted max_output_tokens ({verified.max_output_tokens})."
                )
            if prompt_tokens + completion_tokens > verified.context_window:
                raise LlamaCppLimitError(
                    f"llama.cpp reported total tokens ({prompt_tokens + completion_tokens}) "
                    f"exceeding admitted context_window ({verified.context_window})."
                )
            return prompt_tokens, completion_tokens, "reported"
    # Unknown server usage must never be silently recorded as zero.
    est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
    return est_in, est_out, "conservative"


def _parse_chat_completion(
    raw: bytes,
    *,
    max_response_bytes: int,
    verified: VerifiedLlamaCppRuntime,
    prompt: str,
    max_tokens: int,
) -> tuple[str, int, int, str, str]:
    if len(raw) > max_response_bytes:
        raise LlamaCppLimitError(
            f"llama.cpp response ({len(raw):,} bytes) exceeded {max_response_bytes:,}-byte limit."
        )
    try:
        loaded = strict_json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise LlamaCppTransportError(
            f"llama.cpp returned truncated or invalid JSON response: {exc}"
        ) from exc
    if not _is_dict(loaded):
        raise LlamaCppTransportError("llama.cpp response must be a JSON object.")
    choices = loaded.get("choices")
    if not _is_list(choices) or not choices or not _is_dict(choices[0]):
        raise LlamaCppTransportError("llama.cpp response contained no completion choices.")
    first = choices[0]
    finish_reason = first.get("finish_reason")
    if not isinstance(finish_reason, str) or not finish_reason.strip():
        raise LlamaCppTransportError(
            "llama.cpp response lacked a finish_reason (incomplete or partial response)."
        )
    message = first.get("message")
    if not _is_dict(message) or not isinstance(message.get("content"), str):
        raise LlamaCppTransportError("llama.cpp response message lacked text content.")
    text = str(message.get("content"))
    in_tok, out_tok, usage_source = _extract_usage_tokens(
        loaded, verified=verified, prompt=prompt, max_tokens=max_tokens
    )
    return text, in_tok, out_tok, usage_source, finish_reason.strip()


class LlamaCppProvider:
    """Opt-in owned native llama.cpp provider over strict loopback."""

    def __init__(
        self,
        base_url: str = "",
        *,
        receipt_path: Path | str | None = None,
        process_inspector: Callable[[int], ProcessIdentity] | None = None,
        transport: httpx.BaseTransport | None = None,
        max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        raw_url = base_url or os.environ.get(LLAMACPP_ENDPOINT_ENV, LLAMACPP_DEFAULT_URL)
        self._base_url = normalize_loopback_endpoint(raw_url)
        self._receipt_path = receipt_path
        self._process_inspector = process_inspector
        self._transport = transport
        self._max_response_bytes = max_response_bytes
        self._now_fn = now_fn
        self._provider_type = "local"
        self._trust_env = False
        self._follow_redirects = False
        self._slot_lock = threading.Lock()
        self._slot_unsettled = False
        self._dispatch_count = 0

    @property
    def dispatch_count(self) -> int:
        """Number of inference requests actually transmitted to llama-server."""
        return self._dispatch_count

    @property
    def slot_unsettled(self) -> bool:
        """Whether the physical slot requires idle confirmation after timeout/cancellation."""
        return self._slot_unsettled

    def verify_runtime(self, model: str = "") -> VerifiedLlamaCppRuntime:
        """Revalidate the full admission receipt, digests, process, and server probes."""
        now = self._now_fn() if self._now_fn is not None else None
        return verify_llamacpp_admission(
            expected_model=model,
            endpoint=self._base_url,
            receipt_path=self._receipt_path,
            now=now,
            process_inspector=self._process_inspector,
            transport=self._transport,
        )

    def reconcile_slot(self, *, timeout: float = 5.0) -> bool:
        """Confirm all llama-server slots are idle before resuming after cancellation."""
        client_kwargs: dict[str, object] = {
            "trust_env": False,
            "follow_redirects": False,
            "timeout": timeout,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
            try:
                response = client.get(f"{self._base_url}/slots")
            except httpx.HTTPError as exc:
                raise LlamaCppSlotError(f"Could not inspect llama.cpp slot state: {exc}") from exc
            if response.status_code != 200:
                raise LlamaCppSlotError(
                    f"llama.cpp /slots returned HTTP {response.status_code}; slot remains unsettled."
                )
            try:
                loaded = strict_json_loads(response.content.decode("utf-8"))
            except (UnicodeDecodeError, RecursionError, ValueError) as exc:
                raise LlamaCppSlotError("llama.cpp /slots returned invalid JSON.") from exc
        if not _is_list(loaded) or not loaded:
            raise LlamaCppSlotError("llama.cpp /slots returned no slot records.")
        for slot in loaded:
            if not _is_dict(slot):
                raise LlamaCppSlotError("llama.cpp /slots contained a malformed slot entry.")
            if bool(slot.get("is_processing", False)) or slot.get("state") not in (None, 0):
                raise LlamaCppSlotError(
                    "llama.cpp slot is still processing; wait before dispatching another prompt."
                )
        self._slot_unsettled = False
        return True

    async def get_context_window(self, model: str) -> int:
        """Return the admitted context window for the verified resident model."""
        return self.verify_runtime(model).context_window

    def _check_limits(
        self, verified: VerifiedLlamaCppRuntime, *, prompt: str, max_tokens: int
    ) -> None:
        if max_tokens <= 0 or max_tokens > verified.max_output_tokens:
            raise LlamaCppLimitError(
                f"Requested max_tokens ({max_tokens}) exceeds admitted llama.cpp "
                f"max_output_tokens ({verified.max_output_tokens})."
            )
        prompt_tokens = _estimate_prompt_tokens(prompt)
        if prompt_tokens + max_tokens > verified.context_window:
            raise LlamaCppLimitError(
                f"Estimated prompt ({prompt_tokens} tokens) + max_tokens ({max_tokens}) "
                f"exceeds admitted llama.cpp context_window ({verified.context_window})."
            )

    def _send_completion(
        self,
        *,
        model: str,
        prompt: str,
        max_tokens: int,
        timeout: int,
        temperature: float | None,
    ) -> httpx.Response:
        body: dict[str, object] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": False,
        }
        if temperature is not None:
            body["temperature"] = temperature
        client_kwargs: dict[str, object] = {
            "trust_env": False,
            "follow_redirects": False,
            "timeout": timeout,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
            self._dispatch_count += 1
            return client.post(
                f"{self._base_url}/v1/chat/completions",
                json=body,
                headers={"Accept": "application/json"},
            )

    async def call(
        self,
        model: str,
        prompt: str,
        *,
        max_tokens: int = 8192,
        timeout: int = 300,
        retries: int = 0,
        temperature: float | None = None,
        call_type: str = "",
        reasoning_effort: str | None = None,
        usage_sink: UsageAttemptSink | None = None,
    ) -> LLM_Response:
        """Revalidate ownership, enforce single-slot and bounds, and execute one local call."""
        del retries, call_type, reasoning_effort
        if self._slot_unsettled:
            raise LlamaCppSlotError(
                "Previous llama.cpp call ended in an unsettled slot state. "
                "Confirm idle slots via reconcile_slot() before dispatching again."
            )
        if not self._slot_lock.acquire(blocking=False):
            raise LlamaCppSlotError(
                "llama.cpp single physical slot is already busy; concurrent dispatch refused."
            )

        usage_attempts: list[LLMUsageAttempt] = []
        try:
            verified = self.verify_runtime(model)
            self._check_limits(verified, prompt=prompt, max_tokens=max_tokens)
            try:
                response = await asyncio.to_thread(
                    self._send_completion,
                    model=verified.model_id,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    timeout=timeout,
                    temperature=temperature,
                )
            except asyncio.CancelledError as exc:
                self._slot_unsettled = True
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type="CancelledError",
                    ),
                    usage_sink,
                )
                attach_usage_attempts(exc, usage_attempts)  # type: ignore[arg-type]
                raise
            except (httpx.TimeoutException, TimeoutError) as exc:
                self._slot_unsettled = True
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type=type(exc).__name__,
                    ),
                    usage_sink,
                )
                surfaced = LlamaCppTransportError(
                    f"llama.cpp request timed out; physical slot marked unsettled: {exc}"
                )
                attach_usage_attempts(surfaced, usage_attempts)
                raise surfaced from exc
            except httpx.HTTPError as exc:
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type=type(exc).__name__,
                    ),
                    usage_sink,
                )
                surfaced = LlamaCppTransportError(f"llama.cpp transport error: {exc}")
                attach_usage_attempts(surfaced, usage_attempts)
                raise surfaced from exc

            if 300 <= response.status_code < 400:
                exc_redirect = LlamaCppTransportError(
                    f"Redirect ({response.status_code}) refused on local llama.cpp endpoint."
                )
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type="RedirectRefused",
                    ),
                    usage_sink,
                )
                attach_usage_attempts(exc_redirect, usage_attempts)
                raise exc_redirect
            if response.status_code != 200:
                exc_status = LlamaCppTransportError(
                    f"llama.cpp returned HTTP {response.status_code}."
                )
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type=f"HTTP{response.status_code}",
                    ),
                    usage_sink,
                )
                attach_usage_attempts(exc_status, usage_attempts)
                raise exc_status

            try:
                text, in_tok, out_tok, usage_source, finish_reason = _parse_chat_completion(
                    response.content,
                    max_response_bytes=self._max_response_bytes,
                    verified=verified,
                    prompt=prompt,
                    max_tokens=max_tokens,
                )
            except (LlamaCppLimitError, LlamaCppTransportError) as exc:
                est_in, est_out = conservative_usage(prompt=prompt, max_tokens=max_tokens)
                emit_usage_attempt(
                    usage_attempts,
                    LLMUsageAttempt(
                        input_tokens=est_in,
                        output_tokens=est_out,
                        model=verified.model_id,
                        provider_name="llamacpp",
                        provider_type="local",
                        usage_source="conservative",
                        outcome="error",
                        error_type=type(exc).__name__,
                    ),
                    usage_sink,
                )
                attach_usage_attempts(exc, usage_attempts)
                raise

            emit_usage_attempt(
                usage_attempts,
                LLMUsageAttempt(
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    model=verified.model_id,
                    provider_name="llamacpp",
                    provider_type="local",
                    usage_source=usage_source,
                    outcome="success",
                ),
                usage_sink,
            )
            return LLM_Response(
                text=text,
                input_tokens=in_tok,
                output_tokens=out_tok,
                model=verified.model_id,
                provider_name="llamacpp",
                provider_type="local",
                usage_source=usage_source,
                usage_attempts=tuple(usage_attempts),
                finish_reason=finish_reason,
            )
        except LlamaCppAdmissionError:
            raise
        finally:
            self._slot_lock.release()
