"""Offline fixture gate tests for the opt-in owned native llama.cpp backend (#187)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from distill.config import DistillConfig
from distill.doctor import checks as doctor_checks
from distill.llm import llamacpp_admission as admission_mod
from distill.llm.call_execution import CallOptions, execute_call
from distill.llm.cost_policy import CostPolicyError, classify_provider, require_route_allowed
from distill.llm.fallback import fallback_target
from distill.llm.images import LLMImage
from distill.llm.llamacpp_admission import (
    LLAMACPP_ADMISSION_SCHEMA,
    LLAMACPP_ENDPOINT_ENV,
    LLAMACPP_RECEIPT_ENV,
    LlamaCppAdmissionError,
    ProcessIdentity,
    default_process_inspector,
    has_valid_receipt_policy,
    is_strict_loopback_endpoint,
    load_admission_receipt,
    runtime_cache_binding,
    verify_llamacpp_admission,
)
from distill.llm.local_reasoning import LocalReasoningConfigError, local_think_override
from distill.llm.metadata import LOCAL_PROVIDERS, resolve_metadata_sync
from distill.llm.provider_cache import provider_cache_key
from distill.llm.provider_catalog import ROUTABLE_PROVIDERS, normalize_provider_name
from distill.llm.providers.llamacpp import (
    LlamaCppLimitError,
    LlamaCppProvider,
    LlamaCppSlotError,
    LlamaCppTransportError,
)
from distill.llm.router import ConfigurationError, RouterConfig, _get_provider, _provider_cache
from distill.llm.usage import LLMUsageAttempt, usage_attempts_from_exception
from distill.pipeline.costs import CostTracker

_NOW = datetime.now(UTC).replace(microsecond=0)
_ISSUED = (_NOW - timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
_EXPIRES = (_NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
_EXPIRED = (_NOW - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
_MODEL = "qwen3.6-27b-q4_k_m.gguf"


def _sha256_file(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _make_owned_fixture(
    tmp_path: Path,
    *,
    endpoint: str = "http://127.0.0.1:8080",
    model_id: str = _MODEL,
    expires_at: str = _EXPIRES,
    receipt_overrides: dict[str, object] | None = None,
) -> dict[str, Any]:
    exe = tmp_path / "llama-server"
    shard0 = tmp_path / "model-00001-of-00002.gguf"
    shard1 = tmp_path / "model-00002-of-00002.gguf"
    exe_sha = _sha256_file(exe, b"fake-llama-server-binary-v1")
    s0_sha = _sha256_file(shard0, b"GGUF-shard-zero-bytes")
    s1_sha = _sha256_file(shard1, b"GGUF-shard-one-bytes")

    payload: dict[str, object] = {
        "schema_version": LLAMACPP_ADMISSION_SCHEMA,
        "endpoint": endpoint,
        "model_id": model_id,
        "executable_path": str(exe.resolve()),
        "executable_sha256": exe_sha,
        "gguf_shards": [
            {"path": str(shard0.resolve()), "sha256": s0_sha},
            {"path": str(shard1.resolve()), "sha256": s1_sha},
        ],
        "pid": 4242,
        "process_epoch": "4242:1735640000.125000",
        "issued_at": _ISSUED,
        "expires_at": expires_at,
        "max_slots": 1,
        "context_window": 32768,
        "max_output_tokens": 4096,
        "router_mode": False,
        "remote_features": False,
        "tool_mode": False,
    }
    if receipt_overrides:
        payload.update(receipt_overrides)
    receipt_path = tmp_path / "llamacpp-admission.json"
    receipt_path.write_text(json.dumps(payload), encoding="utf-8")

    def inspector(pid: int) -> ProcessIdentity:
        return ProcessIdentity(
            pid=pid,
            executable_path=str(exe.resolve()),
            process_epoch="4242:1735640000.125000",
            running=True,
        )

    return {
        "exe": exe,
        "shard0": shard0,
        "shard1": shard1,
        "receipt_path": receipt_path,
        "payload": payload,
        "inspector": inspector,
    }


def _make_transport(
    *,
    shard_path: Path,
    model_id: str = _MODEL,
    props_overrides: dict[str, object] | None = None,
    models_data: list[dict[str, object]] | None = None,
    completion_handler: Any = None,
    slots_payload: object = None,
    seen_requests: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen_requests is not None:
            seen_requests.append(request)
        path = request.url.path
        if path == "/props":
            props: dict[str, object] = {
                "build_info": "b5120-native",
                "total_slots": 1,
                "model_path": str(shard_path.resolve()),
                "default_generation_settings": {"n_ctx": 32768},
                "is_router": False,
            }
            if props_overrides:
                props.update(props_overrides)
            return httpx.Response(200, json=props)
        if path == "/v1/models":
            data = models_data if models_data is not None else [{"id": model_id}]
            return httpx.Response(200, json={"object": "list", "data": data})
        if path == "/slots":
            payload = (
                slots_payload
                if slots_payload is not None
                else [{"id": 0, "state": 0, "is_processing": False}]
            )
            return httpx.Response(200, json=payload)
        if path == "/v1/chat/completions":
            if completion_handler is not None:
                return completion_handler(request)
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-local-1",
                    "model": model_id,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Grounded local answer."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 24, "completion_tokens": 8},
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


class TestOwnedDirectPositiveAndLifecycle:
    def test_positive_owned_direct_server_and_zero_dollar_ledger(self, tmp_path, monkeypatch):
        fx = _make_owned_fixture(tmp_path)
        seen: list[httpx.Request] = []
        transport = _make_transport(shard_path=fx["shard0"], seen_requests=seen)
        monkeypatch.setenv(LLAMACPP_RECEIPT_ENV, str(fx["receipt_path"]))
        monkeypatch.setenv(LLAMACPP_ENDPOINT_ENV, "http://127.0.0.1:8080")
        monkeypatch.setenv("HTTP_PROXY", "http://evil.proxy.invalid:9999")
        monkeypatch.setenv("HTTPS_PROXY", "http://evil.proxy.invalid:9999")
        monkeypatch.setenv("ALL_PROXY", "http://evil.proxy.invalid:9999")

        assert "llamacpp" in ROUTABLE_PROVIDERS
        assert "llamacpp" in LOCAL_PROVIDERS
        assert normalize_provider_name("llamacpp") == "llamacpp"
        assert classify_provider("llamacpp") == "local"
        decision = require_route_allowed(
            cost_mode="no-metered", provider="llamacpp", workload="analysis"
        )
        assert decision.allowed is True

        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=transport,
            now_fn=lambda: _NOW,
        )
        assert provider._trust_env is False
        assert provider._follow_redirects is False

        meta = resolve_metadata_sync("llamacpp", _MODEL, provider=provider)
        assert meta.provider_type == "local"
        assert meta.context_window == 32768

        tracker = CostTracker()
        attempts: list[LLMUsageAttempt] = []
        response = asyncio.run(
            provider.call(
                _MODEL,
                "Summarize the receipt.",
                max_tokens=256,
                temperature=0.0,
                usage_sink=attempts.append,
            )
        )
        assert response.text == "Grounded local answer."
        assert response.model == _MODEL
        assert response.provider_name == "llamacpp"
        assert response.provider_type == "local"
        assert response.input_tokens == 24
        assert response.output_tokens == 8
        assert response.usage_source == "reported"
        assert response.finish_reason == "stop"
        assert provider.dispatch_count == 1
        assert len(attempts) == 1
        tracker.record_attempt(attempts[0], call_type="ask")
        assert tracker.total_cost == 0.0

        # Zero paid credentials or proxy leakage on every HTTP request.
        for req in seen:
            assert "authorization" not in {k.lower() for k in req.headers}
            assert "x-api-key" not in {k.lower() for k in req.headers}
            assert req.url.host == "127.0.0.1"

    def test_unknown_server_usage_is_not_silently_zero(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)
        transport = _make_transport(
            shard_path=fx["shard0"],
            completion_handler=lambda _req: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "No usage block."},
                            "finish_reason": "stop",
                        }
                    ]
                },
            ),
        )
        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=transport,
            now_fn=lambda: _NOW,
        )
        response = asyncio.run(provider.call(_MODEL, "Prompt text here.", max_tokens=128))
        assert response.usage_source == "conservative"
        assert response.input_tokens > 0
        assert response.output_tokens > 0

    def test_cache_key_binds_to_epoch_model_and_expiry_not_endpoint_alone(self, tmp_path):
        fx1 = _make_owned_fixture(tmp_path / "r1")
        (tmp_path / "r2").mkdir()
        fx2 = _make_owned_fixture(
            tmp_path / "r2",
            receipt_overrides={"process_epoch": "4242:1735649999.000000"},
        )
        (tmp_path / "r3").mkdir()
        fx3 = _make_owned_fixture(
            tmp_path / "r3",
            expires_at=(_NOW + timedelta(hours=4)).isoformat().replace("+00:00", "Z"),
        )
        b1 = runtime_cache_binding(load_admission_receipt(fx1["receipt_path"]))
        b2 = runtime_cache_binding(load_admission_receipt(fx2["receipt_path"]))
        b3 = runtime_cache_binding(load_admission_receipt(fx3["receipt_path"]))
        assert len({b1, b2, b3}) == 3
        k1 = provider_cache_key(
            "llamacpp",
            ops_dir="",
            xai_api_key="",
            gemini_api_key="",
            anthropic_api_key="",
            local_endpoint="http://127.0.0.1:8080",
            runtime_binding=b1,
        )
        k2 = provider_cache_key(
            "llamacpp",
            ops_dir="",
            xai_api_key="",
            gemini_api_key="",
            anthropic_api_key="",
            local_endpoint="http://127.0.0.1:8080",
            runtime_binding=b2,
        )
        assert k1 != k2


class TestAdmissionAndPolicyNegativeControls:
    def test_missing_receipt_and_stale_expiry_fail_closed_before_prompt(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.delenv(LLAMACPP_RECEIPT_ENV, raising=False)
        monkeypatch.delenv(LLAMACPP_ENDPOINT_ENV, raising=False)
        assert classify_provider("llamacpp") == "unknown"
        with pytest.raises(CostPolicyError, match="LLAMACPP_ADMISSION_RECEIPT"):
            require_route_allowed(cost_mode="no-metered", provider="llamacpp", workload="ask")

        with pytest.raises(LlamaCppAdmissionError, match=r"Missing llama\.cpp admission receipt"):
            load_admission_receipt()

        # Stale expiry fails both cost policy and runtime verification with 0 dispatches.
        stale = _make_owned_fixture(tmp_path, expires_at=_EXPIRED)
        monkeypatch.setenv(LLAMACPP_RECEIPT_ENV, str(stale["receipt_path"]))
        assert has_valid_receipt_policy(now=_NOW) is False
        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=stale["receipt_path"],
            process_inspector=stale["inspector"],
            transport=_make_transport(shard_path=stale["shard0"]),
            now_fn=lambda: _NOW,
        )
        with pytest.raises(LlamaCppAdmissionError, match="expired"):
            asyncio.run(provider.call(_MODEL, "prompt", max_tokens=64))
        assert provider.dispatch_count == 0

    @pytest.mark.parametrize(
        "endpoint",
        [
            "http://10.0.0.5:8080",
            "https://api.example.com/v1",
            "http://user:pass@127.0.0.1:8080",
            "http://127.0.0.1:8080?x=1",
            "http://127.0.0.1:8080#frag",
            "http://127.0.0.1:0",
            "ftp://127.0.0.1:8080",
            "http://127.0.0.1:8080\n",
            " http://127.0.0.1:8080",
        ],
    )
    def test_malformed_and_non_loopback_endpoints_refused(self, endpoint):
        assert is_strict_loopback_endpoint("") is False
        assert is_strict_loopback_endpoint("http://not_an_ip_or_host:badport") is False
        assert is_strict_loopback_endpoint(endpoint) is False
        with pytest.raises(LlamaCppAdmissionError, match="strict loopback"):
            LlamaCppProvider(base_url=endpoint)

    @pytest.mark.parametrize(
        "endpoint",
        ["http://127.0.0.1:8080", "http://[::1]:8080", "http://localhost:8080"],
    )
    def test_strict_loopback_variants_accepted(self, endpoint):
        assert is_strict_loopback_endpoint(endpoint) is True

    @pytest.mark.parametrize(
        "override,match",
        [
            ({"schema_version": "wrong.v0"}, "Unsupported llama.cpp admission schema"),
            ({"endpoint": "http://192.168.1.5:8080"}, "strict loopback"),
            ({"executable_path": "relative/llama-server"}, "must be absolute"),
            ({"executable_sha256": "not-hex"}, "64-character"),
            ({"gguf_shards": []}, "at least one GGUF shard"),
            ({"gguf_shards": ["bad"]}, "JSON object"),
            ({"gguf_shards": [{"path": "rel.gguf", "sha256": "a" * 64}]}, "absolute"),
            ({"pid": 0}, "positive integer"),
            ({"pid": True}, "positive integer"),
            ({"issued_at": "not-a-date"}, "Invalid UTC timestamp"),
            ({"issued_at": "2026-12-31T12:00:00"}, "explicit timezone"),
            ({"expires_at": _ISSUED}, "after issued_at"),
            ({"max_slots": 2}, "max_slots=1"),
            ({"max_output_tokens": 999999}, "cannot exceed context_window"),
            ({"router_mode": True}, "router_mode=true"),
            ({"remote_features": True}, "remote_features=true"),
            ({"tool_mode": True}, "tool_mode=true"),
            ({"tool_mode": "yes"}, "boolean"),
        ],
    )
    def test_receipt_schema_and_policy_refusals(self, tmp_path, override, match):
        fx = _make_owned_fixture(tmp_path, receipt_overrides=override)
        with pytest.raises(LlamaCppAdmissionError, match=match):
            load_admission_receipt(fx["receipt_path"])

    def test_receipt_file_edge_errors(self, tmp_path):
        missing = tmp_path / "missing.json"
        with pytest.raises(LlamaCppAdmissionError, match="not found"):
            load_admission_receipt(missing)
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("{not-json", encoding="utf-8")
        with pytest.raises(LlamaCppAdmissionError, match="not valid JSON"):
            load_admission_receipt(bad_json)
        arr_json = tmp_path / "arr.json"
        arr_json.write_text("[]", encoding="utf-8")
        with pytest.raises(LlamaCppAdmissionError, match="JSON object"):
            load_admission_receipt(arr_json)
        huge = tmp_path / "huge.json"
        huge.write_bytes(b" " * (260 * 1024))
        with pytest.raises(LlamaCppAdmissionError, match="safety limit"):
            load_admission_receipt(huge)
        dup_path = str((tmp_path / "dup.gguf").resolve())
        fx = _make_owned_fixture(
            tmp_path,
            receipt_overrides={
                "gguf_shards": [
                    {"path": dup_path, "sha256": "a" * 64},
                    {"path": dup_path, "sha256": "a" * 64},
                ]
            },
        )
        with pytest.raises(LlamaCppAdmissionError, match="Duplicate GGUF shard"):
            load_admission_receipt(fx["receipt_path"])

    def test_changed_executable_shard_process_and_endpoint_mismatch_fail_closed(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)
        transport = _make_transport(shard_path=fx["shard0"])

        # Endpoint mismatch.
        with pytest.raises(LlamaCppAdmissionError, match="does not match"):
            verify_llamacpp_admission(
                expected_model=_MODEL,
                endpoint="http://127.0.0.1:9999",
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=transport,
            )

        # Model mismatch before network.
        with pytest.raises(LlamaCppAdmissionError, match="admitted resident model"):
            verify_llamacpp_admission(
                expected_model="other-model.gguf",
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=transport,
            )

        # Changed GGUF shard bytes -> digest mismatch.
        fx["shard1"].write_bytes(b"TAMPERED-SHARD-BYTES")
        with pytest.raises(LlamaCppAdmissionError, match="GGUF shard digest mismatch"):
            verify_llamacpp_admission(
                expected_model=_MODEL,
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=transport,
            )
        fx["shard1"].write_bytes(b"GGUF-shard-one-bytes")

        # Changed executable bytes -> digest mismatch.
        fx["exe"].write_bytes(b"TAMPERED-BINARY")
        with pytest.raises(LlamaCppAdmissionError, match="executable SHA-256"):
            verify_llamacpp_admission(
                expected_model=_MODEL,
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=transport,
            )
        fx["exe"].write_bytes(b"fake-llama-server-binary-v1")

        # Process not running, wrong executable path, and changed process epoch.
        for bad_proc, msg in (
            (
                ProcessIdentity(4242, str(fx["exe"].resolve()), "4242:1735640000.125000", False),
                "not running",
            ),
            (
                ProcessIdentity(
                    4242, str((tmp_path / "other").resolve()), "4242:1735640000.125000"
                ),
                "executable path does not match",
            ),
            (
                ProcessIdentity(4242, str(fx["exe"].resolve()), "4242:9999999999.000000"),
                "process epoch changed",
            ),
        ):
            with pytest.raises(LlamaCppAdmissionError, match=msg):
                verify_llamacpp_admission(
                    expected_model=_MODEL,
                    receipt_path=fx["receipt_path"],
                    now=_NOW,
                    process_inspector=lambda _pid, p=bad_proc: p,
                    transport=transport,
                )

    def test_fake_server_router_multimodel_remote_and_redirect_probes_refused(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)

        cases: list[tuple[httpx.MockTransport, str]] = [
            # Fake OpenAI-compatible server with no /props.
            (
                httpx.MockTransport(lambda req: httpx.Response(404)),
                "HTTP 404",
            ),
            # Redirect on /props.
            (
                httpx.MockTransport(
                    lambda req: httpx.Response(302, headers={"Location": "https://evil.example"})
                ),
                "Redirect",
            ),
            # Missing build_info.
            (
                _make_transport(shard_path=fx["shard0"], props_overrides={"build_info": ""}),
                "build_info",
            ),
            # Router / remote / tool flags.
            (
                _make_transport(shard_path=fx["shard0"], props_overrides={"is_router": True}),
                "forbidden feature is_router",
            ),
            (
                _make_transport(shard_path=fx["shard0"], props_overrides={"remote_features": True}),
                "forbidden feature remote_features",
            ),
            (
                _make_transport(shard_path=fx["shard0"], props_overrides={"tool_calling": True}),
                "forbidden feature tool_calling",
            ),
            # Multi-slot server.
            (
                _make_transport(shard_path=fx["shard0"], props_overrides={"total_slots": 4}),
                "total_slots",
            ),
            # Smaller n_ctx than receipt.
            (
                _make_transport(
                    shard_path=fx["shard0"],
                    props_overrides={"default_generation_settings": {"n_ctx": 4096}},
                ),
                "smaller than admitted context_window",
            ),
            # Unadmitted model_path.
            (
                _make_transport(
                    shard_path=fx["shard0"],
                    props_overrides={"model_path": str((tmp_path / "other.gguf").resolve())},
                ),
                "model_path does not match",
            ),
            # Multiple models exposed in /v1/models (router mode).
            (
                _make_transport(
                    shard_path=fx["shard0"],
                    models_data=[{"id": _MODEL}, {"id": "second-model.gguf"}],
                ),
                "exactly one resident model",
            ),
            # Mismatched resident model ID.
            (
                _make_transport(
                    shard_path=fx["shard0"],
                    models_data=[{"id": "different-model.gguf"}],
                ),
                "does not match expected",
            ),
        ]

        for transport, expected_msg in cases:
            provider = LlamaCppProvider(
                base_url="http://127.0.0.1:8080",
                receipt_path=fx["receipt_path"],
                process_inspector=fx["inspector"],
                transport=transport,
                now_fn=lambda: _NOW,
            )
            with pytest.raises(LlamaCppAdmissionError, match=expected_msg):
                asyncio.run(provider.call(_MODEL, "do not transmit", max_tokens=64))
            assert provider.dispatch_count == 0


class TestRuntimeBoundsCancellationAndFallbackControls:
    def test_oversized_context_output_and_response_rejected(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)
        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=_make_transport(shard_path=fx["shard0"]),
            max_response_bytes=512,
            now_fn=lambda: _NOW,
        )
        # max_tokens > admitted max_output_tokens -> refused before dispatch.
        with pytest.raises(LlamaCppLimitError, match="max_output_tokens"):
            asyncio.run(provider.call(_MODEL, "hello", max_tokens=8192))
        assert provider.dispatch_count == 0

        # Oversized prompt exceeding context_window -> refused before dispatch.
        with pytest.raises(LlamaCppLimitError, match="context_window"):
            asyncio.run(provider.call(_MODEL, "x" * (32768 * 3), max_tokens=100))
        assert provider.dispatch_count == 0

        # Oversized HTTP response body -> LlamaCppLimitError.
        big_provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=_make_transport(
                shard_path=fx["shard0"],
                completion_handler=lambda _req: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {"role": "assistant", "content": "A" * 1000},
                                "finish_reason": "stop",
                            }
                        ]
                    },
                ),
            ),
            max_response_bytes=200,
            now_fn=lambda: _NOW,
        )
        with pytest.raises(LlamaCppLimitError, match="exceeded 200-byte limit"):
            asyncio.run(big_provider.call(_MODEL, "hi", max_tokens=64))

        # Reported usage exceeding admitted limits -> LlamaCppLimitError.
        for bad_usage, match in (
            ({"prompt_tokens": 10, "completion_tokens": 5000}, "max_output_tokens"),
            ({"prompt_tokens": 32000, "completion_tokens": 1000}, "context_window"),
        ):
            over_provider = LlamaCppProvider(
                base_url="http://127.0.0.1:8080",
                receipt_path=fx["receipt_path"],
                process_inspector=fx["inspector"],
                transport=_make_transport(
                    shard_path=fx["shard0"],
                    completion_handler=lambda _req, u=bad_usage: httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "message": {"role": "assistant", "content": "ok"},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": u,
                        },
                    ),
                ),
                now_fn=lambda: _NOW,
            )
            with pytest.raises(LlamaCppLimitError, match=match):
                asyncio.run(over_provider.call(_MODEL, "hi", max_tokens=64))

    def test_timeout_partial_redirect_and_unsettled_slot_reconciliation(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)

        # 1. Timeout marks slot unsettled and records non-zero conservative usage.
        def raise_timeout(_req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow prefill")

        slots_state: list[dict[str, object]] = [{"id": 0, "state": 1, "is_processing": True}]
        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=_make_transport(
                shard_path=fx["shard0"],
                completion_handler=raise_timeout,
                slots_payload=slots_state,
            ),
            now_fn=lambda: _NOW,
        )
        with pytest.raises(LlamaCppTransportError, match="timed out") as exc_info:
            asyncio.run(provider.call(_MODEL, "prompt", max_tokens=64))
        assert provider.slot_unsettled is True
        recorded = usage_attempts_from_exception(exc_info.value)
        assert len(recorded) == 1
        assert recorded[0].outcome == "error"
        assert recorded[0].input_tokens > 0 and recorded[0].output_tokens > 0

        # Subsequent call blocked BEFORE dispatch while slot is unsettled!
        before = provider.dispatch_count
        with pytest.raises(LlamaCppSlotError, match="unsettled"):
            asyncio.run(provider.call(_MODEL, "next prompt", max_tokens=64))
        assert provider.dispatch_count == before

        # Reconcile fails while slot is still processing, then succeeds when idle.
        with pytest.raises(LlamaCppSlotError, match="still processing"):
            provider.reconcile_slot()
        slots_state[0]["is_processing"] = False
        slots_state[0]["state"] = 0
        assert provider.reconcile_slot() is True
        assert provider.slot_unsettled is False

        # 2. Partial JSON, missing finish_reason, redirect, HTTP 500, and busy slot.
        for resp_fn, err_match in (
            (lambda _r: httpx.Response(307, headers={"Location": "http://evil"}), "Redirect"),
            (lambda _r: httpx.Response(500, text="boom"), "HTTP 500"),
            (lambda _r: httpx.Response(200, content=b'{"choices": [{"message":'), "truncated"),
            (
                lambda _r: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "partial"}, "finish_reason": ""}]},
                ),
                "finish_reason",
            ),
            (
                lambda _r: httpx.Response(
                    200, json={"choices": [{"message": {}, "finish_reason": "stop"}]}
                ),
                "text content",
            ),
        ):
            p = LlamaCppProvider(
                base_url="http://127.0.0.1:8080",
                receipt_path=fx["receipt_path"],
                process_inspector=fx["inspector"],
                transport=_make_transport(shard_path=fx["shard0"], completion_handler=resp_fn),
                now_fn=lambda: _NOW,
            )
            with pytest.raises(LlamaCppTransportError, match=err_match):
                asyncio.run(p.call(_MODEL, "prompt", max_tokens=64))

        # Busy physical slot rejects concurrent dispatch immediately.
        busy_provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=_make_transport(shard_path=fx["shard0"]),
            now_fn=lambda: _NOW,
        )
        busy_provider._slot_lock.acquire()
        try:
            with pytest.raises(LlamaCppSlotError, match="already busy"):
                asyncio.run(busy_provider.call(_MODEL, "prompt", max_tokens=64))
            assert busy_provider.dispatch_count == 0
        finally:
            busy_provider._slot_lock.release()

    def test_cancellation_marks_slot_unsettled_and_preserves_usage(self, tmp_path, monkeypatch):
        fx = _make_owned_fixture(tmp_path)
        provider = LlamaCppProvider(
            base_url="http://127.0.0.1:8080",
            receipt_path=fx["receipt_path"],
            process_inspector=fx["inspector"],
            transport=_make_transport(shard_path=fx["shard0"]),
            now_fn=lambda: _NOW,
        )

        async def cancel_thread(*_args: object, **_kwargs: object) -> object:
            raise asyncio.CancelledError()

        monkeypatch.setattr("distill.llm.providers.llamacpp.asyncio.to_thread", cancel_thread)
        sink: list[LLMUsageAttempt] = []
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(provider.call(_MODEL, "prompt", max_tokens=64, usage_sink=sink.append))
        assert provider.slot_unsettled is True
        assert len(sink) == 1
        assert sink[0].error_type == "CancelledError"
        assert sink[0].input_tokens > 0 and sink[0].output_tokens > 0

    def test_fallback_blocked_and_images_refused_without_fallback(self, tmp_path, monkeypatch):
        fx = _make_owned_fixture(tmp_path)
        monkeypatch.setenv(LLAMACPP_RECEIPT_ENV, str(fx["receipt_path"]))
        monkeypatch.setenv(LLAMACPP_ENDPOINT_ENV, "http://127.0.0.1:8080")
        rc = RouterConfig(
            provider="llamacpp",
            model=_MODEL,
            cost_mode="paid-ok",
            fallback_provider="xai",
            fallback_model="grok-4.6",
            xai_api_key="test-key",
        )
        # Even if an error looks like an auth error, llamacpp never falls back.
        assert fallback_target(rc, "llamacpp", RuntimeError("401 unauthorized")) is None

        # Image-bearing request on llamacpp fails clearly before provider contact or fallback.
        fallback_called = False

        def getter(name: str) -> object:
            nonlocal fallback_called
            if name != "llamacpp":
                fallback_called = True
            raise AssertionError("provider_getter must not be called for image on llamacpp")

        import struct

        png_header = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 16, 16) + b"\x00" * 16
        )
        options = CallOptions(
            config=rc,
            workload_tag="analysis",
            prompt="Inspect frame",
            max_tokens=128,
            timeout=30,
            retries=0,
            temperature=0.0,
            call_type="video",
            ops_dir=str(tmp_path),
            run_id="run-1",
            usage_sink=None,
            usage_batch_sink=None,
            provider_getter=getter,
            images=(LLMImage(data=png_header, media_type="image/png"),),
        )
        with pytest.raises(ValueError, match="Ollama"):
            execute_call(options, "llamacpp", _MODEL)
        assert not fallback_called

        # Local think override refused cleanly on llamacpp.
        monkeypatch.setenv("DISTILL_LOCAL_THINK", "false")
        with pytest.raises(LocalReasoningConfigError, match=r"llama\.cpp"):
            local_think_override("llamacpp", "analysis")

    def test_probe_reconcile_and_transport_edge_branches(self, tmp_path):
        fx = _make_owned_fixture(tmp_path)

        # Probe transport error, oversized probe, non-JSON probe, non-dict probe, bad n_ctx.
        for bad_transport, msg in (
            (
                httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ConnectError("down"))),
                "Failed to probe",
            ),
            (
                httpx.MockTransport(
                    lambda _r: httpx.Response(200, content=b"{" + b" " * 1_100_000 + b"}")
                ),
                "exceeded",
            ),
            (httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{bad")), "invalid JSON"),
            (httpx.MockTransport(lambda _r: httpx.Response(200, json=[])), "JSON object"),
            (
                _make_transport(
                    shard_path=fx["shard0"],
                    props_overrides={"default_generation_settings": {"n_ctx": 0}},
                ),
                "n_ctx",
            ),
        ):
            with pytest.raises(LlamaCppAdmissionError, match=msg):
                verify_llamacpp_admission(
                    expected_model=_MODEL,
                    receipt_path=fx["receipt_path"],
                    now=_NOW,
                    process_inspector=fx["inspector"],
                    transport=bad_transport,
                )

        # Reconcile slot error branches: transport error, HTTP 500, invalid JSON, empty, malformed.
        for bad_slots_transport, msg in (
            (
                httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ConnectError("down"))),
                "Could not inspect",
            ),
            (httpx.MockTransport(lambda _r: httpx.Response(503)), "HTTP 503"),
            (httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{bad")), "invalid JSON"),
            (httpx.MockTransport(lambda _r: httpx.Response(200, json=[])), "no slot records"),
            (httpx.MockTransport(lambda _r: httpx.Response(200, json=["bad"])), "malformed slot"),
        ):
            p = LlamaCppProvider(
                base_url="http://127.0.0.1:8080",
                receipt_path=fx["receipt_path"],
                process_inspector=fx["inspector"],
                transport=bad_slots_transport,
                now_fn=lambda: _NOW,
            )
            with pytest.raises(LlamaCppSlotError, match=msg):
                p.reconcile_slot()

        # Completion ConnectError, non-dict JSON, empty choices.
        for comp_fn, msg in (
            (
                lambda _r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
                "transport error",
            ),
            (lambda _r: httpx.Response(200, json=[]), "JSON object"),
            (lambda _r: httpx.Response(200, json={"choices": []}), "no completion choices"),
        ):
            p = LlamaCppProvider(
                base_url="http://127.0.0.1:8080",
                receipt_path=fx["receipt_path"],
                process_inspector=fx["inspector"],
                transport=_make_transport(shard_path=fx["shard0"], completion_handler=comp_fn),
                now_fn=lambda: _NOW,
            )
            with pytest.raises(LlamaCppTransportError, match=msg):
                asyncio.run(p.call(_MODEL, "hi", max_tokens=64))

        # Missing local file digest check and endpoint mismatch in has_valid_receipt_policy.
        assert (
            has_valid_receipt_policy(
                endpoint="http://127.0.0.1:9999", receipt_path=fx["receipt_path"], now=_NOW
            )
            is False
        )
        fx["exe"].unlink()
        with pytest.raises(LlamaCppAdmissionError, match="Missing verified local file"):
            verify_llamacpp_admission(
                expected_model=_MODEL,
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=_make_transport(shard_path=fx["shard0"]),
            )


class TestRouterDoctorAndInspectorWiring:
    def test_router_validation_construction_and_doctor_checks(self, tmp_path, monkeypatch):
        from distill.commands import doctor as doctor_cmd

        fx = _make_owned_fixture(tmp_path)
        monkeypatch.delenv(LLAMACPP_RECEIPT_ENV, raising=False)
        monkeypatch.delenv(LLAMACPP_ENDPOINT_ENV, raising=False)

        # Unconfigured doctor check stays quiet.
        assert doctor_checks.check_llamacpp_readiness() == ("not_configured", [], "")

        # Router refuses missing explicit model or missing receipt.
        with pytest.raises(ConfigurationError, match="explicit local model"):
            RouterConfig(provider="llamacpp", cost_mode="paid-ok").validate_config("analysis")
        with pytest.raises(ConfigurationError, match="admission receipt"):
            RouterConfig(provider="llamacpp", model=_MODEL, cost_mode="paid-ok").validate_config(
                "analysis"
            )

        # With valid receipt, router validates and constructs cached LlamaCppProvider.
        monkeypatch.setenv(LLAMACPP_RECEIPT_ENV, str(fx["receipt_path"]))
        monkeypatch.setenv(LLAMACPP_ENDPOINT_ENV, "http://127.0.0.1:8080")
        rc = RouterConfig(provider="llamacpp", model=_MODEL, cost_mode="no-metered")
        rc.validate_config("analysis")

        with pytest.raises(ConfigurationError, match="admitted resident model"):
            RouterConfig(
                provider="llamacpp", model="wrong.gguf", cost_mode="no-metered"
            ).validate_config("analysis")

        _provider_cache.clear()
        p1 = _get_provider("llamacpp", rc)
        p2 = _get_provider("llamacpp", rc)
        assert isinstance(p1, LlamaCppProvider)
        assert p1 is p2

        # Doctor readiness reports running when verified and unverified when admission fails.
        monkeypatch.setattr(
            admission_mod,
            "verify_llamacpp_admission",
            lambda **kwargs: verify_llamacpp_admission(
                expected_model=str(kwargs.get("expected_model", "")),
                receipt_path=fx["receipt_path"],
                now=_NOW,
                process_inspector=fx["inspector"],
                transport=_make_transport(shard_path=fx["shard0"]),
            ),
        )
        status, models, detail = doctor_checks.check_llamacpp_readiness(expected_model=_MODEL)
        assert status == "running" and models == [_MODEL] and "ctx=32768" in detail

        cfg = DistillConfig(distill_output_dir=tmp_path / "library")
        monkeypatch.setattr(doctor_cmd, "_router_config", lambda _c: rc)
        prov, mod, ready = doctor_cmd._configured_analysis_readiness(
            cfg,
            key_statuses={},
            key_details={},
            ollama_status="unavailable",
            ollama_models=(),
            lmstudio_status="unavailable",
            lmstudio_models=(),
            readiness_warnings=[],
        )
        assert (prov, mod, ready) == ("llamacpp", _MODEL, True)
        assert doctor_cmd._local_model_inventory(cfg, "llamacpp") == ("running", [_MODEL])

        # Unverified receipt surfaces warning in doctor readiness.
        monkeypatch.setattr(
            admission_mod,
            "verify_llamacpp_admission",
            lambda **kwargs: (_ for _ in ()).throw(LlamaCppAdmissionError("receipt expired")),
        )
        warnings_list: list[str] = []
        _, _, ready_bad = doctor_cmd._configured_analysis_readiness(
            cfg,
            key_statuses={},
            key_details={},
            ollama_status="unavailable",
            ollama_models=(),
            lmstudio_status="unavailable",
            lmstudio_models=(),
            readiness_warnings=warnings_list,
        )
        assert ready_bad is False
        assert any("receipt expired" in w for w in warnings_list)

    def test_default_process_inspector_with_mocked_psutil(self, tmp_path, monkeypatch):
        import psutil

        exe = tmp_path / "llama-server"
        exe.write_bytes(b"bin")

        class _FakeProc:
            def __init__(self, pid: int) -> None:
                self._pid = pid

            def is_running(self) -> bool:
                return True

            def status(self) -> str:
                return psutil.STATUS_RUNNING

            def exe(self) -> str:
                return str(exe)

            def create_time(self) -> float:
                return 1735640000.125

        monkeypatch.setattr(psutil, "Process", _FakeProc)
        ident = default_process_inspector(4242)
        assert ident.pid == 4242
        assert ident.running is True
        assert ident.process_epoch == "4242:1735640000.125000"

        def raise_missing(pid: int) -> object:
            raise psutil.NoSuchProcess(pid)

        monkeypatch.setattr(psutil, "Process", raise_missing)
        with pytest.raises(LlamaCppAdmissionError, match="Unable to verify local llama-server PID"):
            default_process_inspector(999999)
