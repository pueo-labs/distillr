"""Branch-coverage unit tests for distill.ingestors.sites.scraper."""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from distill.ingestors.sites import scraper as scraper_mod
from distill.ingestors.sites.capture import CaptureFailure
from distill.ingestors.sites.records import SitePage, SiteSeed
from distill.ingestors.sites.scraper import (
    BROWSER_WORKER_SCHEMA_VERSION,
    SiteCrawlResult,
    _bounded_payload_strings,
    _read_browser_worker_result,
    _run_browser_worker,
    _site_page_from_worker,
    _worker_string,
    _worker_strings,
    crawl_site_in_browser_worker,
    crawl_site_with_receipts,
)


def _seed(
    url: str = "https://example.com/docs", *, max_depth: int = 0, max_pages: int = 1
) -> SiteSeed:
    return SiteSeed(
        url=url,
        topic="agents",
        site_name="example.com",
        max_depth=max_depth,
        max_pages=max_pages,
    )


def test_crawl_site_with_receipts_uses_browser_worker_when_browser_can_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = SiteCrawlResult(
        pages=[
            SitePage(
                url="https://example.com/docs",
                title="Docs",
                site_name="example.com",
                page_type="doc",
                text="Body text",
            )
        ]
    )
    monkeypatch.setattr(scraper_mod, "_seed_is_crawlable", lambda _seed: True)
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.browser_can_launch",
        lambda: True,
    )
    called: list[SiteSeed] = []

    def fake_worker(seed: SiteSeed) -> SiteCrawlResult:
        called.append(seed)
        return expected

    monkeypatch.setattr(scraper_mod, "_run_browser_worker", fake_worker)

    seed = _seed(max_depth=0, max_pages=1)
    result = crawl_site_with_receipts(seed)

    assert result == expected
    assert called == [seed]


def test_worker_string_and_worker_strings_validation() -> None:
    assert _worker_string({"title": "ok"}, "title", 10) == "ok"
    with pytest.raises(ValueError, match="invalid title"):
        _worker_string({"title": 123}, "title", 10)
    with pytest.raises(ValueError, match="invalid title"):
        _worker_string({"title": "toolong"}, "title", 3)

    assert _worker_strings(
        {"authors": ["Alice", "Bob"]}, "authors", maximum_items=2, maximum_chars=10
    ) == [
        "Alice",
        "Bob",
    ]
    with pytest.raises(ValueError, match="invalid authors"):
        _worker_strings({"authors": "not-a-list"}, "authors", maximum_items=2, maximum_chars=10)
    with pytest.raises(ValueError, match="invalid authors"):
        _worker_strings({"authors": ["a", "b", "c"]}, "authors", maximum_items=2, maximum_chars=10)
    with pytest.raises(ValueError, match="invalid authors"):
        _worker_strings({"authors": [42]}, "authors", maximum_items=2, maximum_chars=10)
    with pytest.raises(ValueError, match="invalid authors"):
        _worker_strings({"authors": ["too-long"]}, "authors", maximum_items=2, maximum_chars=3)


def test_site_page_from_worker_validates_fields_and_accepts_populated_lists() -> None:
    with pytest.raises(ValueError, match="malformed page"):
        _site_page_from_worker(["not", "a", "dict"])

    with pytest.raises(ValueError, match="invalid has_video"):
        _site_page_from_worker({"has_video": "yes"})

    for bad_depth in (True, -1, 5, "1"):
        with pytest.raises(ValueError, match="invalid depth"):
            _site_page_from_worker({"depth": bad_depth})

    with pytest.raises(ValueError, match="invalid truncation reasons"):
        _site_page_from_worker({"truncation_reasons": ["unknown_reason"]})

    page = _site_page_from_worker(
        {
            "url": "https://example.com/docs",
            "title": "Docs",
            "site_name": "example.com",
            "page_type": "doc",
            "text": "Content",
            "authors": ["Alice"],
            "tags": ["agents"],
            "links": ["https://example.com/next"],
            "truncation_reasons": ["body_text"],
            "has_video": False,
            "depth": 1,
        }
    )
    assert page.authors == ["Alice"]
    assert page.truncation_reasons == ["body_text"]


def test_read_browser_worker_result_rejects_missing_invalid_json_and_bad_schema(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="missing or unsafe"):
        _read_browser_worker_result(missing, tmp_path, max_pages=2)

    bad_utf8 = tmp_path / "bad.json"
    bad_utf8.write_bytes(b"\xff\xfe{")
    with pytest.raises(ValueError, match="not valid JSON"):
        _read_browser_worker_result(bad_utf8, tmp_path, max_pages=2)

    wrong_version = tmp_path / "wrong_version.json"
    wrong_version.write_text(
        json.dumps({"schema_version": 999, "pages": [], "failures": []}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="invalid schema"):
        _read_browser_worker_result(wrong_version, tmp_path, max_pages=2)

    too_many_pages = tmp_path / "too_many.json"
    too_many_pages.write_text(
        json.dumps(
            {
                "schema_version": BROWSER_WORKER_SCHEMA_VERSION,
                "pages": [{}, {}],
                "failures": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid schema"):
        _read_browser_worker_result(too_many_pages, tmp_path, max_pages=1)

    bad_failures = tmp_path / "bad_failures.json"
    bad_failures.write_text(
        json.dumps(
            {
                "schema_version": BROWSER_WORKER_SCHEMA_VERSION,
                "pages": [],
                "failures": "nope",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid schema"):
        _read_browser_worker_result(bad_failures, tmp_path, max_pages=1)


class _FakeProcess:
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
        self.pid = 4242


def _patch_worker_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    fake_proc: _FakeProcess,
    *,
    drain_error: Exception | None = None,
) -> list[str]:
    events: list[str] = []
    monkeypatch.setattr(scraper_mod, "package_install_context", lambda: (Path.cwd(), {}))
    monkeypatch.setattr(scraper_mod.subprocess, "Popen", lambda *a, **kw: fake_proc)
    monkeypatch.setattr(
        scraper_mod,
        "terminate_isolated_process_tree",
        lambda proc: events.append("terminate"),
    )
    monkeypatch.setattr(
        scraper_mod,
        "assign_windows_memory_job",
        lambda proc, *, job_memory_bytes: None,
    )
    monkeypatch.setattr(
        scraper_mod,
        "close_windows_job",
        lambda handle: events.append("close_job"),
    )
    monkeypatch.setattr(
        scraper_mod,
        "wait_for_process_budget",
        lambda proc, *, timeout_seconds, memory_limit_bytes: events.append("wait"),
    )
    if drain_error is not None:

        def _fail_drain(*_a: object, **_kw: object) -> object:
            raise drain_error

        monkeypatch.setattr(scraper_mod, "start_bounded_pipe_drain", _fail_drain)
    return events


def test_run_browser_worker_missing_stderr_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _FakeProcess(stdin=io.BytesIO(), stderr=None)
    events = _patch_worker_lifecycle(monkeypatch, proc)

    result = _run_browser_worker(_seed())

    assert result.pages == []
    assert len(result.failures) == 1
    assert result.failures[0].outcome == "worker-failed"
    assert "diagnostic pipe" in result.failures[0].detail
    assert events == ["terminate"]


def test_run_browser_worker_missing_stdin_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _FakeProcess(stdin=None, stderr=io.BytesIO(b""))
    events = _patch_worker_lifecycle(monkeypatch, proc)

    result = _run_browser_worker(_seed())

    assert result.pages == []
    assert len(result.failures) == 1
    assert result.failures[0].outcome == "budget-exhausted"
    assert "control pipe" in result.failures[0].detail
    assert "terminate" in events


def test_run_browser_worker_drain_setup_failure_skips_thread_join(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _FakeProcess(stdin=io.BytesIO(), stderr=io.BytesIO(b""))
    _patch_worker_lifecycle(monkeypatch, proc, drain_error=RuntimeError("thread start failed"))

    result = _run_browser_worker(_seed())

    assert len(result.failures) == 1
    assert result.failures[0].outcome == "budget-exhausted"
    assert "thread start failed" in result.failures[0].detail


@pytest.mark.parametrize(
    ("stderr_bytes", "expected_substring"),
    [
        (b"chromium crashed cleanly", "chromium crashed cleanly"),
        (b"", "exited with code 7"),
    ],
)
def test_run_browser_worker_nonzero_exit_with_and_without_stderr(
    monkeypatch: pytest.MonkeyPatch,
    stderr_bytes: bytes,
    expected_substring: str,
) -> None:
    proc = _FakeProcess(stdin=io.BytesIO(), stderr=io.BytesIO(stderr_bytes), returncode=7)
    _patch_worker_lifecycle(monkeypatch, proc)

    result = _run_browser_worker(_seed())

    assert result.pages == []
    assert len(result.failures) == 1
    assert result.failures[0].outcome == "worker-failed"
    assert expected_substring in result.failures[0].detail


def test_run_browser_worker_invalid_output_file_returns_worker_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _FakeProcess(stdin=io.BytesIO(), stderr=io.BytesIO(b""), returncode=0)
    _patch_worker_lifecycle(monkeypatch, proc)

    result = _run_browser_worker(_seed())

    assert result.pages == []
    assert len(result.failures) == 1
    assert result.failures[0].outcome == "worker-failed"
    assert "missing or unsafe" in result.failures[0].detail


def test_crawl_site_in_browser_worker_uncrawlable_seed_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scraper_mod, "_seed_is_crawlable", lambda _seed: False)

    result = crawl_site_in_browser_worker(_seed("http://example.com/docs"))

    assert result.pages == []
    assert result.failures == []


def test_crawl_site_in_browser_worker_dedupes_queued_urls_caps_failures_and_handles_none_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page_obj = SimpleNamespace(set_default_timeout=lambda _t: None, close=lambda: None)
    context_obj = SimpleNamespace(
        route=lambda _pattern, _handler: None,
        new_page=lambda: page_obj,
        close=lambda: None,
    )
    browser_obj = SimpleNamespace(new_context=lambda **_kw: context_obj, close=lambda: None)
    playwright_obj = SimpleNamespace(
        chromium=SimpleNamespace(
            launch=lambda **_kw: browser_obj,
            executable_path=sys.executable,
        )
    )
    monkeypatch.delenv("DISTILL_BROWSER_EXECUTABLE", raising=False)
    monkeypatch.setitem(
        sys.modules,
        "playwright.sync_api",
        SimpleNamespace(sync_playwright=lambda: contextlib.nullcontext(playwright_obj)),
    )
    monkeypatch.setattr(
        scraper_mod,
        "PinnedBrowserProxy",
        lambda: contextlib.nullcontext("http://127.0.0.1:43123"),
    )
    monkeypatch.setattr(
        "distill.ingestors.net.is_public_web_url",
        lambda url: url.startswith("https://example.com"),
    )
    monkeypatch.setattr(
        "distill.ingestors.sites._site_urls.is_public_web_url",
        lambda url: url.startswith("https://example.com"),
    )
    monkeypatch.setattr(scraper_mod, "_MAX_WORKER_FAILURES", 1)

    visited_order: list[str] = []

    def fake_visit(
        _context: object,
        url: str,
        *,
        seed: SiteSeed,
        root_host: str,
        source_url: str,
        depth: int,
    ) -> tuple[SitePage | None, CaptureFailure | None]:
        visited_order.append(url)
        if url == "https://example.com/docs":
            return (
                SitePage(
                    url=url,
                    final_url=url,
                    title="Root",
                    site_name="example.com",
                    page_type="doc",
                    text="Root body",
                    links=[
                        "https://example.com/docs/a",
                        "https://example.com/docs/b",
                        "https://example.com/docs/silent",
                        "https://example.com/docs/fail1",
                        "https://example.com/docs/fail2",
                    ],
                ),
                None,
            )
        if url == "https://example.com/docs/a":
            return (
                SitePage(
                    url=url,
                    final_url=url,
                    title="Page A",
                    site_name="example.com",
                    page_type="doc",
                    text="A body",
                    links=["https://example.com/docs/b"],
                ),
                None,
            )
        if url == "https://example.com/docs/b":
            return (
                SitePage(
                    url=url,
                    final_url=url,
                    title="Page B",
                    site_name="example.com",
                    page_type="doc",
                    text="B body",
                ),
                None,
            )
        if url == "https://example.com/docs/silent":
            return None, None
        return None, CaptureFailure(url=url, outcome="empty", detail="no text", depth=depth)

    monkeypatch.setattr(scraper_mod, "_visit_crawl_url", fake_visit)

    result = crawl_site_in_browser_worker(
        _seed("https://example.com/docs", max_depth=2, max_pages=10)
    )

    assert [p.url for p in result.pages] == [
        "https://example.com/docs",
        "https://example.com/docs/a",
        "https://example.com/docs/b",
    ]
    # /docs/b was queued twice (from root and from /docs/a) but visited only once.
    assert visited_order.count("https://example.com/docs/b") == 1
    # Two failures occurred (/docs/fail1 and /docs/fail2), capped to _MAX_WORKER_FAILURES=1.
    assert len(result.failures) == 1
    assert result.failures[0].url == "https://example.com/docs/fail1"


def test_bounded_payload_strings_skips_non_strings_and_truncates_long_items() -> None:
    reasons: set[str] = set()
    values = _bounded_payload_strings(
        {"tags": ["ok", 123, "abcdef"]},
        "tags",
        maximum_items=5,
        maximum_chars=4,
        truncation_reasons=reasons,
        reason="tags",
    )

    assert values == ["ok", "abcd"]
    assert reasons == {"tags"}
