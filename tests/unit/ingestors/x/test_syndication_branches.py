"""Branch coverage tests for distill.ingestors.x.syndication."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest

from distill.ingestors.x import syndication
from distill.ingestors.x.syndication import (
    _MAX_CARD_BINDINGS,
    _MAX_SYNDICATION_BYTES,
    _binding_string,
    _card_preview,
    _record_from_payload,
    _syndication_token,
    fetch_tweet,
    parse_tweet_url,
)


class _FakeStreamResponse:
    def __init__(self, *, headers: dict[str, str], chunks: list[bytes] | None = None) -> None:
        self.headers = headers
        self._chunks = chunks or []
        self.iter_called = False

    def __enter__(self) -> _FakeStreamResponse:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> bool:
        return False

    def raise_for_status(self) -> None:
        return None

    def iter_raw(self, chunk_size: int = 65536) -> Iterator[bytes]:
        self.iter_called = True
        yield from self._chunks


class _FakeHttpClient:
    def __init__(self, response: _FakeStreamResponse) -> None:
        self._response = response

    def __enter__(self) -> _FakeHttpClient:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> bool:
        return False

    def stream(self, method: str, url: str, **kwargs: Any) -> _FakeStreamResponse:
        assert method == "GET"
        return self._response


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com:badport/user/status/123",
        "https://[::1/user/status/123",
    ],
)
def test_parse_tweet_url_returns_none_on_value_error(url: str) -> None:
    assert parse_tweet_url(url) is None


@pytest.mark.parametrize("bad_id", ["", "0", "abc", "-1", str(1 << 64)])
def test_syndication_token_rejects_invalid_tweet_id(bad_id: str) -> None:
    with pytest.raises(ValueError, match="positive uint64"):
        _syndication_token(bad_id)


def test_fetch_tweet_rejects_declared_content_length_over_cap() -> None:
    response = _FakeStreamResponse(
        headers={"Content-Length": str(_MAX_SYNDICATION_BYTES + 1)},
        chunks=[b"{}"],
    )
    with (
        patch.object(syndication.httpx, "Client", return_value=_FakeHttpClient(response)),
        pytest.raises(ValueError, match="exceeds"),
    ):
        fetch_tweet("12345")
    assert response.iter_called is False


@pytest.mark.parametrize(
    "value",
    [
        {"value": 42},
        {"value": {"string_value": 123}},
        {"value": {}},
    ],
)
def test_binding_string_returns_empty_for_non_string_nested_values(value: object) -> None:
    assert _binding_string(value) == ""


def test_card_preview_rejects_list_bindings_over_limit() -> None:
    bindings = [{"key": "title", "value": "x"} for _ in range(_MAX_CARD_BINDINGS + 1)]
    with pytest.raises(ValueError, match="too many binding values"):
        _card_preview({"card": {"binding_values": bindings}})


def test_card_preview_ignores_unrecognized_binding_keys() -> None:
    preview = _card_preview(
        {
            "card": {
                "binding_values": {
                    "unknown_field": {"string_value": "ignored value"},
                    "title": {"string_value": "Real Title"},
                }
            }
        }
    )
    assert preview == {
        "title": "Real Title",
        "description": "",
        "domain": "",
        "url": "",
    }


def test_record_from_payload_marks_partial_when_note_result_is_not_dict() -> None:
    record = _record_from_payload(
        "12345",
        {
            "text": "Short tweet text",
            "note_tweet": {"note_tweet_results": {"result": "malformed"}},
        },
    )
    assert record.note_text == ""
    assert record.capture_status == "partial"
    assert "long-form note" in record.capture_warning


def test_record_from_payload_handles_empty_quoted_tweet_dict_with_and_without_top_level_id() -> (
    None
):
    with_id = _record_from_payload(
        "12345",
        {"text": "Quoting", "quoted_tweet": {}, "quoted_tweet_id_str": "98765"},
    )
    assert with_id.quoted_tweet_status == "partial"
    assert with_id.quoted_tweet_id == "98765"
    assert with_id.quoted_tweet_url == "https://x.com/i/status/98765"

    without_id = _record_from_payload(
        "12345",
        {"text": "Quoting", "quoted_tweet": {}},
    )
    assert without_id.quoted_tweet_status == "none"
    assert without_id.quoted_tweet_id == ""


def test_record_from_payload_treats_quoted_dict_without_resolvable_id_as_none() -> None:
    record = _record_from_payload(
        "12345",
        {
            "text": "Quoting",
            "quoted_tweet": {
                "text": "Orphan text",
                "url": "https://example.com/not-a-tweet",
            },
        },
    )
    assert record.quoted_tweet_status == "none"
    assert record.quoted_tweet_id == ""


def test_record_from_payload_accepts_integer_quoted_id_and_skips_bool() -> None:
    record = _record_from_payload(
        "12345",
        {
            "text": "Quoting",
            "quoted_tweet_id_str": True,
            "quoted_tweet_id": 54321,
        },
    )
    assert record.quoted_tweet_status == "partial"
    assert record.quoted_tweet_id == "54321"
    assert record.quoted_tweet_url == "https://x.com/i/status/54321"


def test_record_from_payload_skips_non_dict_video_variants() -> None:
    mp4_url = "https://video.twimg.com/ext_tw_video/1/pu/vid/720x1280/clip.mp4"
    record = _record_from_payload(
        "12345",
        {
            "text": "Has video",
            "video": {
                "durationMs": 5000,
                "variants": [
                    "not-a-dict",
                    None,
                    123,
                    {"src": mp4_url, "bitrate": 832000},
                ],
            },
        },
    )
    assert record.video_url == mp4_url
    assert record.video_duration_ms == 5000


def test_record_from_payload_rejects_invalid_tweet_id() -> None:
    with pytest.raises(ValueError, match="positive uint64"):
        _record_from_payload("not-a-tweet-id", {"text": "hello"})
