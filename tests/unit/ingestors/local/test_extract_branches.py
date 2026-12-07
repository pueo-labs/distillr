"""Branch-coverage unit tests for distill.ingestors.local.extract."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from distill.ingestors.local import extract as extract_mod
from distill.ingestors.local.extract import (
    LocalExtractionError,
    _check_size,
    _extract_html_snapshot,
    _extract_snapshot,
    _html_to_text,
    _HTMLParseLimit,
    _read_local_snapshot,
    _run_pdf_worker,
    _TextExtractor,
    extract_pdf_text_bounded,
)
from distill.process_resources import ProcessBudgetExceeded


def test_read_local_snapshot_handles_lstat_oserror_and_unconfined_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "denied.txt"
    target.write_text("hello", encoding="utf-8")

    def _fail_lstat(self: Path) -> object:
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "lstat", _fail_lstat)
    with pytest.raises(LocalExtractionError, match=r"Could not inspect denied\.txt"):
        _read_local_snapshot(target)

    monkeypatch.undo()
    monkeypatch.setattr(extract_mod, "read_confined_bytes", lambda *a, **kw: None)
    with pytest.raises(LocalExtractionError, match="unsafe or unreadable"):
        _read_local_snapshot(target)


def test_extract_snapshot_rejects_unsupported_extension() -> None:
    with pytest.raises(LocalExtractionError, match="Unsupported local document extension"):
        _extract_snapshot(b"data", ".bin", max_chars=None)


def test_check_size_accepts_small_and_rejects_oversized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(extract_mod, "_MAX_FILE_BYTES", 8)
    small = tmp_path / "small.txt"
    small.write_bytes(b"1234")
    _check_size(small)

    large = tmp_path / "large.txt"
    large.write_bytes(b"0123456789")
    with pytest.raises(LocalExtractionError, match="ingest cap"):
        _check_size(large)


@pytest.mark.parametrize(
    "bad_timeout",
    [True, False, 0, -1, -0.5, float("nan"), float("inf"), "5"],
)
def test_extract_pdf_text_bounded_rejects_invalid_timeout(
    tmp_path: Path,
    bad_timeout: Any,
) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    with pytest.raises(ValueError, match="positive number"):
        extract_pdf_text_bounded(pdf, max_chars=100, max_pages=5, timeout_seconds=bad_timeout)


class _FakeWorkerProcess:
    def __init__(
        self,
        *,
        stdin: io.BytesIO | None,
        stderr: io.BytesIO | None,
        returncode: int = 0,
    ) -> None:
        self.stdin = stdin
        self.stderr = stderr
        self.returncode = returncode
        self.killed = False
        self.waited = False

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        self.waited = True
        return self.returncode


def _patch_html_worker_env(
    monkeypatch: pytest.MonkeyPatch,
    fake_proc: _FakeWorkerProcess,
    *,
    budget_error: Exception | None = None,
    output_bytes: bytes | None = b"extracted text",
) -> list[str]:
    events: list[str] = []
    monkeypatch.setattr(extract_mod, "package_install_context", lambda: (Path.cwd(), {}))
    monkeypatch.setattr(extract_mod.subprocess, "Popen", lambda *a, **kw: fake_proc)
    monkeypatch.setattr(
        extract_mod,
        "terminate_process_tree",
        lambda proc: events.append("terminate"),
    )
    monkeypatch.setattr(
        extract_mod,
        "assign_windows_memory_job",
        lambda proc, *, process_memory_bytes: None,
    )
    monkeypatch.setattr(
        extract_mod,
        "close_windows_job",
        lambda handle: events.append("close_job"),
    )

    def fake_wait(proc: object, *, timeout_seconds: float, memory_limit_bytes: int) -> None:
        if budget_error is not None:
            raise budget_error
        events.append("wait")

    monkeypatch.setattr(extract_mod, "wait_for_process_budget", fake_wait)
    monkeypatch.setattr(extract_mod, "read_confined_bytes", lambda *a, **kw: output_bytes)
    return events


def test_extract_html_snapshot_zero_and_positive_max_chars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _extract_html_snapshot(b"<p>hello</p>", max_chars=0) == ""

    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=io.BytesIO(b""), returncode=0)
    _patch_html_worker_env(monkeypatch, proc, output_bytes=b"hello world")

    assert _extract_html_snapshot(b"<p>hello world</p>", max_chars=5) == "hello"


def test_extract_html_snapshot_missing_stderr_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=None)
    events = _patch_html_worker_env(monkeypatch, proc)

    with pytest.raises(LocalExtractionError, match="diagnostic pipe"):
        _extract_html_snapshot(b"<p>hi</p>", max_chars=None)

    assert events == ["terminate"]


def test_extract_html_snapshot_missing_stdin_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _FakeWorkerProcess(stdin=None, stderr=io.BytesIO(b""))
    events = _patch_html_worker_env(monkeypatch, proc)

    with pytest.raises(LocalExtractionError, match="control pipe"):
        _extract_html_snapshot(b"<p>hi</p>", max_chars=None)

    assert "terminate" in events


def test_extract_html_snapshot_budget_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=io.BytesIO(b""))
    events = _patch_html_worker_env(
        monkeypatch,
        proc,
        budget_error=ProcessBudgetExceeded(kind="timeout", limit=10.0, observed=10.5),
    )

    with pytest.raises(LocalExtractionError, match="timeout budget"):
        _extract_html_snapshot(b"<p>hi</p>", max_chars=None)

    assert "terminate" in events


@pytest.mark.parametrize(
    ("stderr_bytes", "expected_fragment"),
    [
        (b"worker parse crash", "worker parse crash"),
        (b"", "status 3"),
    ],
)
def test_extract_html_snapshot_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
    stderr_bytes: bytes,
    expected_fragment: str,
) -> None:
    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=io.BytesIO(stderr_bytes), returncode=3)
    _patch_html_worker_env(monkeypatch, proc)

    with pytest.raises(LocalExtractionError, match=expected_fragment):
        _extract_html_snapshot(b"<p>hi</p>", max_chars=None)


def test_extract_html_snapshot_missing_output_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=io.BytesIO(b""), returncode=0)
    _patch_html_worker_env(monkeypatch, proc, output_bytes=None)

    assert _extract_html_snapshot(b"<p>hi</p>", max_chars=None) == ""


def test_run_pdf_worker_missing_stderr_pipe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    proc = _FakeWorkerProcess(stdin=io.BytesIO(), stderr=None)
    monkeypatch.setattr(extract_mod, "package_install_context", lambda: (Path.cwd(), {}))
    monkeypatch.setattr(extract_mod.subprocess, "Popen", lambda *a, **kw: proc)

    with pytest.raises(LocalExtractionError, match="diagnostic pipe"):
        _run_pdf_worker(pdf, limit=100, max_pages=5, timeout_seconds=5.0)

    assert proc.killed
    assert proc.waited


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_chars": 0},
        {"max_events": 0},
        {"max_depth": -1},
    ],
)
def test_text_extractor_rejects_non_positive_budgets(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        _TextExtractor(**kwargs)


def test_text_extractor_limits_and_void_tags() -> None:
    event_parser = _TextExtractor(max_events=2)
    with pytest.raises(_HTMLParseLimit):
        event_parser.feed("<p>hello</p>")

    depth_parser = _TextExtractor(max_depth=2)
    with pytest.raises(_HTMLParseLimit):
        depth_parser.feed("<div><div><div>too deep</div></div></div>")

    # Fill exact max_chars on data append so the next append hits remaining <= 0.
    exact_parser = _TextExtractor(max_chars=3)
    with pytest.raises(_HTMLParseLimit):
        exact_parser.feed("<p>ab</p><p>cd</p>")
    assert exact_parser.text() == "ab"

    # Exercise void tag handling in both handle_starttag and handle_endtag.
    void_parser = _TextExtractor(max_depth=1)
    void_parser.feed("<p>Line 1<br></br><img src='x'></img>Line 2</p>")
    assert void_parser.text() == "Line 1\n\nLine 2"


def test_html_to_text_wraps_unexpected_parser_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(self: _TextExtractor, _html: str) -> None:
        raise RuntimeError("corrupted stream")

    monkeypatch.setattr(_TextExtractor, "feed", _boom)

    with pytest.raises(LocalExtractionError, match="Could not parse HTML: corrupted stream"):
        _html_to_text("<p>hello</p>")
