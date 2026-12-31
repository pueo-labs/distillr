# pyright: strict
"""Local process inspection, file digest hashing, and native llama-server probes."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol, TypeGuard

import httpx
import psutil

from distill.parsing import strict_json_loads

_MAX_PROBE_BYTES = 1024 * 1024
_HASH_CHUNK_BYTES = 1024 * 1024


class _JsonDict(Protocol):
    def get(self, key: str, default: object = None, /) -> object: ...


def _is_dict(value: object) -> TypeGuard[_JsonDict]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def compute_file_sha256(path: Path, *, label: str, error_cls: type[RuntimeError]) -> str:
    """Compute SHA-256 of an existing local regular file in bounded chunks."""
    try:
        if not path.is_file():
            raise error_cls(f"Missing verified local file for {label}: {path}")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(_HASH_CHUNK_BYTES):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError as exc:
        raise error_cls(f"Unable to hash {label} ({path}): {exc}") from exc


def inspect_local_process(pid: int, *, error_cls: type[RuntimeError]) -> tuple[int, str, str, bool]:
    """Inspect a local OS process via psutil without spawning child processes."""
    try:
        proc = psutil.Process(pid)
        running = proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        exe = str(Path(proc.exe()).resolve())
        epoch = f"{pid}:{proc.create_time():.6f}"
    except (psutil.Error, OSError) as exc:
        raise error_cls(f"Unable to verify local llama-server PID {pid}: {exc}") from exc
    return pid, exe, epoch, running


def _probe_get_json(client: httpx.Client, url: str, *, error_cls: type[RuntimeError]) -> _JsonDict:
    try:
        response = client.get(url)
    except httpx.HTTPError as exc:
        raise error_cls(f"Failed to probe local llama.cpp at {url}: {exc}") from exc
    if 300 <= response.status_code < 400:
        raise error_cls(
            f"Redirect ({response.status_code}) refused on local llama.cpp endpoint {url}."
        )
    if response.status_code != 200:
        raise error_cls(f"Local llama.cpp probe {url} returned HTTP {response.status_code}.")
    if len(response.content) > _MAX_PROBE_BYTES:
        raise error_cls(f"Local llama.cpp probe {url} exceeded {_MAX_PROBE_BYTES:,}-byte limit.")
    try:
        parsed = strict_json_loads(response.content.decode("utf-8"))
    except (UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise error_cls(f"Local llama.cpp probe {url} returned invalid JSON: {exc}") from exc
    if not _is_dict(parsed):
        raise error_cls(f"Local llama.cpp probe {url} did not return a JSON object.")
    return parsed


def _validate_props_payload(
    props: _JsonDict,
    *,
    allowed_shard_paths: set[str],
    expected_max_slots: int,
    expected_context_window: int,
    error_cls: type[RuntimeError],
) -> tuple[int, int, str]:
    for flag in (
        "is_router",
        "router_mode",
        "remote_features",
        "tool_calling",
        "tools_enabled",
        "webui_remote",
    ):
        if props.get(flag):
            raise error_cls(f"llama.cpp server advertised forbidden feature {flag}=true.")
    build_info = props.get("build_info")
    if not isinstance(build_info, str) or not build_info.strip():
        raise error_cls(
            "Server /props lacks native llama.cpp 'build_info'; generic compatible server refused."
        )
    total_slots = props.get("total_slots")
    if (
        isinstance(total_slots, bool)
        or not isinstance(total_slots, int)
        or total_slots != expected_max_slots
    ):
        raise error_cls(
            f"llama.cpp server total_slots={total_slots!r} does not match "
            f"admitted max_slots={expected_max_slots}."
        )
    gen = props.get("default_generation_settings")
    n_ctx = gen.get("n_ctx") if _is_dict(gen) else None
    if isinstance(n_ctx, bool) or not isinstance(n_ctx, int) or n_ctx <= 0:
        raise error_cls("Server /props lacks valid default_generation_settings.n_ctx.")
    if n_ctx < expected_context_window:
        raise error_cls(
            f"llama.cpp server n_ctx ({n_ctx}) is smaller than admitted "
            f"context_window ({expected_context_window})."
        )
    model_path = props.get("model_path")
    if (
        isinstance(model_path, str)
        and model_path.strip()
        and str(Path(model_path).resolve()) not in allowed_shard_paths
    ):
        raise error_cls("llama.cpp server model_path does not match any admitted GGUF shard.")
    return expected_context_window, total_slots, build_info.strip()


def run_server_probe(
    base_url: str,
    *,
    expected_model: str,
    allowed_shard_paths: set[str],
    expected_max_slots: int,
    expected_context_window: int,
    error_cls: type[RuntimeError],
    transport: httpx.BaseTransport | None = None,
    timeout: float = 5.0,
) -> tuple[int, int, str]:
    """Probe native llama-server ``/props`` and ``/v1/models`` with proxy and redirects off."""
    client_kwargs: dict[str, object] = {
        "trust_env": False,
        "follow_redirects": False,
        "timeout": timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
        props = _probe_get_json(client, f"{base_url}/props", error_cls=error_cls)
        context_window, total_slots, build_info = _validate_props_payload(
            props,
            allowed_shard_paths=allowed_shard_paths,
            expected_max_slots=expected_max_slots,
            expected_context_window=expected_context_window,
            error_cls=error_cls,
        )
        models_payload = _probe_get_json(client, f"{base_url}/v1/models", error_cls=error_cls)
        data = models_payload.get("data")
        if not _is_list(data) or len(data) != 1 or not _is_dict(data[0]):
            raise error_cls(
                "llama.cpp /v1/models must expose exactly one resident model (no router/multi-model)."
            )
        served_model = data[0].get("id")
        if not isinstance(served_model, str) or served_model != expected_model:
            raise error_cls(
                f"llama.cpp resident model {served_model!r} does not match expected {expected_model!r}."
            )
    return context_window, total_slots, build_info
