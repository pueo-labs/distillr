# pyright: strict
"""Owned local llama.cpp admission receipt, host verification, and server probe.

A bare loopback URL is never proof of process ownership, resident model
identity, or absence of forwarding. Every llama.cpp route requires an explicit,
non-expired admission receipt backed by local executable and GGUF shard SHA-256
digests, running process PID/epoch verification, strict loopback transport with
ambient proxy and redirects disabled, and native llama-server single-model
probes (``/props`` and ``/v1/models``).
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, TypeGuard
from urllib.parse import urlsplit

import httpx

from distill.llm._llamacpp_probe import (
    compute_file_sha256,
    inspect_local_process,
    run_server_probe,
)
from distill.parsing import strict_json_loads

__all__ = [
    "LLAMACPP_ADMISSION_SCHEMA",
    "LLAMACPP_DEFAULT_URL",
    "LLAMACPP_ENDPOINT_ENV",
    "LLAMACPP_RECEIPT_ENV",
    "GgufShardDigest",
    "LlamaCppAdmissionError",
    "LlamaCppAdmissionReceipt",
    "ProcessIdentity",
    "VerifiedLlamaCppRuntime",
    "default_process_inspector",
    "has_valid_receipt_policy",
    "is_strict_loopback_endpoint",
    "load_admission_receipt",
    "normalize_loopback_endpoint",
    "probe_llamacpp_server",
    "runtime_cache_binding",
    "verify_llamacpp_admission",
]

LLAMACPP_ADMISSION_SCHEMA = "llamacpp-admission.v1"
LLAMACPP_DEFAULT_URL = "http://127.0.0.1:8080"
LLAMACPP_ENDPOINT_ENV = "LLAMACPP_BASE_URL"
LLAMACPP_RECEIPT_ENV = "LLAMACPP_ADMISSION_RECEIPT"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_RECEIPT_BYTES = 256 * 1024
_MAX_MODEL_ID_CHARS = 512


class LlamaCppAdmissionError(RuntimeError):
    """Raised when owned local llama.cpp admission or revalidation fails closed."""


@dataclass(frozen=True, slots=True)
class GgufShardDigest:
    """Absolute path and expected SHA-256 digest of one GGUF weight shard."""

    path: str
    sha256: str


@dataclass(frozen=True, slots=True)
class LlamaCppAdmissionReceipt:
    """Parsed, structurally valid owned-server admission receipt."""

    schema_version: str
    endpoint: str
    model_id: str
    executable_path: str
    executable_sha256: str
    gguf_shards: tuple[GgufShardDigest, ...]
    pid: int
    process_epoch: str
    issued_at: str
    expires_at: str
    max_slots: int
    context_window: int
    max_output_tokens: int
    router_mode: bool
    remote_features: bool
    tool_mode: bool
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    """Observed OS process identity for the local llama-server PID."""

    pid: int
    executable_path: str
    process_epoch: str
    running: bool = True


@dataclass(frozen=True, slots=True)
class VerifiedLlamaCppRuntime:
    """Live-verified owned llama.cpp runtime snapshot for one dispatch or check."""

    receipt: LlamaCppAdmissionReceipt
    endpoint: str
    model_id: str
    context_window: int
    max_output_tokens: int
    total_slots: int
    build_info: str
    runtime_binding: str


class _JsonDict(Protocol):
    def get(self, key: str, default: object = None, /) -> object: ...


def _is_dict(value: object) -> TypeGuard[_JsonDict]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def is_strict_loopback_endpoint(endpoint: str) -> bool:
    """Return True only for a clean HTTP(S) loopback endpoint without creds/query/fragment."""
    if (
        not endpoint
        or endpoint != endpoint.strip()
        or "?" in endpoint
        or "#" in endpoint
        or _has_control_chars(endpoint)
    ):
        return False
    try:
        parsed = urlsplit(endpoint)
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or (port is not None and port <= 0)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_loopback_endpoint(endpoint: str) -> str:
    """Validate and normalize a strict loopback endpoint without trailing slash."""
    if not is_strict_loopback_endpoint(endpoint):
        raise LlamaCppAdmissionError(
            "llama.cpp requires a strict loopback HTTP(S) endpoint "
            "(127.0.0.1, ::1, or localhost) without credentials, query, or fragment."
        )
    return endpoint.rstrip("/")


def _require_str(payload: _JsonDict, key: str, *, max_len: int = 1024) -> str:
    value = payload.get(key)
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > max_len
        or _has_control_chars(value)
    ):
        raise LlamaCppAdmissionError(f"Admission receipt field {key!r} is missing or invalid.")
    return value


def _require_positive_int(payload: _JsonDict, key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise LlamaCppAdmissionError(f"Admission receipt field {key!r} must be a positive integer.")
    return value


def _require_false_bool(payload: _JsonDict, key: str) -> bool:
    value = payload.get(key, False)
    if not isinstance(value, bool):
        raise LlamaCppAdmissionError(f"Admission receipt field {key!r} must be a boolean.")
    if value:
        raise LlamaCppAdmissionError(
            f"llama.cpp admission refuses {key}=true; single-model local text mode only."
        )
    return False


def _require_sha256(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value.lower()):
        raise LlamaCppAdmissionError(
            f"{label} must be a 64-character lowercase SHA-256 hex digest."
        )
    return value.lower()


def _parse_utc_timestamp(value: str, *, label: str) -> datetime:
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise LlamaCppAdmissionError(f"Invalid UTC timestamp for {label}: {value!r}") from exc
    if parsed.tzinfo is None:
        raise LlamaCppAdmissionError(f"Timestamp {label} must include an explicit timezone offset.")
    return parsed.astimezone(UTC)


def _parse_shards(raw: object) -> tuple[GgufShardDigest, ...]:
    if not _is_list(raw) or not raw:
        raise LlamaCppAdmissionError(
            "Admission receipt must list at least one GGUF shard in 'gguf_shards'."
        )
    shards: list[GgufShardDigest] = []
    seen_paths: set[str] = set()
    for index, entry in enumerate(raw):
        if not _is_dict(entry):
            raise LlamaCppAdmissionError(f"gguf_shards[{index}] must be a JSON object.")
        shard_path = _require_str(entry, "path", max_len=2048)
        if not Path(shard_path).is_absolute():
            raise LlamaCppAdmissionError(
                f"gguf_shards[{index}].path must be an absolute filesystem path."
            )
        digest = _require_sha256(entry.get("sha256"), label=f"gguf_shards[{index}].sha256")
        if shard_path in seen_paths:
            raise LlamaCppAdmissionError(f"Duplicate GGUF shard path in receipt: {shard_path!r}")
        seen_paths.add(shard_path)
        shards.append(GgufShardDigest(path=shard_path, sha256=digest))
    return tuple(shards)


def _read_receipt_json(receipt_path: Path | str | None) -> tuple[_JsonDict, bytes]:
    raw_path = (
        str(receipt_path).strip()
        if receipt_path is not None
        else os.environ.get(LLAMACPP_RECEIPT_ENV, "").strip()
    )
    if not raw_path:
        raise LlamaCppAdmissionError(
            f"Missing llama.cpp admission receipt. Set {LLAMACPP_RECEIPT_ENV} to a signed/local "
            "owned-server admission receipt file."
        )
    path = Path(raw_path)
    try:
        if not path.is_file():
            raise LlamaCppAdmissionError(f"Admission receipt file not found: {path}")
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise LlamaCppAdmissionError(f"Unable to read admission receipt {path}: {exc}") from exc
    if len(raw_bytes) > _MAX_RECEIPT_BYTES:
        raise LlamaCppAdmissionError(
            f"Admission receipt exceeds {_MAX_RECEIPT_BYTES:,}-byte safety limit."
        )
    try:
        loaded = strict_json_loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise LlamaCppAdmissionError(f"Admission receipt is not valid JSON: {exc}") from exc
    if not _is_dict(loaded):
        raise LlamaCppAdmissionError("Admission receipt must be a JSON object.")
    return loaded, raw_bytes


def load_admission_receipt(receipt_path: Path | str | None = None) -> LlamaCppAdmissionReceipt:
    """Load and structurally validate an explicit llama.cpp admission receipt JSON file."""
    loaded, raw_bytes = _read_receipt_json(receipt_path)
    schema_version = _require_str(loaded, "schema_version", max_len=64)
    if schema_version != LLAMACPP_ADMISSION_SCHEMA:
        raise LlamaCppAdmissionError(
            f"Unsupported llama.cpp admission schema {schema_version!r}; "
            f"expected {LLAMACPP_ADMISSION_SCHEMA!r}."
        )
    endpoint = normalize_loopback_endpoint(_require_str(loaded, "endpoint", max_len=512))
    model_id = _require_str(loaded, "model_id", max_len=_MAX_MODEL_ID_CHARS)
    exe_path = _require_str(loaded, "executable_path", max_len=2048)
    if not Path(exe_path).is_absolute():
        raise LlamaCppAdmissionError("Admission receipt 'executable_path' must be absolute.")
    exe_sha = _require_sha256(loaded.get("executable_sha256"), label="executable_sha256")
    shards = _parse_shards(loaded.get("gguf_shards"))
    pid = _require_positive_int(loaded, "pid")
    process_epoch = _require_str(loaded, "process_epoch", max_len=128)
    issued_at = _require_str(loaded, "issued_at", max_len=64)
    expires_at = _require_str(loaded, "expires_at", max_len=64)
    if _parse_utc_timestamp(expires_at, label="expires_at") <= _parse_utc_timestamp(
        issued_at, label="issued_at"
    ):
        raise LlamaCppAdmissionError("Admission receipt expires_at must be after issued_at.")
    max_slots = _require_positive_int(loaded, "max_slots")
    if max_slots != 1:
        raise LlamaCppAdmissionError(
            f"llama.cpp admission requires max_slots=1 (single physical slot), got {max_slots}."
        )
    context_window = _require_positive_int(loaded, "context_window")
    max_output_tokens = _require_positive_int(loaded, "max_output_tokens")
    if max_output_tokens > context_window:
        raise LlamaCppAdmissionError(
            "Admission receipt max_output_tokens cannot exceed context_window."
        )
    return LlamaCppAdmissionReceipt(
        schema_version=schema_version,
        endpoint=endpoint,
        model_id=model_id,
        executable_path=exe_path,
        executable_sha256=exe_sha,
        gguf_shards=shards,
        pid=pid,
        process_epoch=process_epoch,
        issued_at=issued_at,
        expires_at=expires_at,
        max_slots=max_slots,
        context_window=context_window,
        max_output_tokens=max_output_tokens,
        router_mode=_require_false_bool(loaded, "router_mode"),
        remote_features=_require_false_bool(loaded, "remote_features"),
        tool_mode=_require_false_bool(loaded, "tool_mode"),
        receipt_sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def _check_not_expired(receipt: LlamaCppAdmissionReceipt, now: datetime | None = None) -> None:
    current = (now or datetime.now(UTC)).astimezone(UTC)
    if current >= _parse_utc_timestamp(receipt.expires_at, label="expires_at"):
        raise LlamaCppAdmissionError(
            f"llama.cpp admission receipt expired at {receipt.expires_at}."
        )


def default_process_inspector(pid: int) -> ProcessIdentity:
    """Inspect a local OS process via psutil without spawning child processes."""
    found_pid, exe, epoch, running = inspect_local_process(pid, error_cls=LlamaCppAdmissionError)
    return ProcessIdentity(pid=found_pid, executable_path=exe, process_epoch=epoch, running=running)


def probe_llamacpp_server(
    endpoint: str,
    *,
    expected_model: str,
    expected_shards: tuple[GgufShardDigest, ...],
    expected_max_slots: int,
    expected_context_window: int,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 5.0,
) -> tuple[int, int, str]:
    """Probe native llama-server ``/props`` and ``/v1/models`` with proxy and redirects off."""
    base = normalize_loopback_endpoint(endpoint)
    allowed_shards = {str(Path(shard.path).resolve()) for shard in expected_shards}
    return run_server_probe(
        base,
        expected_model=expected_model,
        allowed_shard_paths=allowed_shards,
        expected_max_slots=expected_max_slots,
        expected_context_window=expected_context_window,
        error_cls=LlamaCppAdmissionError,
        transport=transport,
        timeout=timeout,
    )


def runtime_cache_binding(receipt: LlamaCppAdmissionReceipt) -> str:
    """Bind provider cache keys to receipt hash, process epoch, model, and expiry."""
    material = (
        f"{receipt.receipt_sha256}|{receipt.process_epoch}|{receipt.model_id}|{receipt.expires_at}"
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def has_valid_receipt_policy(
    endpoint: str | None = None,
    *,
    receipt_path: Path | str | None = None,
    now: datetime | None = None,
) -> bool:
    """Fast structural local policy check for cost classification (no network calls)."""
    try:
        receipt = load_admission_receipt(receipt_path)
        _check_not_expired(receipt, now=now)
        configured = (
            endpoint if endpoint is not None else os.environ.get(LLAMACPP_ENDPOINT_ENV, "").strip()
        )
        if configured and normalize_loopback_endpoint(configured) != receipt.endpoint:
            return False
    except LlamaCppAdmissionError:
        return False
    return True


def verify_llamacpp_admission(
    *,
    expected_model: str = "",
    endpoint: str | None = None,
    receipt_path: Path | str | None = None,
    now: datetime | None = None,
    process_inspector: Callable[[int], ProcessIdentity] | None = None,
    transport: httpx.BaseTransport | None = None,
    probe_timeout: float = 5.0,
) -> VerifiedLlamaCppRuntime:
    """Verify full owned-server admission: receipt, expiry, digests, process, and live probe."""
    receipt = load_admission_receipt(receipt_path)
    _check_not_expired(receipt, now=now)
    configured_endpoint = (
        endpoint if endpoint is not None else os.environ.get(LLAMACPP_ENDPOINT_ENV, "").strip()
    )
    if configured_endpoint and normalize_loopback_endpoint(configured_endpoint) != receipt.endpoint:
        raise LlamaCppAdmissionError(
            f"Configured llama.cpp endpoint {configured_endpoint!r} does not match "
            f"admission receipt endpoint {receipt.endpoint!r}."
        )
    if expected_model and expected_model != receipt.model_id:
        raise LlamaCppAdmissionError(
            f"Requested model {expected_model!r} does not match admitted resident model "
            f"{receipt.model_id!r}."
        )
    actual_exe = compute_file_sha256(
        Path(receipt.executable_path), label="executable", error_cls=LlamaCppAdmissionError
    )
    if actual_exe != receipt.executable_sha256:
        raise LlamaCppAdmissionError(
            "llama-server executable SHA-256 digest does not match admission receipt."
        )
    for idx, shard in enumerate(receipt.gguf_shards):
        actual_shard = compute_file_sha256(
            Path(shard.path), label=f"gguf_shards[{idx}]", error_cls=LlamaCppAdmissionError
        )
        if actual_shard != shard.sha256:
            raise LlamaCppAdmissionError(
                f"GGUF shard digest mismatch for {shard.path!r}; admission refused."
            )
    inspector = process_inspector or default_process_inspector
    proc = inspector(receipt.pid)
    if not proc.running or proc.pid != receipt.pid:
        raise LlamaCppAdmissionError(f"Admitted llama-server PID {receipt.pid} is not running.")
    if str(Path(proc.executable_path).resolve()) != str(Path(receipt.executable_path).resolve()):
        raise LlamaCppAdmissionError(
            "Running llama-server executable path does not match admission receipt."
        )
    if proc.process_epoch != receipt.process_epoch:
        raise LlamaCppAdmissionError(
            "Running llama-server process epoch changed; re-issue admission receipt."
        )
    context_window, total_slots, build_info = probe_llamacpp_server(
        receipt.endpoint,
        expected_model=receipt.model_id,
        expected_shards=receipt.gguf_shards,
        expected_max_slots=receipt.max_slots,
        expected_context_window=receipt.context_window,
        transport=transport,
        timeout=probe_timeout,
    )
    return VerifiedLlamaCppRuntime(
        receipt=receipt,
        endpoint=receipt.endpoint,
        model_id=receipt.model_id,
        context_window=context_window,
        max_output_tokens=receipt.max_output_tokens,
        total_slots=total_slots,
        build_info=build_info,
        runtime_binding=runtime_cache_binding(receipt),
    )
