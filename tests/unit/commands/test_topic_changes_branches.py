"""Branch and boundary tests for distill.commands._topic_changes."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from distill.commands import _topic_changes as tc
from distill.config import DistillConfig
from distill.library import Library
from distill.library.paths import artifact_path


def _set_mtime(path: Path, dt: datetime) -> None:
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


def _empty_details(topic: str = "ai") -> Any:
    now = datetime.now().replace(microsecond=0)
    return {
        "topic": topic,
        "baseline": now - timedelta(days=1),
        "effective_baseline": now - timedelta(days=1),
        "generated_at": now,
        "last_change": None,
        "summary": "quiet",
        "new_videos": [],
        "new_pages": [],
        "new_papers": [],
        "refreshed_outputs": [],
    }


def test_count_value_and_output_path_helpers(config: DistillConfig) -> None:
    assert tc._count_value("not-an-int") == 0
    assert tc._count_value(float("inf")) == 0
    assert tc._count_value(object()) == 0
    assert tc._count_value("5") == 5

    trends_path = tc.topic_trends_output_path(config, "ai")
    alerts_path = tc.watch_alerts_output_path(config)
    assert trends_path.parent == config.topic_dir("ai")
    assert alerts_path.parent == config.library_dir


def test_formatters_and_limited_section_cover_truncation_and_optional_fields(
    config: DistillConfig,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, 0)
    sample_path = config.topic_dir("ai") / "item.md"

    lines: list[str] = []
    tc._append_limited_section(lines, "Items", ["- one", "- two"], total_count=5, limit=2)
    assert "- ...and 3 more" in lines

    page_no_url = tc._format_page_change(
        config,
        cast(
            Any,
            {
                "site": "docs.example",
                "title": "Guide",
                "url": "",
                "changed_at": now,
                "path": sample_path,
            },
        ),
    )
    assert "URL:" not in page_no_url
    assert "docs.example" in page_no_url

    paper_with_id = tc._format_paper_change(
        config,
        cast(
            Any,
            {
                "title": "Paper A",
                "paper_id": "2604.00001",
                "changed_at": now,
                "path": sample_path,
            },
        ),
    )
    paper_without_id = tc._format_paper_change(
        config,
        cast(
            Any,
            {
                "title": "Paper B",
                "paper_id": "",
                "changed_at": now,
                "path": sample_path,
            },
        ),
    )
    assert "(`2604.00001`)" in paper_with_id
    assert "(`" not in paper_without_id

    refreshed = tc._format_refreshed_output(
        config,
        cast(
            Any,
            {
                "label": "topic synthesis",
                "changed_at": now,
                "path": sample_path,
            },
        ),
    )
    assert "topic synthesis" in refreshed


def test_collect_topic_change_details_covers_videos_sites_papers_outputs_and_filters(
    config: DistillConfig,
) -> None:
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@MissingDir", "MissingDir")
    lib.add_channel("ai", "https://www.youtube.com/@ActiveCh", "ActiveCh")
    lib.add_channel("ai", "https://www.youtube.com/@StaleCh", "StaleCh")

    baseline = datetime.now().replace(microsecond=0) - timedelta(hours=4)
    fresh = baseline + timedelta(hours=2)
    stale = baseline - timedelta(hours=2)

    # Channel 1: remove videos dir entirely -> hits videos_dir.exists() False
    shutil.rmtree(config.channel_dir("ai", "MissingDir") / "videos")

    # Channel 2: stray file, empty subdir, stale video, fresh video, fresh channel synthesis
    active_videos = config.videos_dir("ai", "ActiveCh")
    active_videos.mkdir(parents=True, exist_ok=True)
    (active_videos / "stray.txt").write_text("ignore", encoding="utf-8")
    (active_videos / "no-insights").mkdir()

    stale_vid = active_videos / "v_stale"
    stale_vid.mkdir()
    stale_insight = artifact_path(stale_vid, "insights")
    stale_insight.write_text("# stale", encoding="utf-8")
    _set_mtime(stale_insight, stale)

    fresh_vid = active_videos / "v_fresh"
    fresh_vid.mkdir()
    (fresh_vid / "metadata.json").write_text(
        json.dumps({"title": "Fresh Video", "upload_date": "20260615"}),
        encoding="utf-8",
    )
    fresh_insight = artifact_path(fresh_vid, "insights")
    fresh_insight.write_text("# fresh", encoding="utf-8")
    _set_mtime(fresh_insight, fresh)

    active_synth = artifact_path(
        config.channel_dir("ai", "ActiveCh"), "synthesis", identity="ai_ActiveCh"
    )
    active_synth.write_text("# synth", encoding="utf-8")
    _set_mtime(active_synth, fresh)

    # Channel 3: stale channel synthesis -> exists() True, mtime <= baseline
    stale_synth = artifact_path(
        config.channel_dir("ai", "StaleCh"), "synthesis", identity="ai_StaleCh"
    )
    stale_synth.write_text("# stale synth", encoding="utf-8")
    _set_mtime(stale_synth, stale)

    # Sites: stray file, site without pages + stale synth, site with pages + fresh synth
    sites_dir = config.sites_dir("ai")
    sites_dir.mkdir(parents=True, exist_ok=True)
    (sites_dir / "not-a-site.txt").write_text("ignore", encoding="utf-8")

    bare_site = sites_dir / "bare.example"
    bare_site.mkdir()
    bare_synth = artifact_path(bare_site, "site_synthesis", identity="ai_bare.example")
    bare_synth.write_text("# stale site synth", encoding="utf-8")
    _set_mtime(bare_synth, stale)

    no_synth_site = sites_dir / "nosynth.example"
    no_synth_site.mkdir()

    active_site = sites_dir / "docs.example"
    pages_dir = active_site / "pages"
    pages_dir.mkdir(parents=True)
    (pages_dir / "stray.txt").write_text("ignore", encoding="utf-8")
    (pages_dir / "no-content").mkdir()

    stale_page = pages_dir / "p_stale"
    stale_page.mkdir()
    stale_content = artifact_path(stale_page, "content")
    stale_content.write_text("old", encoding="utf-8")
    _set_mtime(stale_content, stale)

    fresh_page = pages_dir / "p_fresh"
    fresh_page.mkdir()
    (fresh_page / "metadata.json").write_text(
        json.dumps({"title": "Fresh Page", "url": "https://docs.example/p"}),
        encoding="utf-8",
    )
    fresh_content = artifact_path(fresh_page, "content")
    fresh_content.write_text("new", encoding="utf-8")
    _set_mtime(fresh_content, fresh)

    active_site_synth = artifact_path(active_site, "site_synthesis", identity="ai_docs.example")
    active_site_synth.write_text("# fresh site synth", encoding="utf-8")
    _set_mtime(active_site_synth, fresh)

    # Papers: stray file, no-insights dir, stale paper, fresh paper
    papers_dir = config.papers_dir("ai")
    papers_dir.mkdir(parents=True, exist_ok=True)
    (papers_dir / "stray.txt").write_text("ignore", encoding="utf-8")
    (papers_dir / "no-insights").mkdir()

    stale_paper = papers_dir / "paper_stale"
    stale_paper.mkdir()
    stale_paper_ins = artifact_path(stale_paper, "insights")
    stale_paper_ins.write_text("# old paper", encoding="utf-8")
    _set_mtime(stale_paper_ins, stale)

    fresh_paper = papers_dir / "paper_fresh"
    fresh_paper.mkdir()
    (fresh_paper / "metadata.json").write_text(
        json.dumps({"title": "Fresh Paper", "paper_id": "2606.12345"}),
        encoding="utf-8",
    )
    fresh_paper_ins = artifact_path(fresh_paper, "insights")
    fresh_paper_ins.write_text("# new paper", encoding="utf-8")
    _set_mtime(fresh_paper_ins, fresh)

    # Topic-level outputs: one fresh, one stale
    topic_dir = config.topic_dir("ai")
    fresh_report = artifact_path(topic_dir, "report", identity="ai")
    fresh_report.write_text("# report", encoding="utf-8")
    _set_mtime(fresh_report, fresh)

    stale_brief = artifact_path(topic_dir, "brief", identity="ai")
    stale_brief.write_text("# stale brief", encoding="utf-8")
    _set_mtime(stale_brief, stale)

    details = tc.collect_topic_change_details(config, lib, "ai", baseline)

    assert len(details["new_videos"]) == 1
    assert details["new_videos"][0]["title"] == "Fresh Video"
    assert len(details["new_pages"]) == 1
    assert details["new_pages"][0]["title"] == "Fresh Page"
    assert len(details["new_papers"]) == 1
    assert details["new_papers"][0]["paper_id"] == "2606.12345"
    labels = {item["label"] for item in details["refreshed_outputs"]}
    assert labels == {
        "channel synthesis: ActiveCh",
        "site synthesis: docs.example",
        "report",
    }
    assert "+1 video" in details["summary"]
    assert "+1 page" in details["summary"]
    assert "+1 paper" in details["summary"]
    assert "refreshed" in details["summary"]
    assert details["last_change"] is not None


def test_collect_topic_change_details_handles_stat_oserrors_and_empty_baseline_summary(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@ErrCh", "ErrCh")

    vid_dir = config.video_dir("ai", "ErrCh", "v1")
    vid_dir.mkdir(parents=True, exist_ok=True)
    vid_insight = artifact_path(vid_dir, "insights")
    vid_insight.write_text("# v", encoding="utf-8")

    ch_synth = artifact_path(config.channel_dir("ai", "ErrCh"), "synthesis", identity="ai_ErrCh")
    ch_synth.write_text("# s", encoding="utf-8")

    site_dir = config.sites_dir("ai") / "err.example"
    page_dir = site_dir / "pages" / "p1"
    page_dir.mkdir(parents=True, exist_ok=True)
    page_content = artifact_path(page_dir, "content")
    page_content.write_text("p", encoding="utf-8")
    site_synth = artifact_path(site_dir, "site_synthesis", identity="ai_err.example")
    site_synth.write_text("# ss", encoding="utf-8")

    paper_dir = config.papers_dir("ai") / "p1"
    paper_dir.mkdir(parents=True, exist_ok=True)
    paper_insight = artifact_path(paper_dir, "insights")
    paper_insight.write_text("# pi", encoding="utf-8")

    topic_report = artifact_path(config.topic_dir("ai"), "report", identity="ai")
    topic_report.write_text("# r", encoding="utf-8")

    orig_stat = Path.stat

    def flaky_stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        # On Python 3.12+, Path.exists() uses os.stat directly rather than Path.stat(),
        # so Path.stat() is called specifically by the mtime lookups under test.
        # Keep resolve() outside the guard by comparing paths safely.
        if self in blocked:
            raise OSError("simulated stat failure")
        return orig_stat(self, *args, **kwargs)

    blocked = {
        vid_insight,
        ch_synth,
        page_content,
        site_synth,
        paper_insight,
        topic_report,
    }
    monkeypatch.setattr(Path, "stat", flaky_stat)

    details = tc.collect_topic_change_details(config, lib, "ai", None)

    assert details["new_videos"] == []
    assert details["new_pages"] == []
    assert details["new_papers"] == []
    assert details["refreshed_outputs"] == []
    assert details["summary"] == "no recent change detected"


def test_collect_topic_change_details_summary_without_videos(config: DistillConfig) -> None:
    lib = Library(config)
    baseline = datetime.now().replace(microsecond=0) - timedelta(hours=2)
    fresh = baseline + timedelta(hours=1)

    paper_dir = config.papers_dir("ai") / "p1"
    paper_dir.mkdir(parents=True, exist_ok=True)
    paper_insight = artifact_path(paper_dir, "insights")
    paper_insight.write_text("# paper", encoding="utf-8")
    _set_mtime(paper_insight, fresh)

    details = tc.collect_topic_change_details(config, lib, "ai", baseline)
    assert details["summary"] == "+1 paper"


def test_render_topic_diff_markdown_with_watch_metadata_and_no_baseline(
    config: DistillConfig,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, 0)
    rendered = tc.render_topic_diff_markdown(
        config,
        title="# Topic Diff: ai",
        topic="ai",
        summary="no recent change detected",
        baseline=None,
        effective_baseline=now - timedelta(days=7),
        generated_at=now,
        new_videos=[],
        new_pages=[],
        new_papers=[],
        refreshed_outputs=[],
        watch_name="ai-daily",
        query="agent architecture",
        cadence="daily",
    )

    assert "- Watch: `ai-daily`" in rendered
    assert "- Query: `agent architecture`" in rendered
    assert "- Cadence: `daily`" in rendered
    assert "- Window Start:" in rendered
    assert "Compared Against:" not in rendered


def test_topic_trend_label_and_watch_alert_lines_and_digest(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tc, "_load_topic_change_history", lambda *args: [])
    assert tc.topic_trend_label(config, "ai", min_records=2) is None

    empty_details = _empty_details("ai")
    assert (
        tc.topic_watch_alert_lines(
            watch_name="ai-daily",
            topic="ai",
            ranking_label="ranked",
            summary="quiet",
            change_details=empty_details,
            trend_label="trend: steady",
        )
        == []
    )

    rising_lines = tc.topic_watch_alert_lines(
        watch_name="ai-daily",
        topic="ai",
        ranking_label="ranked",
        summary="quiet",
        change_details=empty_details,
        trend_label="trend: rising",
    )
    assert rising_lines == ["- `ai-daily` (ai): quiet / trend: rising / ranked"]

    with_change = _empty_details("ai")
    with_change["new_papers"] = [
        {"title": "P", "paper_id": "1", "changed_at": datetime.now(), "path": Path("p.md")}
    ]
    no_trend_lines = tc.topic_watch_alert_lines(
        watch_name="ai-daily",
        topic="ai",
        ranking_label="ranked",
        summary="+1 paper",
        change_details=with_change,
        trend_label=None,
    )
    assert no_trend_lines == ["- `ai-daily` (ai): +1 paper / ranked"]

    now = datetime(2026, 6, 15, 12, 0, 0)
    digest_empty = tc.write_watch_alert_digest(config, generated_at=now, alert_lines=[])
    assert "No notable watch alerts in this run." in digest_empty.read_text(encoding="utf-8")

    digest_full = tc.write_watch_alert_digest(config, generated_at=now, alert_lines=rising_lines)
    assert "ai-daily" in digest_full.read_text(encoding="utf-8")


def test_render_topic_trends_markdown_includes_watch_and_count_fallback(
    config: DistillConfig,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, 0)
    records = cast(
        Any,
        [
            {
                "generated_at": now,
                "topic": "ai",
                "watch_name": "ai-daily",
                "query": "ai",
                "cadence": "daily",
                "baseline": "",
                "summary": "",
                "counts": {"videos": 1, "pages": 2, "papers": 1, "outputs": 2},
            },
            {
                "generated_at": now - timedelta(days=1),
                "topic": "ai",
                "watch_name": "",
                "query": "ai",
                "cadence": "daily",
                "baseline": "",
                "summary": "",
                "counts": {"videos": 0, "pages": 0, "papers": 0, "outputs": 0},
            },
        ],
    )

    rendered = tc.render_topic_trends_markdown(
        config, topic="ai", records=records, generated_at=now, limit=5
    )

    assert "- Primary Watch: `ai-daily`" in rendered
    assert "  Watch: `ai-daily`" in rendered
    assert "+1 video, +2 pages, +1 paper, 2 outputs refreshed" in rendered
    assert "no recorded change" in rendered


def test_write_topic_change_briefing_creates_and_prepends_latest_changes(
    config: DistillConfig,
) -> None:
    first_path = tc.write_topic_change_briefing(
        config,
        watch_name="ai-first",
        topic="ai",
        query="agents",
        cadence="daily",
        baseline=None,
        summary="first summary",
    )
    assert first_path.exists()

    second_path = tc.write_topic_change_briefing(
        config,
        watch_name="ai-second",
        topic="ai",
        query="agents",
        cadence="daily",
        baseline=datetime.now() - timedelta(days=1),
        summary="second summary",
        change_details=_empty_details("ai"),
    )
    assert second_path.exists()

    latest_path = artifact_path(config.library_dir, "latest_changes", identity="library")
    latest_text = latest_path.read_text(encoding="utf-8")
    assert "## ai-second" in latest_text
    assert "## ai-first" in latest_text
    assert latest_text.index("## ai-second") < latest_text.index("## ai-first")


def test_resolve_topic_diff_baseline_covers_named_watch_and_latest_matching_watch() -> None:
    older = SimpleNamespace(
        name="ai-older",
        topic="AI",
        query="agents",
        cadence="weekly",
        last_run_at="2026-06-10T08:00:00",
    )
    newer = SimpleNamespace(
        name="ai-newer",
        topic="ai",
        query="llms",
        cadence="daily",
        last_run_at="2026-06-14T08:00:00",
    )
    other_topic = SimpleNamespace(
        name="rust-daily",
        topic="rust",
        query="rust",
        cadence="daily",
        last_run_at="2026-06-15T08:00:00",
    )
    fake_lib = SimpleNamespace(
        get_topic_watch_entry=lambda name: newer if name == "ai-newer" else None,
        get_topic_watchlist=lambda: [older, newer, other_topic],
    )

    baseline, name, query, cadence = tc.resolve_topic_diff_baseline(
        cast(Any, fake_lib), "ai", watch_name="ai-newer", days=7
    )
    assert baseline == datetime(2026, 6, 14, 8, 0, 0)
    assert (name, query, cadence) == ("ai-newer", "llms", "daily")

    auto_baseline, auto_name, auto_query, auto_cadence = tc.resolve_topic_diff_baseline(
        cast(Any, fake_lib), "ai", watch_name=None, days=7
    )
    assert auto_baseline == datetime(2026, 6, 14, 8, 0, 0)
    assert (auto_name, auto_query, auto_cadence) == ("ai-newer", "llms", "daily")
