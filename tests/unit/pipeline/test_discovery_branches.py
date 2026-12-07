"""Branch coverage tests for distill.pipeline.discovery."""

from __future__ import annotations

import logging

import pytest

from distill.ingestors.papers.arxiv import PaperRecord
from distill.ingestors.sites.scraper import SiteSeed
from distill.ingestors.youtube.discovery import VideoInfo
from distill.llm.router import LLM_Response
from distill.pipeline import discovery
from distill.pipeline.discovery import (
    RankedDiscoverItem,
    VideoContentStats,
    discover_fetch_videos,
    discover_generate_queries,
    discover_rerank,
    display_ranked_discover,
    format_video_content_stats,
    summarize_video_content,
)


def test_format_date_covers_empty_iso_invalid_and_unrecognized() -> None:
    assert discovery._format_date("") == "Unknown"
    assert discovery._format_date("2026-06-15T14:30:00") == "Jun 15, 2026 02:30 PM"
    assert discovery._format_date("20260230") == "20260230"
    assert discovery._format_date("not-aTdate") == "not-aTdate"
    assert discovery._format_date("2026-06") == "2026-06"


def test_object_list_returns_empty_for_non_list() -> None:
    assert discovery._object_list("not-a-list") == []
    assert discovery._object_list(None) == []
    assert discovery._object_list([1, "two"]) == [1, "two"]


def test_summarize_video_content_handles_non_numeric_duration() -> None:
    video = VideoInfo(
        video_id="v-bad",
        title="Malformed Duration",
        upload_date="20260101",
        duration=0,
        url="https://youtube.com/watch?v=v-bad",
    )
    video.__dict__["duration"] = "not-an-int"

    stats = summarize_video_content([video])

    assert stats == VideoContentStats(
        total=1,
        full_videos=1,
        shorts=0,
        known_duration_seconds=0,
        unknown_duration_count=1,
    )


def test_format_video_content_stats_shorts_only_and_exact_hours() -> None:
    shorts_only = VideoContentStats(
        total=2,
        full_videos=0,
        shorts=2,
        known_duration_seconds=90,
        unknown_duration_count=0,
    )
    exact_hour = VideoContentStats(
        total=1,
        full_videos=1,
        shorts=0,
        known_duration_seconds=3600,
        unknown_duration_count=0,
    )

    assert format_video_content_stats(shorts_only) == "2 Shorts, ~2m of content"
    assert format_video_content_stats(exact_hour) == "1 video, ~1h of content"


def test_discover_generate_queries_unclosed_fence_and_non_list_fields(
    config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        discovery,
        "llm_call",
        lambda rc, workload_tag, prompt, **kwargs: LLM_Response(
            text='```json\n{"paper_queries": ["p1"], "video_queries": "not-a-list"}',
            input_tokens=5,
            output_tokens=4,
            model="grok-4.3",
        ),
    )

    paper_qs, video_qs = discover_generate_queries(
        "goal",
        config,
        None,
        paper_count=2,
        video_count=2,
        dedupe_query_strings=lambda items: items,
    )

    assert paper_qs == ["p1"]
    assert video_qs == []


def test_discover_generate_queries_returns_empty_on_unparseable_json(
    config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        discovery,
        "llm_call",
        lambda rc, workload_tag, prompt, **kwargs: LLM_Response(
            text="plain prose with no json object",
            input_tokens=5,
            output_tokens=4,
            model="grok-4.3",
        ),
    )

    with caplog.at_level(logging.WARNING, logger="distill.pipeline.discovery"):
        paper_qs, video_qs = discover_generate_queries(
            "goal",
            config,
            None,
            paper_count=2,
            video_count=2,
            dedupe_query_strings=lambda items: items,
        )

    assert paper_qs == []
    assert video_qs == []
    assert "Failed to parse discover query generation response as JSON" in caplog.text


def test_discover_fetch_videos_handles_empty_shorts_enabled_and_all_shorts_filtered() -> None:
    enrich_calls: list[list[VideoInfo]] = []

    def fake_enrich(videos: list[VideoInfo], max_videos: int | None = None) -> list[VideoInfo]:
        enrich_calls.append(list(videos))
        return videos

    empty = discover_fetch_videos(
        ["q1"],
        effective_days=14,
        candidate_cap=10,
        shorts=False,
        search_youtube_results=lambda q, days=60, limit=20, hours=None: [],
        dedupe_candidates=lambda vids: vids,
        enrich_videos=fake_enrich,
        filter_recent_candidates=lambda vids, days, hours=None: vids,
    )
    assert empty == []
    assert enrich_calls == []

    short_video = VideoInfo(
        video_id="short1",
        title="Quick clip",
        upload_date="20260101",
        duration=30,
        url="https://youtube.com/watch?v=short1",
    )
    filtered_out = discover_fetch_videos(
        ["q1"],
        effective_days=14,
        candidate_cap=10,
        shorts=False,
        search_youtube_results=lambda q, days=60, limit=20, hours=None: [short_video],
        dedupe_candidates=lambda vids: vids,
        enrich_videos=fake_enrich,
        filter_recent_candidates=lambda vids, days, hours=None: vids,
    )
    assert filtered_out == []
    assert enrich_calls == []

    kept_short = discover_fetch_videos(
        ["q1"],
        effective_days=14,
        candidate_cap=10,
        shorts=True,
        search_youtube_results=lambda q, days=60, limit=20, hours=None: [short_video],
        dedupe_candidates=lambda vids: vids,
        enrich_videos=fake_enrich,
        filter_recent_candidates=lambda vids, days, hours=None: vids,
    )
    assert [v.video_id for v in kept_short] == ["short1"]
    assert len(enrich_calls) == 1


@pytest.mark.parametrize(
    ("response_text", "expect_warning"),
    [
        ("```", False),
        ("no json here", True),
        ('{"ranked_items": []}', False),
    ],
)
def test_discover_rerank_handles_blank_invalid_and_empty_responses(
    config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    response_text: str,
    expect_warning: bool,
) -> None:
    paper = PaperRecord(paper_id="2601.00001", title="Paper One", abstract="Abstract")
    monkeypatch.setattr(
        discovery,
        "llm_call",
        lambda rc, workload_tag, prompt, **kwargs: LLM_Response(
            text=response_text,
            input_tokens=10,
            output_tokens=2,
            model="grok-4.3",
        ),
    )

    with caplog.at_level(logging.WARNING, logger="distill.pipeline.discovery"):
        ranked = discover_rerank("goal", [paper], [], [], config, None)

    assert ranked == []
    assert ("Failed to parse discover rerank response as JSON" in caplog.text) is expect_warning


def test_discover_rerank_unclosed_fence_and_skips_unknown_entries(
    config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper = PaperRecord(paper_id="2601.00002", title="Paper Two", abstract="Abstract")
    video = VideoInfo(
        video_id="vid-known",
        title="Known Video",
        upload_date="20260101",
        duration=600,
        url="https://youtube.com/watch?v=vid-known",
    )
    seed = SiteSeed(url="https://example.com/guide", topic="t", label="Guide")

    payload = (
        "```json\n"
        '{"ranked_items": ['
        '{"kind": "video", "identifier": "vid-unknown", "final_score": 0.9},'
        '{"kind": "site", "identifier": "https://missing.example/", "final_score": 0.9},'
        '{"kind": "podcast", "identifier": "pod-1", "final_score": 0.9},'
        '{"kind": "paper", "identifier": "2601.00002", "final_score": 0.85, "rationale": "fit"},'
        '{"kind": "site", "identifier": "https://example.com/guide", "final_score": 0.75}'
        "]}"
    )
    monkeypatch.setattr(
        discovery,
        "llm_call",
        lambda rc, workload_tag, prompt, **kwargs: LLM_Response(
            text=payload,
            input_tokens=12,
            output_tokens=15,
            model="grok-4.3",
        ),
    )

    ranked = discover_rerank("goal", [paper], [video], [seed], config, None)

    assert [(item.kind, item.identifier) for item in ranked] == [
        ("paper", "2601.00002"),
        ("site", "https://example.com/guide"),
    ]


def test_display_ranked_discover_narrow_omits_blank_meta_and_rationale() -> None:
    item = RankedDiscoverItem(
        kind="paper",
        identifier="2601.00003",
        title="Minimal Entry",
        subtitle="",
        date="-",
        final_score=0.8,
        goal_fit=0.8,
        depth_score=0.7,
        complementarity_score=0.6,
        rationale="",
    )

    with discovery.console.capture() as capture:
        display_ranked_discover([item], title="Narrow Plan", console_width=80)

    output = capture.get()
    assert "Narrow Plan" in output
    assert "Minimal Entry" in output
    assert "(0.80)" in output
