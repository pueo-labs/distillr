"""Branch coverage tests for distill.pipeline.profile_preview."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from distill.ingestors.podcasts.feed import PodcastEpisode
from distill.pipeline import profile_preview as preview_mod
from distill.pipeline.profile_preview import (
    ProfilePreviewCandidate,
    _dedupe_and_order,
    _dynamic_sort_key,
    _feed_episode_candidate,
    _fresh_candidates,
    _parse_datetime,
    _parse_youtube_atom,
    _remove_oldest_selected,
    _validated_dynamic_url,
    command_shell_label,
    command_text,
)


def _candidate(
    *,
    identity: str,
    published_at: str,
    order: int = 0,
    kind: str = "feed_item",
) -> ProfilePreviewCandidate:
    return ProfilePreviewCandidate(
        kind=kind,
        title=f"Item {identity}",
        url=f"https://example.com/{identity}",
        source="https://example.com/feed.xml",
        source_label="Example",
        command=["distill", "site", f"https://example.com/{identity}"],
        published_at=published_at,
        identity=identity,
        order=order,
    )


def test_command_text_empty_argv_returns_empty_string() -> None:
    assert command_text([]) == ""


def test_command_shell_label_for_windows_and_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preview_mod, "_is_windows", lambda: True)
    assert command_shell_label() == "PowerShell"

    monkeypatch.setattr(preview_mod, "_is_windows", lambda: False)
    assert command_shell_label() == "POSIX shell"


def test_feed_episode_candidate_returns_none_when_all_urls_invalid() -> None:
    episode = PodcastEpisode(
        title="Valid Title",
        guid="g1",
        published="2026-05-01T12:00:00Z",
        audio_url="http://insecure.example.com/audio.mp3",
        audio_type="audio/mpeg",
        duration_s=60,
        description="",
        link="javascript:alert(1)",
    )
    assert (
        _feed_episode_candidate(
            episode,
            feed_url="http://insecure.example.com/feed.xml",
            source_label="Feed",
            topic="ai",
            cost_mode="auto",
            order=0,
        )
        is None
    )


def test_parse_youtube_atom_rejects_overlong_element_text() -> None:
    overlong_title = "A" * 1001
    xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
        "<entry>"
        "<yt:videoId>dQw4w9WgXcQ</yt:videoId>"
        f"<title>{overlong_title}</title>"
        "<published>2026-05-01T12:00:00Z</published>"
        "</entry>"
        "</feed>"
    )
    with pytest.raises(RuntimeError, match="not parseable XML"):
        _parse_youtube_atom(xml)


@pytest.mark.parametrize(
    "url",
    [
        " https://example.com/padded ",
        "https://example.com/bell\x07path",
        "https://example.com:badport/a",
        "https://[::1/broken",
        "http://example.com/not-https",
        "https:///missing-host",
        "https://user@example.com/with-user",
        "https://user:pass@example.com/with-pass",
        "https://example.com:0/zero-port",
    ],
)
def test_validated_dynamic_url_rejects_malformed_or_unsafe_urls(url: str) -> None:
    assert _validated_dynamic_url(url) == ""


def test_dedupe_and_order_skips_duplicate_identities() -> None:
    first = _candidate(identity="dup:1", published_at="2026-05-01T12:00:00Z", order=0)
    second = _candidate(identity="dup:1", published_at="2026-05-01T11:00:00Z", order=1)
    ordered = _dedupe_and_order([first, second], fresh_item_limit=5)
    assert len(ordered) == 1
    assert ordered[0].published_at == "2026-05-01T12:00:00Z"


def test_fresh_candidates_skips_lower_priority_duplicate_and_compacts_heap() -> None:
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=7)
    ceiling = now + timedelta(minutes=5)

    t1 = (now - timedelta(hours=4)).isoformat()
    t2 = (now - timedelta(hours=3)).isoformat()
    t3 = (now - timedelta(hours=2)).isoformat()
    t4 = (now - timedelta(hours=1)).isoformat()

    # Duplicate key with lower priority is skipped; repeated strictly-newer updates
    # grow the heap past item_cap * 2 (3 > 2 when item_cap=1) and trigger compaction.
    items = [
        _candidate(identity="same", published_at=t2, order=0),
        _candidate(identity="same", published_at=t1, order=1),  # lower priority -> skipped
        _candidate(identity="same", published_at=t3, order=2),
        _candidate(identity="same", published_at=t4, order=3),  # triggers heap compaction
    ]
    selected = _fresh_candidates(items, cutoff=cutoff, freshness_ceiling=ceiling, item_cap=1)
    assert len(selected) == 1
    assert selected[0].published_at == t4


def test_remove_oldest_selected_skips_stale_entries_and_handles_empty_heap() -> None:
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    cutoff = now - timedelta(days=7)
    ceiling = now + timedelta(minutes=5)

    t1 = (now - timedelta(hours=3)).isoformat()
    t2 = (now - timedelta(hours=2)).isoformat()
    t3 = (now - timedelta(hours=1)).isoformat()

    # Update key "a" from t1 -> t2 (leaving stale t1 in heap), then insert newer "b" at t3
    # with item_cap=1 so _remove_oldest_selected must pop stale (t1, "a") before evicting (t2, "a").
    items = [
        _candidate(identity="a", published_at=t1, order=0),
        _candidate(identity="a", published_at=t2, order=1),
        _candidate(identity="b", published_at=t3, order=2),
    ]
    selected = _fresh_candidates(items, cutoff=cutoff, freshness_ceiling=ceiling, item_cap=1)
    assert [c.identity for c in selected] == ["b"]

    # Defensive check: empty heap exits cleanly without error.
    selected_map: dict[str, tuple[datetime, int, ProfilePreviewCandidate]] = {}
    _remove_oldest_selected([], selected_map)
    assert selected_map == {}


def test_parse_datetime_and_dynamic_sort_key_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _parse_datetime("   ") is None

    undated = _candidate(identity="u1", published_at="", order=7)
    assert _dynamic_sort_key(undated) == (1, 0.0, 7)

    class _ExplodingDatetime:
        def timestamp(self) -> float:
            raise OverflowError("out of range")

    monkeypatch.setattr(preview_mod, "_parse_datetime", lambda _raw: _ExplodingDatetime())
    overflow_cand = _candidate(identity="u2", published_at="2026-05-01T00:00:00Z", order=3)
    assert _dynamic_sort_key(overflow_cand) == (1, 0.0, 3)
