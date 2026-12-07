"""Branch and boundary tests for distill.pipeline.dashboard_data."""

from __future__ import annotations

import inspect
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from distill.library import Library
from distill.library.paths import find_artifact
from distill.pipeline import dashboard_data as _dashboard_data


def test_load_recent_cost_runs_returns_empty_for_non_positive_limit(tmp_path: Path) -> None:
    log_file = tmp_path / "cost_log.jsonl"
    log_file.write_text('{"actual_cost": 1.0}\n', encoding="utf-8")

    assert _dashboard_data.load_recent_cost_runs(log_file, limit=0) == []
    assert _dashboard_data.load_recent_cost_runs(log_file, limit=-3) == []


def test_count_site_corpus_skips_non_dirs_and_pages_without_content(config) -> None:
    site_dir = config.sites_dir("ai") / "example.com"
    pages_dir = site_dir / "pages"
    pages_dir.mkdir(parents=True)
    (pages_dir / "stray-file.txt").write_text("ignore", encoding="utf-8")
    (pages_dir / "empty-page").mkdir()
    good_page = pages_dir / "good-page"
    good_page.mkdir()
    (good_page / "content.md").write_text("# Content", encoding="utf-8")

    site_count, page_count = _dashboard_data.count_site_corpus(config, ["ai"])

    assert site_count == 1
    assert page_count == 1


def test_collect_recent_artifacts_skips_non_directory_entries_in_sites_dir(config) -> None:
    sites_dir = config.sites_dir("ai")
    sites_dir.mkdir(parents=True)
    (sites_dir / "readme.txt").write_text("not a site dir", encoding="utf-8")

    artifacts = _dashboard_data.collect_recent_artifacts(config, ["ai"])

    assert artifacts == []


def test_collect_corpus_health_warnings_handles_stat_error_limit_and_missing_dirs(
    config, monkeypatch
) -> None:
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@EmptyChan", "EmptyChan")
    lib.add_channel("ai", "https://www.youtube.com/@NoInsightChan", "NoInsightChan")
    empty_videos = config.channel_dir("ai", "EmptyChan") / "videos"
    if empty_videos.exists():
        empty_videos.rmdir()

    # NoInsightChan has videos/ with a video dir lacking insights.md.
    video_dir = config.video_dir("ai", "NoInsightChan", "vid1")
    video_dir.mkdir(parents=True)
    (video_dir / "metadata.json").write_text(json.dumps({"title": "No Insight"}), encoding="utf-8")

    # Topic artifacts: one old enough to be stale (hits 327->304 when limit > 1),
    # and one whose stat() raises OSError (hits 323-324).
    topic_dir = config.topic_dir("ai")
    topic_dir.mkdir(parents=True, exist_ok=True)
    stale_synth = topic_dir / "topic_synthesis.md"
    stale_synth.write_text("# Old synth", encoding="utf-8")
    old_ts = (datetime.now() - timedelta(days=120)).timestamp()
    os.utime(stale_synth, (old_ts, old_ts))

    broken_report = topic_dir / "report.md"
    broken_report.write_text("# Report", encoding="utf-8")

    # Site with fresh section + no pages/ directory.
    site_dir = config.sites_dir("ai") / "docs.example.com"
    site_dir.mkdir(parents=True)
    recent_iso = (datetime.now() - timedelta(days=2)).replace(microsecond=0).isoformat()
    (site_dir / "site.json").write_text(
        json.dumps(
            {
                "sections": [
                    {"section": "guide", "last_crawled_at": recent_iso},
                    {"section": "bad-date", "last_crawled_at": "not-a-date"},
                ]
            }
        ),
        encoding="utf-8",
    )

    real_stat = Path.stat

    def flaky_stat(self: Path, *args, **kwargs):
        caller = inspect.currentframe()
        caller_file = caller.f_back.f_code.co_filename if caller and caller.f_back else ""
        if self == broken_report and caller_file.endswith("dashboard_data.py"):
            raise OSError("stat failed")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)

    warnings = _dashboard_data.collect_corpus_health_warnings(
        config, lib, ["ai"], limit=5, include_thin_transcripts=False
    )

    assert len(warnings) == 1
    assert "ai topic synthesis is stale" in warnings[0]


def test_collect_corpus_health_warnings_stops_at_limit_during_thin_transcripts(
    config, monkeypatch
) -> None:
    lib = Library(config)
    fake_items = [
        SimpleNamespace(channel="ChanA", title="First", transcript_chars=10, duration_seconds=600),
        SimpleNamespace(channel="ChanB", title="Second", transcript_chars=20, duration_seconds=600),
    ]
    monkeypatch.setattr(_dashboard_data, "collect_thin_video_transcripts", lambda _dir: fake_items)

    warnings = _dashboard_data.collect_corpus_health_warnings(
        config, lib, ["ai"], limit=1, include_thin_transcripts=True
    )

    assert len(warnings) == 1
    assert "First transcript looks thin" in warnings[0]


def test_load_topic_change_history_skips_rows_with_invalid_generated_at(config) -> None:
    topic_dir = config.topic_dir("ai")
    topic_dir.mkdir(parents=True, exist_ok=True)
    (topic_dir / "change_history.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"generated_at": "not-a-timestamp", "summary": "bad"}),
                json.dumps(
                    {
                        "generated_at": "2026-04-01T08:00:00",
                        "summary": "good",
                        "counts": {"videos": 2},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    records = _dashboard_data.load_topic_change_history(config, "ai")

    assert len(records) == 1
    assert records[0]["summary"] == "good"
    assert records[0]["counts"]["videos"] == 2


def test_collect_topic_changes_baseline_ordering_missing_dirs_old_files_and_stat_error(
    config, monkeypatch
) -> None:
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@NoVideos", "NoVideos")
    lib.add_channel("ai", "https://www.youtube.com/@OldVideos", "OldVideos")
    no_videos_dir = config.channel_dir("ai", "NoVideos") / "videos"
    if no_videos_dir.exists():
        no_videos_dir.rmdir()

    newer_baseline = (datetime.now() - timedelta(days=1)).replace(microsecond=0)
    older_baseline = (datetime.now() - timedelta(days=5)).replace(microsecond=0)
    old_ts = (newer_baseline - timedelta(days=3)).timestamp()

    # Old video insights (mtime <= baseline).
    video_dir = config.video_dir("ai", "OldVideos", "old-vid")
    video_dir.mkdir(parents=True)
    old_insight = video_dir / "insights.md"
    old_insight.write_text("old insight", encoding="utf-8")
    os.utime(old_insight, (old_ts, old_ts))

    # Site 1: no pages/ directory, site_synthesis raises OSError on stat().
    site_one = config.sites_dir("ai") / "site-one"
    site_one.mkdir(parents=True)
    broken_site_synth = find_artifact(site_one, "site_synthesis", identity="ai_site-one")
    broken_site_synth.write_text("broken", encoding="utf-8")

    # Site 2: old page content (mtime <= baseline) + old site_synthesis (mtime <= baseline).
    site_two = config.sites_dir("ai") / "site-two"
    page_dir = site_two / "pages" / "old-page"
    page_dir.mkdir(parents=True)
    old_page = page_dir / "content.md"
    old_page.write_text("old page", encoding="utf-8")
    os.utime(old_page, (old_ts, old_ts))
    old_site_synth = find_artifact(site_two, "site_synthesis", identity="ai_site-two")
    old_site_synth.write_text("old site synth", encoding="utf-8")
    os.utime(old_site_synth, (old_ts, old_ts))

    # Old topic synthesis (mtime <= baseline).
    topic_synth = config.topic_dir("ai") / "topic_synthesis.md"
    topic_synth.write_text("old topic synth", encoding="utf-8")
    os.utime(topic_synth, (old_ts, old_ts))

    real_stat = Path.stat

    def flaky_stat(self: Path, *args, **kwargs):
        caller = inspect.currentframe()
        caller_file = caller.f_back.f_code.co_filename if caller and caller.f_back else ""
        if self == broken_site_synth and caller_file.endswith("dashboard_data.py"):
            raise OSError("cannot stat site synth")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)

    # First watch has newer baseline; second has older baseline (hits 505->502).
    watches = [
        SimpleNamespace(topic="ai", last_run_at=newer_baseline.isoformat()),
        SimpleNamespace(topic="ai", last_run_at=older_baseline.isoformat()),
    ]

    changes = _dashboard_data.collect_topic_changes(config, lib, ["ai"], watches)

    assert len(changes) == 1
    assert changes[0][0] == "ai"
    assert changes[0][1].startswith("quiet since ")


def test_load_site_manifest_wrapper_reads_existing_and_missing(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    assert _dashboard_data.load_site_manifest(missing) == {"sections": []}

    manifest = tmp_path / "site.json"
    manifest.write_text(
        json.dumps({"sections": [{"section": "docs", "last_crawled_at": "2026-06-01T00:00:00"}]}),
        encoding="utf-8",
    )
    loaded = _dashboard_data.load_site_manifest(manifest)
    assert len(loaded["sections"]) == 1
    assert loaded["sections"][0]["section"] == "docs"


def test_stale_synthesis_warnings_stops_at_limit_for_unknown_entries(config, monkeypatch) -> None:
    monkeypatch.setattr(
        _dashboard_data,
        "collect_synthesis_freshness",
        lambda _dir, _topic: SimpleNamespace(unknown=["synth_a", "synth_b"], stale=[]),
    )

    warnings = _dashboard_data.stale_synthesis_warnings(config, ["ai"], limit=1)

    assert len(warnings) == 1
    assert "ai synth_a: freshness unknown" in warnings[0]


def test_dashboard_snapshot_skips_channels_without_videos_and_incomplete_video_dirs(config) -> None:
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@EmptyChan", "EmptyChan")
    lib.add_channel("ai", "https://www.youtube.com/@PartialChan", "PartialChan")

    empty_videos_dir = config.channel_dir("ai", "EmptyChan") / "videos"
    if empty_videos_dir.exists():
        empty_videos_dir.rmdir()

    videos_dir = config.channel_dir("ai", "PartialChan") / "videos"
    videos_dir.mkdir(parents=True, exist_ok=True)
    (videos_dir / "not-a-dir.txt").write_text("ignore", encoding="utf-8")
    (videos_dir / "no-insights-vid").mkdir()

    snapshot = _dashboard_data.dashboard_snapshot(config)

    assert snapshot["total_channels"] == 2
    assert snapshot["total_videos"] == 0
    assert snapshot["full_videos"] == 0
    assert snapshot["scan_videos"] == 0
