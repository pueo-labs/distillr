"""Branch and boundary tests for distill.commands.init."""

from __future__ import annotations

import json
import os
import stat
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from distill.cli import app
from distill.commands import init as init_mod
from distill.config import DistillConfig
from distill.llm.cost_policy import CostPolicyDecision

runner = CliRunner()


@pytest.fixture(autouse=True)
def _isolate_init_probes(monkeypatch):
    """Ensure tests never trigger host browser, Ollama, or LM Studio probes or leak env vars."""
    monkeypatch.setattr(
        "distill.doctor.checks.check_ollama_model_readiness",
        lambda _model: ("ready", "local proof"),
    )
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.validated_system_browser",
        lambda: None,
    )
    managed_vars = (
        "NODE_OPTIONS",
        "NODE_PATH",
        "PLAYWRIGHT_BROWSERS_PATH",
        "PLAYWRIGHT_NODEJS_PATH",
        "DISTILL_PROVIDER",
        "DISTILL_ANALYSIS_PROVIDER",
        "DISTILL_MODEL",
        "DISTILL_ANALYSIS_MODEL",
        "DISTILL_COST_MODE",
        "DISTILL_BROWSER_EXECUTABLE",
        "OLLAMA_BASE_URL",
        "LMSTUDIO_BASE_URL",
        "XAI_API_KEY",
    )
    saved = {name: os.environ.get(name) for name in managed_vars}
    for name in managed_vars:
        if name != "XAI_API_KEY":
            os.environ.pop(name, None)
    try:
        yield
    finally:
        for name, old_value in saved.items():
            if old_value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old_value


def _setup_env_path(tmp_path: Path, monkeypatch, content: str | None = None) -> Path:
    env_path = tmp_path / ".env"
    if content is not None:
        env_path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(init_mod, "env_file_path", lambda: env_path)
    monkeypatch.setattr(
        "distill.env_files.writable_env_path",
        lambda: env_path,
    )
    monkeypatch.setattr(
        "distill.commands._helpers.get_config",
        lambda: DistillConfig(
            xai_api_key="test-key",
            distill_output_dir=tmp_path / "library",
            distill_cost_mode=os.environ.get("DISTILL_COST_MODE", "auto"),
        ),
    )
    return env_path


# ---------------------------------------------------------------------------
# Pure helper boundary tests
# ---------------------------------------------------------------------------


def test_initial_env_stat_rejects_symlink_mode(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / ".env"
    real_lstat = Path.lstat

    def fake_lstat(self: Path):
        if self == path:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_nlink=1, st_dev=1, st_ino=1)
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    with pytest.raises(ValueError, match="symbolic link"):
        init_mod._initial_env_stat(path)


def test_validate_env_descriptor_rejects_symlink_and_hardlink(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / ".env"
    initial = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_dev=1, st_ino=10)
    real_lstat = Path.lstat
    real_fstat = os.fstat

    # Case 1: path became a symlink between open and validation.
    monkeypatch.setattr(
        init_mod.os,
        "fstat",
        lambda fd: (
            SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_dev=1, st_ino=10)
            if fd == 99
            else real_fstat(fd)
        ),
    )
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda self: (
            SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_nlink=1, st_dev=1, st_ino=10)
            if self == path
            else real_lstat(self)
        ),
    )
    with pytest.raises(ValueError, match="symbolic link"):
        init_mod._validate_env_descriptor(path, 99, initial)  # type: ignore[arg-type]

    # Case 2: descriptor or path has multiple hard links.
    monkeypatch.setattr(
        init_mod.os,
        "fstat",
        lambda fd: (
            SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=2, st_dev=1, st_ino=10)
            if fd == 99
            else real_fstat(fd)
        ),
    )
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda self: (
            SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_dev=1, st_ino=10)
            if self == path
            else real_lstat(self)
        ),
    )
    with pytest.raises(ValueError, match="multiply linked"):
        init_mod._validate_env_descriptor(path, 99, initial)  # type: ignore[arg-type]


def test_open_existing_env_returns_none_when_file_vanishes_before_open(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / ".env"
    path.write_text("XAI_API_KEY=abc\n", encoding="utf-8")

    def vanish_open(_file_path, _flags):
        raise FileNotFoundError("vanished")

    monkeypatch.setattr(init_mod.os, "open", vanish_open)

    assert init_mod._open_existing_env(path) is None


def test_create_env_text_exclusive_closes_descriptor_and_cleans_temp_on_fdopen_failure(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / ".env"
    closed: list[int] = []
    real_close = os.close

    def track_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fdopen(_fd: int, *_args, **_kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(init_mod.os, "fdopen", fail_fdopen)
    monkeypatch.setattr(init_mod.os, "close", track_close)

    with pytest.raises(OSError, match="fdopen failed"):
        init_mod._create_env_text_exclusive(path, "KEY=val\n")

    assert len(closed) == 1
    assert list(tmp_path.glob(".*.tmp")) == []


def test_create_env_if_absent_raises_after_exhausting_race_retries(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / ".env"
    monkeypatch.setattr(init_mod, "_open_existing_env", lambda _p: None)
    monkeypatch.setattr(init_mod, "_create_env_text_exclusive", lambda _p, _c: False)

    with pytest.raises(OSError, match="changed repeatedly while it was being created"):
        init_mod._create_env_if_absent(path, "X=1\n")


def test_set_env_var_raises_after_exhausting_race_retries(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / ".env"
    monkeypatch.setattr(init_mod, "_read_existing_env", lambda _p: None)
    monkeypatch.setattr(init_mod, "_create_env_text_exclusive", lambda _p, _c: False)

    with pytest.raises(OSError, match="changed repeatedly while it was being opened"):
        init_mod.set_env_var(path, "XAI_API_KEY", "abc")


def test_render_env_assignment_handles_empty_value() -> None:
    assert init_mod._render_env_assignment("XAI_API_KEY", "") == "XAI_API_KEY="


def test_validate_xai_overrides_model_when_provided(tmp_path: Path, monkeypatch) -> None:
    captured: list[tuple[str, str]] = []
    cfg = DistillConfig(xai_api_key="test-key", distill_output_dir=tmp_path / "library")
    monkeypatch.setattr("distill.commands._helpers.get_config", lambda: cfg)

    def fake_validate(provider: str, passed_cfg: DistillConfig) -> tuple[str, str]:
        captured.append((provider, passed_cfg.xai_analysis_model))
        return ("ok", passed_cfg.xai_analysis_model)

    monkeypatch.setattr("distill.doctor.checks.doctor_validate_key", fake_validate)

    status, model = init_mod._validate_xai("grok-custom")

    assert (status, model) == ("ok", "grok-custom")
    assert captured == [("xai", "grok-custom")]


def test_emit_verdict_local_without_model_and_missing_analysis_route(monkeypatch) -> None:
    stream = StringIO()
    monkeypatch.setattr(
        init_mod,
        "console",
        Console(file=stream, force_terminal=False, width=120, color_system=None),
    )
    monkeypatch.setattr(init_mod, "json_mode_active", lambda: False)

    # Local provider with no local_model and analysis_provider="ollama" -> shows "(no model yet)".
    state_no_model: init_mod.InitState = {
        "env_file": ".env",
        "env_created": False,
        "provider": "local",
        "xai_key": "missing",
        "local": "ollama: running",
        "browser": "installed",
        "ready": False,
        "next": "",
        "blocking": ["Set DISTILL_MODEL"],
        "analysis_provider": "ollama",
        "analysis_model": "",
    }
    init_mod._emit_verdict(state_no_model)
    out = stream.getvalue()
    assert "Local provider: ollama: running" in out
    assert "Local model:" not in out
    assert "Analysis route: ollama / (no model yet)" in out

    # Missing analysis_provider -> omits Analysis route line completely.
    stream2 = StringIO()
    monkeypatch.setattr(
        init_mod,
        "console",
        Console(file=stream2, force_terminal=False, width=120, color_system=None),
    )
    state_no_route: init_mod.InitState = {
        "env_file": ".env",
        "env_created": False,
        "provider": "cloud",
        "xai_key": "missing",
        "local": "",
        "browser": "missing",
        "ready": False,
        "next": "",
        "blocking": ["Missing key"],
    }
    init_mod._emit_verdict(state_no_route)
    assert "Analysis route:" not in stream2.getvalue()


def test_local_model_inventory_routes_ollama_and_lmstudio(monkeypatch) -> None:
    monkeypatch.setattr(
        "distill.doctor.checks.check_ollama_status",
        lambda: ("running", ["qwen3.5:27b"]),
    )
    monkeypatch.setattr(
        "distill.doctor.checks.check_lmstudio_models",
        lambda: ("running", ["llama-3.3"]),
    )

    assert init_mod._local_model_inventory("ollama") == ("running", ["qwen3.5:27b"])
    assert init_mod._local_model_inventory("lmstudio") == ("running", ["llama-3.3"])


def test_string_coercion_and_discard_helpers() -> None:
    assert init_mod._string_mapping("not-a-dict") == {}
    assert init_mod._string_tuple_set(["not-a-tuple"]) == set()


def test_discard_overwritten_dotenv_values_preserves_shell_vars(monkeypatch) -> None:
    monkeypatch.setenv("KEEP_ME", "shell-val")
    monkeypatch.setenv("DROP_ME", "dotenv-val")

    init_mod._discard_overwritten_dotenv_values(
        "KEEP_ME=file-val\nDROP_ME=file-val\n",
        preserved_names={"KEEP_ME"},
    )

    assert os.environ.get("KEEP_ME") == "shell-val"
    assert "DROP_ME" not in os.environ


# ---------------------------------------------------------------------------
# init_cmd behavioral & boundary tests
# ---------------------------------------------------------------------------


def test_init_json_no_metered_cloud_request_switches_to_local_quietly(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["qwen3.5:27b"])
    )

    result = runner.invoke(
        app,
        ["--json", "--cost-mode", "no-metered", "init", "--provider", "cloud", "--yes"],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["data"]["provider"] == "local"
    assert payload["data"]["ready"] is True


def test_init_json_cloud_interactive_key_entry_and_model_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    env_path = _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setattr(init_mod, "tty_prompt", lambda *_a, **_kw: "xai-entered-secret")
    monkeypatch.setattr(init_mod, "_validate_xai", lambda _m="": ("ok", "grok-other-model"))
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "cloud", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["ready"] is False
    assert any(
        "did not confirm the exact configured analysis model" in msg
        for msg in payload["data"]["blocking"]
    )
    assert "XAI_API_KEY=xai-entered-secret" in env_path.read_text(encoding="utf-8")


def test_init_cloud_blocks_when_persisted_analysis_provider_overrides_xai(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_env_path(
        tmp_path,
        monkeypatch,
        content="DISTILL_ANALYSIS_PROVIDER=gemini\nXAI_API_KEY=test-key\n",
    )
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    # Simulate dotenv loading DISTILL_ANALYSIS_PROVIDER without shell conflict.
    monkeypatch.setattr(
        "distill.llm.router.RouterConfig.resolve",
        lambda self, task: ("gemini", "gemini-3.8-flash"),
    )

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "cloud", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["xai_key"] == "not-checked"
    assert any(
        "Configured analysis route 'gemini' overrides the selected xAI route" in msg
        for msg in payload["data"]["blocking"]
    )


def test_init_local_uses_existing_analysis_provider_and_empty_ollama_inventory(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_env_path(
        tmp_path,
        monkeypatch,
        content="DISTILL_ANALYSIS_PROVIDER=ollama\n",
    )
    monkeypatch.setenv("DISTILL_ANALYSIS_PROVIDER", "ollama")
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(init_mod, "_local_model_inventory", lambda _prov: ("running", []))

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["provider"] == "local"
    assert payload["data"]["local"] == "ollama: running"
    assert payload["data"]["local_model"] == ""
    assert any(
        "Set DISTILL_MODEL or DISTILL_ANALYSIS_MODEL" in m for m in payload["data"]["blocking"]
    )


def test_init_local_blocks_when_route_is_not_local(tmp_path: Path, monkeypatch) -> None:
    _setup_env_path(
        tmp_path,
        monkeypatch,
        content="DISTILL_ANALYSIS_PROVIDER=gemini\n",
    )
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(
        "distill.llm.router.RouterConfig.resolve",
        lambda self, task: ("gemini", "gemini-3.8-flash"),
    )

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["local"] == "gemini: blocked"
    assert any("is not local" in m for m in payload["data"]["blocking"])


def test_init_local_blocks_non_loopback_endpoint_even_when_cost_policy_allows(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(
        "distill.llm.cost_policy.evaluate_route_cost_policy",
        lambda **_kw: CostPolicyDecision(
            allowed=True,
            cost_mode="paid-ok",
            provider="ollama",
            workload="init",
            cost_class="unknown",
            reason="non-loopback",
        ),
    )

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert any("not proven loopback" in m for m in payload["data"]["blocking"])


def test_init_local_ollama_proof_blocker_surfaces_detail(tmp_path: Path, monkeypatch) -> None:
    _setup_env_path(
        tmp_path,
        monkeypatch,
        content="DISTILL_PROVIDER=ollama\nDISTILL_MODEL=qwen3.5:27b\n",
    )
    monkeypatch.setenv("DISTILL_MODEL", "qwen3.5:27b")
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["qwen3.5:27b"])
    )
    monkeypatch.setattr(
        "distill.doctor.checks.check_ollama_model_readiness",
        lambda _model: ("blocked", "Remote cloud alias refused in local setup."),
    )

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["local_model_ready"] is False
    assert "Remote cloud alias refused in local setup." in payload["data"]["blocking"]


def test_init_local_lmstudio_missing_model_blocker(tmp_path: Path, monkeypatch) -> None:
    _setup_env_path(
        tmp_path,
        monkeypatch,
        content="DISTILL_PROVIDER=lmstudio\nDISTILL_MODEL=missing-model\n",
    )
    monkeypatch.setenv("DISTILL_PROVIDER", "lmstudio")
    monkeypatch.setenv("DISTILL_MODEL", "missing-model")
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "installed")
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["other-model"])
    )

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert any("not loaded in LM Studio" in m for m in payload["data"]["blocking"])


def test_init_browser_path_unsupported_os_found_and_not_found(tmp_path: Path, monkeypatch) -> None:
    # Case 1: system browser found on unsupported OS -> warns and records path.
    _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "missing")
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.validated_system_browser",
        lambda: "/usr/bin/chromium",
    )
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.playwright_os_supported",
        lambda: False,
    )
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["qwen3.5:27b"])
    )
    monkeypatch.setattr("distill.banner.show_signature", lambda *_a, **_kw: None)

    result = runner.invoke(
        app,
        ["init", "--provider", "local", "--yes", "--browser-path", "/usr/bin/chromium"],
    )

    assert result.exit_code == 0, result.output
    assert "Using the system browser instead of downloading Chromium" in " ".join(
        result.output.split()
    )

    # Case 2: --browser-path provided but rejected by validated_system_browser -> clears env var.
    _setup_env_path(tmp_path / "second", monkeypatch)
    (tmp_path / "second").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.validated_system_browser",
        lambda: None,
    )

    result2 = runner.invoke(
        app,
        [
            "init",
            "--provider",
            "local",
            "--yes",
            "--no-browser",
            "--browser-path",
            "/invalid/chromium",
        ],
    )

    assert result2.exit_code == 1
    assert "DISTILL_BROWSER_EXECUTABLE" not in os.environ
    assert "bundled Chromium download is likely to fail" in " ".join(result2.output.split())


def test_init_json_installs_chromium_quietly(tmp_path: Path, monkeypatch) -> None:
    _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "missing")
    monkeypatch.setattr(init_mod, "_install_chromium", lambda: True)
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["qwen3.5:27b"])
    )
    monkeypatch.setattr("distill.banner.show_signature", lambda *_a, **_kw: None)

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--browser"],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["data"]["browser"] == "installed"
    assert payload["data"]["ready"] is True


def test_init_unsafe_browser_and_route_resolution_error_at_verdict(
    tmp_path: Path, monkeypatch
) -> None:
    _setup_env_path(tmp_path, monkeypatch)
    monkeypatch.setattr(init_mod, "chromium_status", lambda: "unsafe")
    monkeypatch.setattr(
        "distill.process_security.unsafe_package_overrides",
        lambda: ["NODE_OPTIONS"],
    )
    monkeypatch.setattr(
        init_mod, "_local_model_inventory", lambda _prov: ("running", ["qwen3.5:27b"])
    )

    # Let step 3 resolve normally, then fail on the final verdict RouterConfig().resolve call.
    from distill.llm.router import RouterConfig

    real_resolve = RouterConfig.resolve
    calls = {"n": 0}

    def resolve_then_fail(self, task):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("verdict resolve error")
        return real_resolve(self, task)

    monkeypatch.setattr(RouterConfig, "resolve", resolve_then_fail)

    result = runner.invoke(
        app,
        ["--json", "init", "--provider", "local", "--yes", "--no-browser"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["data"]["browser"] == "unsafe"
    assert any(
        "Remove unsafe browser execution environment variables: NODE_OPTIONS" in m
        for m in payload["data"]["blocking"]
    )
    assert "analysis_provider" not in payload["data"]
