"""Branch-coverage unit tests for distill.ingestors.youtube.browser_search."""

from __future__ import annotations

import contextlib
import io
import json
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from distill.ingestors.net import NetworkError
from distill.ingestors.youtube import browser_search as bs
from distill.ingestors.youtube.browser_search import (
    _duration_to_seconds,
    _extract_owner_url,
    _extract_text,
    _fetch_search_html,
    _fetch_with_playwright,
    _fetch_with_urllib,
    _first_text,
    _is_search_url,
    _join_run_texts,
    _published_to_datetime,
    _relative_to_datetime,
    parse_search_results_html,
    search_youtube_results,
)
from distill.ingestors.youtube.discovery import VideoInfo


def _video(
    video_id: str,
    *,
    published_at: str = "",
    upload_date: str = "",
) -> VideoInfo:
    return VideoInfo(
        video_id=video_id,
        title=f"Video {video_id}",
        upload_date=upload_date,
        duration=120,
        url=f"https://www.youtube.com/watch?v={video_id}",
        published_at=published_at,
    )


def test_search_youtube_results_handles_empty_html_duplicates_and_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bs, "_fetch_search_html", lambda _url: "")
    assert search_youtube_results("agents") == []

    now_iso = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    candidates = [
        _video("abc12345678", published_at=now_iso),
        _video("abc12345678", published_at=now_iso),
        _video("def12345678", published_at=now_iso),
        _video("ghi12345678", published_at=now_iso),
    ]
    monkeypatch.setattr(bs, "_fetch_search_html", lambda _url: "<html>ok</html>")
    monkeypatch.setattr(bs, "parse_search_results_html", lambda _html: candidates)

    results = search_youtube_results("agents", days=7, limit=2)

    assert [v.video_id for v in results] == ["abc12345678", "def12345678"]


def test_parse_search_results_html_enforces_node_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bs, "_MAX_INITIAL_DATA_NODES", 4)
    payload = {"a": [1, 2, 3, 4, 5]}
    html = f"<script>var ytInitialData = {json.dumps(payload)};</script>"

    assert parse_search_results_html(html) == []


def test_published_to_datetime_falls_back_to_upload_date_on_invalid_iso() -> None:
    video = _video("abc12345678", published_at="not-an-iso-timestamp", upload_date="20260615")

    parsed = _published_to_datetime(video)

    assert parsed == datetime(2026, 6, 15, tzinfo=UTC)


def test_fetch_search_html_degrades_to_empty_on_urllib_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bs, "_fetch_with_playwright", lambda _url: "")

    def _fail_urllib(_url: str) -> str:
        raise NetworkError("unreachable", url=_url)

    monkeypatch.setattr(bs, "_fetch_with_urllib", _fail_urllib)

    assert _fetch_search_html("https://www.youtube.com/results?search_query=ai") == ""


def test_fetch_with_playwright_rejects_multibyte_html_exceeding_byte_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 6 two-byte UTF-8 characters: char length (6) <= cap (10), byte length (12) > cap (10).
    multibyte_html = "\u00e9" * 6

    class _Page:
        url = "https://www.youtube.com/results?search_query=ai"

        def goto(self, *args: object, **kwargs: object) -> None:
            return None

        def wait_for_timeout(self, _ms: int) -> None:
            return None

        def evaluate(self, _expr: str) -> int:
            return len(multibyte_html)

        def content(self) -> str:
            return multibyte_html

    context = SimpleNamespace(
        route=lambda _pattern, _handler: None,
        new_page=lambda: _Page(),
        close=lambda: None,
    )
    browser = SimpleNamespace(new_context=lambda **_kw: context, close=lambda: None)
    chromium = SimpleNamespace(launch=lambda **_kw: browser, executable_path=sys.executable)
    playwright = SimpleNamespace(chromium=chromium)

    monkeypatch.setattr(bs, "_MAX_SEARCH_HTML_BYTES", 10)
    monkeypatch.setattr("distill.process_security.unsafe_package_overrides", lambda: [])
    monkeypatch.setattr(
        "distill.ingestors.sites.system_browser.chromium_launch_kwargs",
        lambda *, bundled_executable: {},
    )
    monkeypatch.setitem(
        sys.modules,
        "playwright.sync_api",
        SimpleNamespace(sync_playwright=lambda: contextlib.nullcontext(playwright)),
    )
    monkeypatch.setattr(
        bs,
        "PinnedBrowserProxy",
        lambda: contextlib.nullcontext("http://127.0.0.1:43123"),
    )

    assert _fetch_with_playwright("https://www.youtube.com/results?search_query=ai") == ""


def test_fetch_with_urllib_raises_network_error_when_body_exceeds_byte_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._buf = io.BytesIO(payload)

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
            return None

    monkeypatch.setattr(bs, "_MAX_SEARCH_HTML_BYTES", 8)
    monkeypatch.setattr(bs, "safe_urlopen", lambda _req: _FakeResp(b"0123456789"))

    with pytest.raises(NetworkError, match="byte cap"):
        _fetch_with_urllib("https://www.youtube.com/results?search_query=ai")


def test_is_search_url_rejects_malformed_port() -> None:
    assert not _is_search_url("https://www.youtube.com:notaport/results?search_query=ai")


def test_text_extraction_bounds_empty_items_nested_lists_and_run_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # List with empty element skipped and node budget stopping iteration.
    monkeypatch.setattr(bs, "_MAX_TEXT_NODES", 3)
    assert (
        _extract_text(
            [{}, {"simpleText": "alpha"}, {"simpleText": "beta"}, {"simpleText": "gamma"}]
        )
        == "alpha beta"
    )

    # _first_text stops when visited nodes exceed _MAX_TEXT_NODES.
    assert _first_text({"a": {"b": {"c": {"d": {"simpleText": "too deep"}}}}}) == ""

    # _first_text descends into nested lists inside a dict.
    monkeypatch.setattr(bs, "_MAX_TEXT_NODES", 20)
    assert _first_text({"wrapper": [[{"simpleText": "found"}]]}) == "found"

    # _join_run_texts stops once remaining characters reach zero.
    monkeypatch.setattr(bs, "_MAX_TEXT_CHARS", 5)
    assert _join_run_texts([{"text": "12345"}, {"text": "67890"}]) == "12345"


def test_extract_owner_url_skips_non_dict_browse_endpoint() -> None:
    renderer = {
        "ownerText": {
            "runs": [
                {
                    "navigationEndpoint": {
                        "browseEndpoint": "not-a-dict",
                    }
                }
            ]
        },
        "longBylineText": {
            "runs": [
                {
                    "navigationEndpoint": {
                        "browseEndpoint": {
                            "canonicalBaseUrl": "/@ExampleChannel",
                        }
                    }
                }
            ]
        },
    }

    assert _extract_owner_url(renderer) == "https://www.youtube.com/@ExampleChannel"


def test_relative_to_datetime_rejects_overlong_digit_count_and_duration_rejects_four_parts() -> (
    None
):
    # 101 digits fits inside _MAX_NUMERIC_LABEL_CHARS (128) but exceeds MAX_ASCII_UINT_DIGITS (100).
    assert _relative_to_datetime("9" * 101 + " days ago") is None
    assert _duration_to_seconds("1:02:03:04") == 0
