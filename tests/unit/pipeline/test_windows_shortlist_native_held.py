"""Run an exact, held native NTFS fixture, never production shortlist storage."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "windows_shortlist"
_ADAPTER_SHA256 = "42cca6a68ccb151580707df781033817052fecfaa02119a5aa0d23abf9f37aeb"
_HARNESS_SHA256 = "db4251a7015540fa7b65dc940eb757970234f8e4df5b0540051c0677e1b2b5a1"


@pytest.mark.skipif(
    sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"},
    reason="Held native x64 Windows NTFS fixture only; no cross-platform qualification",
)
def test_held_windows_shortlist_native_primitives(tmp_path: Path) -> None:
    adapter = _FIXTURES / "adapter.py.txt"
    harness = _FIXTURES / "harness.py.txt"
    assert hashlib.sha256(adapter.read_bytes()).hexdigest() == _ADAPTER_SHA256
    assert hashlib.sha256(harness.read_bytes()).hexdigest() == _HARNESS_SHA256
    # No real library, provider keys, environment settings, or external writes.
    # The native subprocess also verifies the actual OS process machine type.
    system_root = os.environ["SYSTEMROOT"]
    fixture_root = tmp_path / "held-native"
    fixture_root.mkdir()
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(harness),
            str(adapter),
            _ADAPTER_SHA256,
        ],
        cwd=fixture_root,
        env={
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "TEMP": str(fixture_root),
            "TMP": str(fixture_root),
            "TMPDIR": str(fixture_root),
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    diagnostic = f"{result.stdout}\n{result.stderr}"
    lines = result.stdout.splitlines()
    assert lines, diagnostic
    receipt = json.loads(lines[-1])
    assert receipt["production_enabled"] is False, diagnostic
    assert receipt["tests"] == 12, diagnostic
    assert receipt["failures"] == receipt["errors"] == 0, diagnostic
    if result.returncode == 77:
        assert receipt["skips"] > 0 and receipt["fixture_pass"] is False, diagnostic
        pytest.skip("Windows native fixture HOLD: " + "; ".join(receipt["skip_reasons"]))
    assert result.returncode == 0, diagnostic
    assert receipt["skips"] == 0 and receipt["fixture_pass"] is True, diagnostic
