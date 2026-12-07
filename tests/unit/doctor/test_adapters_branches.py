"""Branch and boundary tests for distill.doctor.adapters."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from distill.doctor import adapters


class _FakeProcess:
    pid = 999

    def __init__(
        self,
        *,
        stdout: bytes | None = b"",
        stderr: bytes | None = b"",
        returncode: int | None = 0,
    ) -> None:
        self.stdout = io.BytesIO(stdout) if stdout is not None else None
        self.stderr = io.BytesIO(stderr) if stderr is not None else None
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def _stub_subprocess_boundary(
    monkeypatch: pytest.MonkeyPatch,
    popen_fn: Any,
    *,
    wait_fn: Any = None,
) -> None:
    monkeypatch.setattr(adapters.subprocess, "Popen", popen_fn)
    monkeypatch.setattr(adapters, "package_install_context", lambda: ("/trusted", {"PATH": "safe"}))
    monkeypatch.setattr(adapters, "assign_windows_memory_job", lambda *a, **kw: None)
    monkeypatch.setattr(adapters, "close_windows_job", lambda _job: None)
    monkeypatch.setattr(adapters, "terminate_isolated_process_tree", lambda _proc: None)
    monkeypatch.setattr(
        adapters,
        "wait_for_process_budget",
        wait_fn or (lambda *a, **kw: 0),
    )


def test_adapter_report_and_probe_to_dict_serialize_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(adapters, "resolve_executable", lambda _binary: None)

    report = adapters.adapter_doctor_report(
        environ={},
        home_dir=tmp_path,
        runner=lambda _cmd, _timeout: (0, "", ""),
    )
    serialized = report.to_dict()

    assert serialized["schema_version"] == "adapter-doctor.v1"
    assert serialized["no_metered_ready"] == []
    assert len(serialized["adapters"]) == len(adapters.adapter_specs())
    first = serialized["adapters"][0]
    assert first["name"] == "codex"
    assert first["installed"] is False


def test_run_command_handles_popen_oserror_missing_pipes_and_none_returncode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Popen itself raises OSError -> process is None, capture is None
    def raise_oserror(*args: Any, **kwargs: Any) -> Any:
        raise OSError("cannot spawn")

    _stub_subprocess_boundary(monkeypatch, raise_oserror)
    code, stdout, stderr = adapters._run_command(("/trusted/tool", "--version"), 5)
    assert code == 124
    assert stdout == ""
    assert "child process could not be supervised" in stderr

    # 2. Child exposes missing diagnostic pipes (stdout is None) -> raises OSError inside try
    no_pipe_proc = _FakeProcess(stdout=None, stderr=b"")
    _stub_subprocess_boundary(monkeypatch, lambda *a, **kw: no_pipe_proc)
    code2, stdout2, stderr2 = adapters._run_command(("/trusted/tool", "--version"), 5)
    assert code2 == 124
    assert stdout2 == ""
    assert "child process could not be supervised" in stderr2

    # 3. Child completes with returncode=None (not int) -> returns resource exit code
    none_rc_proc = _FakeProcess(stdout=b"ok", stderr=b"", returncode=None)
    _stub_subprocess_boundary(monkeypatch, lambda *a, **kw: none_rc_proc)
    code3, stdout3, stderr3 = adapters._run_command(("/trusted/tool", "--version"), 5)
    assert code3 == 124
    assert stdout3 == "ok"
    assert stderr3 == ""


def test_run_command_appends_reasons_after_existing_stderr_and_enforces_output_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapters, "_ADAPTER_PROBE_OUTPUT_BYTES", 4)

    # Existing stderr + timeout reason exercises stderr newline concatenation + code 124
    proc_timeout = _FakeProcess(stdout=b"hi", stderr=b"err\n", returncode=0)
    _stub_subprocess_boundary(
        monkeypatch,
        lambda *a, **kw: proc_timeout,
        wait_fn=lambda *a, **kw: (_ for _ in ()).throw(
            adapters.ProcessBudgetExceeded("time", 1, 2)
        ),
    )
    code, stdout, stderr = adapters._run_command(("/trusted/tool", "--version"), 1)
    assert code == 124
    assert stdout == "hi"
    assert stderr.startswith("err\n")
    assert "Distill adapter probe blocked:" in stderr

    # Output truncation without resource error returns exit code 125
    proc_trunc = _FakeProcess(stdout=b"abcdef", stderr=b"warn", returncode=0)
    _stub_subprocess_boundary(monkeypatch, lambda *a, **kw: proc_trunc)
    code2, stdout2, stderr2 = adapters._run_command(("/trusted/tool", "--version"), 5)
    assert code2 == 125
    assert stdout2 == "abcd"
    assert "warn\nDistill adapter probe blocked: stdout exceeded 4-byte limit" in stderr2

    # Invalid UTF-8 output returns exit code 125
    proc_bad_utf8 = _FakeProcess(stdout=b"\xff\xfe", stderr=b"", returncode=0)
    _stub_subprocess_boundary(monkeypatch, lambda *a, **kw: proc_bad_utf8)
    code3, stdout3, stderr3 = adapters._run_command(("/trusted/tool", "--version"), 5)
    assert code3 == 125
    assert stdout3 == ""
    assert "stdout is not valid UTF-8" in stderr3

    # Clean exit with exact-limit output returns 0
    proc_ok = _FakeProcess(stdout=b"abcd", stderr=b"", returncode=0)
    _stub_subprocess_boundary(monkeypatch, lambda *a, **kw: proc_ok)
    assert adapters._run_command(("/trusted/tool", "--version"), 5) == (0, "abcd", "")


def test_command_and_auth_probes_handle_nonzero_exits_bad_json_and_blocked_reasons() -> None:
    cmd_probes = (
        adapters.CommandProbe("version", ("tool", "--version")),
        adapters.CommandProbe("help", ("tool", "--help"), ("--json",)),
    )
    responses = iter(
        [
            (1, "", "plain error"),
            (125, "", "Distill adapter probe blocked: stdout exceeded 4-byte limit"),
        ]
    )
    cmd_result = adapters._run_command_probes(
        cmd_probes,
        runner=lambda _cmd, _timeout: next(responses),
        executable="/trusted/tool",
        timeout_seconds=5,
    )
    assert "version exited 1" in cmd_result.blocked_reasons
    assert (
        "Distill adapter probe blocked: stdout exceeded 4-byte limit" in cmd_result.blocked_reasons
    )
    assert cmd_result.missing_flags == ["--json"]

    auth_probes = (
        adapters.AuthCommandProbe("auth_fail", ("tool", "auth"), (), ("oauth",)),
        adapters.AuthCommandProbe("auth_blocked", ("tool", "auth"), (), ("oauth",)),
        adapters.AuthCommandProbe("auth_bad_json", ("tool", "auth"), (), ("oauth",)),
        adapters.AuthCommandProbe("auth_oversized", ("tool", "auth"), (), ("oauth",)),
    )
    auth_responses = iter(
        [
            (2, "", "auth error"),
            (124, "", "Distill adapter probe blocked: time budget exceeded"),
            (0, "not-json", ""),
            (0, "\ud800", ""),
        ]
    )
    auth_result = adapters._run_auth_command_probes(
        auth_probes,
        runner=lambda _cmd, _timeout: next(auth_responses),
        executable="/trusted/tool",
        timeout_seconds=5,
    )
    assert "auth_fail exited 2" in auth_result.blocked_reasons
    assert "Distill adapter probe blocked: time budget exceeded" in auth_result.blocked_reasons
    assert "auth_bad_json output is not JSON" in auth_result.blocked_reasons
    assert (
        "auth_oversized output blocked: auth JSON is not valid UTF-8" in auth_result.blocked_reasons
    )


def test_scan_config_probes_handles_lstat_oserror_and_structured_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / ".tool" / "settings.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"session":"oauth"}', encoding="utf-8")
    probe = adapters.ConfigProbe("~/.tool/settings.json", (".tool", "settings.json"), ())

    orig_lstat = Path.lstat

    def failing_lstat(self: Path) -> os.stat_result:
        if self == target:
            raise PermissionError("denied")
        return orig_lstat(self)

    monkeypatch.setattr(Path, "lstat", failing_lstat)
    result = adapters._scan_config_probes((probe,), tmp_path)
    assert result.files_found == ["~/.tool/settings.json"]
    assert result.blocked_reasons == ["~/.tool/settings.json could not be inspected safely"]

    # Restore lstat and trigger _StructuredInputBlocked via invalid UTF-8
    monkeypatch.setattr(Path, "lstat", orig_lstat)
    target.write_bytes(b"\xff\xfe")
    result_utf8 = adapters._scan_config_probes((probe,), tmp_path)
    assert result_utf8.blocked_reasons == ["~/.tool/settings.json blocked: file is not valid UTF-8"]


def test_json_and_config_marker_keys_cover_limits_suffix_and_parser_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _json_marker_keys: lone surrogate -> UnicodeEncodeError
    with pytest.raises(adapters._StructuredInputBlocked, match="valid UTF-8"):
        adapters._json_marker_keys("\ud800")

    # _json_marker_keys: byte limit exceeded
    monkeypatch.setattr(adapters, "_ADAPTER_AUTH_JSON_BYTES", 4)
    with pytest.raises(adapters._StructuredInputBlocked, match="byte limit"):
        adapters._json_marker_keys('{"a": 1}')
    monkeypatch.setattr(adapters, "_ADAPTER_AUTH_JSON_BYTES", 256 * 1024)

    # _json_marker_keys: parser RecursionError
    monkeypatch.setattr(
        adapters.json,
        "loads",
        lambda _text: (_ for _ in ()).throw(RecursionError("too deep")),
    )
    with pytest.raises(adapters._StructuredInputBlocked, match="parser resource limit"):
        adapters._json_marker_keys("{}")
    monkeypatch.setattr(adapters.json, "loads", json.loads)

    # _config_marker_keys: directory instead of regular file -> validate_confined_path returns None
    dir_as_config = tmp_path / "as_dir.json"
    dir_as_config.mkdir()
    with pytest.raises(adapters._StructuredInputBlocked, match="confined regular file"):
        adapters._config_marker_keys(dir_as_config, tmp_path)

    # _config_marker_keys: file exceeds byte limit
    cfg = tmp_path / "settings.json"
    cfg.write_text('{"session": "oauth"}', encoding="utf-8")
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_BYTES", 4)
    with pytest.raises(adapters._StructuredInputBlocked, match="byte limit"):
        adapters._config_marker_keys(cfg, tmp_path)
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_BYTES", 1024 * 1024)

    # _config_marker_keys: read_confined_bytes returns None (TOCTOU failure)
    monkeypatch.setattr(adapters, "read_confined_bytes", lambda *a, **kw: None)
    with pytest.raises(adapters._StructuredInputBlocked, match="could not be read safely"):
        adapters._config_marker_keys(cfg, tmp_path)
    monkeypatch.undo()

    # _config_marker_keys: unsupported suffix returns empty set
    unknown_suffix = tmp_path / "settings.yaml"
    unknown_suffix.write_text("auth: oauth\n", encoding="utf-8")
    assert adapters._config_marker_keys(unknown_suffix, tmp_path) == set()

    # _config_marker_keys: parser MemoryError/RecursionError
    monkeypatch.setattr(
        adapters.json,
        "loads",
        lambda _text: (_ for _ in ()).throw(MemoryError("oom")),
    )
    with pytest.raises(adapters._StructuredInputBlocked, match="config parser resource limit"):
        adapters._config_marker_keys(cfg, tmp_path)


def test_flatten_config_keys_covers_lists_scalars_and_all_length_depth_node_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # List traversal and non-str/non-container scalar (int, bool, None)
    keys = adapters._flatten_config_keys({"auth": ["oauth", 123, True, None]})
    assert "auth" in keys
    assert "oauth" in keys

    # Node limit
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_NODES", 2)
    with pytest.raises(adapters._StructuredInputBlocked, match="node limit"):
        adapters._flatten_config_keys({"a": 1, "b": 2})
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_NODES", 10_000)

    # Depth limit
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_DEPTH", 1)
    with pytest.raises(adapters._StructuredInputBlocked, match="depth limit"):
        adapters._flatten_config_keys({"a": {"b": "c"}})
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_DEPTH", 64)

    # Key length limit
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_KEY_CHARS", 4)
    with pytest.raises(adapters._StructuredInputBlocked, match="key length limit"):
        adapters._flatten_config_keys({"toolong": "v"})
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_KEY_CHARS", 512)

    # Path length limit
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_PATH_CHARS", 6)
    with pytest.raises(adapters._StructuredInputBlocked, match="path length limit"):
        adapters._flatten_config_keys({"abcd": {"efgh": "v"}})
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_PATH_CHARS", 4_096)

    # Value length limit
    monkeypatch.setattr(adapters, "_ADAPTER_CONFIG_MAX_VALUE_CHARS", 5)
    with pytest.raises(adapters._StructuredInputBlocked, match="value length limit"):
        adapters._flatten_config_keys({"k": "123456"})
