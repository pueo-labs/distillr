"""Branch and boundary tests for distill.commands.view."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from distill import cli
from distill.commands import view as view_mod
from distill.config import DistillConfig
from distill.library import Library
from distill.library.paths import artifact_path, find_artifact

runner = CliRunner()


def _config(tmp_path: Path) -> DistillConfig:
    config = DistillConfig(
        xai_api_key="test-key",
        distill_output_dir=tmp_path / "library",
    )
    config.library_dir.mkdir(parents=True, exist_ok=True)
    return config


def _recent(days_ago: int = 1) -> str:
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y%m%d")


def _seed_library(config: DistillConfig, topic: str = "ai", channel: str = "TestCh") -> Library:
    lib = Library(config)
    lib.add_channel(topic, f"https://www.youtube.com/@{channel}", channel)
    return lib


def test_videos_human_skips_channel_with_missing_videos_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    lib = _seed_library(config, "ai", "PresentCh")
    lib.add_channel("ai", "https://www.youtube.com/@MissingDirCh", "MissingDirCh")
    shutil.rmtree(config.videos_dir("ai", "MissingDirCh"))
    monkeypatch.setattr(view_mod, "get_config", lambda: config)

    result = runner.invoke(cli.app, ["videos", "ai"])

    assert result.exit_code == 0
    assert "PresentCh" in result.output
    assert "MissingDirCh" not in result.output


def test_show_json_no_channels_and_human_missing_library_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(view_mod, "get_config", lambda: config)

    empty_json = runner.invoke(cli.app, ["--json", "show", "unknown-topic", "1"])
    assert empty_json.exit_code == 0
    payload = json.loads(empty_json.stdout)
    assert payload["data"]["found"] is False
    assert payload["data"]["reason"] == "no_channels"

    _seed_library(config)
    config.videos_dir("ai", "TestCh").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(view_mod, "_video_metadata", lambda _path: [{"title": "Broken"}])

    human_invalid = runner.invoke(cli.app, ["show", "ai", "1"])
    assert human_invalid.exit_code == 0
    assert "missing its library path" in human_invalid.output


def test_show_insights_preserves_unclosed_frontmatter_delimiter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    _seed_library(config)
    vid_dir = config.video_dir("ai", "TestCh", "v1")
    vid_dir.mkdir(parents=True, exist_ok=True)
    (vid_dir / "metadata.json").write_text(
        json.dumps(
            {
                "video_id": "v1",
                "title": "Rule Only",
                "upload_date": _recent(1),
                "duration": 120,
                "url": "https://www.youtube.com/watch?v=v1",
            }
        ),
        encoding="utf-8",
    )
    find_artifact(vid_dir, "insights").write_text(
        "---\nUnclosed header content remains visible", encoding="utf-8"
    )
    monkeypatch.setattr(view_mod, "get_config", lambda: config)

    result = runner.invoke(cli.app, ["show", "ai", "1"])

    assert result.exit_code == 0
    assert "Unclosed header content remains visible" in result.output


def test_package_latest_handles_missing_dirs_corrupt_entries_and_partial_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    lib = _seed_library(config, "ai", "ActiveCh")
    lib.add_channel("ai", "https://www.youtube.com/@MissingCh", "MissingCh")
    shutil.rmtree(config.videos_dir("ai", "MissingCh"))

    videos_dir = config.videos_dir("ai", "ActiveCh")
    videos_dir.mkdir(parents=True, exist_ok=True)

    # Non-directory entry, dir without metadata.json, dir with malformed metadata.json
    (videos_dir / "stray.txt").write_text("ignore", encoding="utf-8")
    (videos_dir / "no_meta").mkdir()
    bad_meta_dir = videos_dir / "bad_meta"
    bad_meta_dir.mkdir()
    (bad_meta_dir / "metadata.json").write_text("{broken json", encoding="utf-8")

    # Video 1: no url, insights without frontmatter, no transcript despite --transcript
    v1 = videos_dir / "v_plain"
    v1.mkdir()
    (v1 / "metadata.json").write_text(
        json.dumps(
            {
                "video_id": "v_plain",
                "title": "Plain Insights Video",
                "upload_date": _recent(1),
                "duration": 300,
                "url": "",
            }
        ),
        encoding="utf-8",
    )
    find_artifact(v1, "insights").write_text("Plain body without frontmatter", encoding="utf-8")

    # Video 2: insights starting with --- but no closing ---
    v2 = videos_dir / "v_unclosed"
    v2.mkdir()
    (v2 / "metadata.json").write_text(
        json.dumps(
            {
                "video_id": "v_unclosed",
                "title": "Unclosed Frontmatter Video",
                "upload_date": _recent(2),
                "duration": 300,
                "url": "https://www.youtube.com/watch?v=v_unclosed",
            }
        ),
        encoding="utf-8",
    )
    find_artifact(v2, "insights").write_text("---\nUnclosed insights body", encoding="utf-8")

    monkeypatch.setattr(view_mod, "get_config", lambda: config)

    result = runner.invoke(cli.app, ["package-latest", "ai", "--transcript"])

    assert result.exit_code == 0
    assert "Packaged 2 videos" in result.output
    out_text = (config.library_dir.parent / "output" / "latest-ai.md").read_text(encoding="utf-8")
    assert "Plain body without frontmatter" in out_text
    assert "Unclosed insights body" in out_text
    assert "### Transcript" not in out_text
    assert "**Link:** https://www.youtube.com/watch?v=v_unclosed" in out_text


def test_synthesis_existing_topic_json_no_channels_and_missing_channel_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(view_mod, "get_config", lambda: config)

    # Direct-topic or empty topic with no registered channels: --json returns found=False
    missing_json = runner.invoke(cli.app, ["--json", "synthesis", "empty-topic"])
    assert missing_json.exit_code == 0
    missing_data = json.loads(missing_json.stdout)["data"]
    assert missing_data["found"] is False

    # Same empty topic in human mode: total_processed == 0 and ch_name == "" -> no catch-up hint
    missing_human = runner.invoke(cli.app, ["synthesis", "empty-topic"])
    assert missing_human.exit_code == 0
    assert "no videos have been processed" in missing_human.output
    assert "distill catch-up" not in missing_human.output

    # Topic with a registered channel whose directory was removed -> state_path.parent missing
    _seed_library(config, "ghost-topic", "GhostCh")
    shutil.rmtree(config.channel_dir("ghost-topic", "GhostCh"))
    ghost_human = runner.invoke(cli.app, ["synthesis", "ghost-topic"])
    assert ghost_human.exit_code == 0
    assert "no videos have been processed" in ghost_human.output

    # Topic with an existing topic-level synthesis -> reads topic synthesis directly (human + json)
    topic_dir = config.topic_dir("ready-topic")
    topic_dir.mkdir(parents=True, exist_ok=True)
    artifact_path(topic_dir, "topic_synthesis", identity="ready-topic").write_text(
        "# Ready Topic Synthesis", encoding="utf-8"
    )

    ready_json = runner.invoke(cli.app, ["--json", "synthesis", "ready-topic"])
    assert ready_json.exit_code == 0
    ready_data = json.loads(ready_json.stdout)["data"]
    assert ready_data["found"] is True
    assert "Ready Topic Synthesis" in ready_data["content"]

    ready_human = runner.invoke(cli.app, ["synthesis", "ready-topic"])
    assert ready_human.exit_code == 0
    assert "Ready Topic Synthesis" in ready_human.output
