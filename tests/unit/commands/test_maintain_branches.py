"""Branch and boundary tests for distill.commands.maintain."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from distill.cli import app
from distill.commands import maintain as _maintain
from distill.commands._json import ExitCode
from distill.config import DistillConfig
from distill.library import Library
from distill.library.paths import slugify_title

runner = CliRunner()


def _config(tmp_path: Path, **overrides: object) -> DistillConfig:
    params: dict[str, object] = {
        "xai_api_key": "test-key",
        "gemini_api_key": "test-gemini",
        "distill_output_dir": tmp_path / "library",
    }
    params.update(overrides)
    config = DistillConfig(**params)  # type: ignore[arg-type]
    config.library_dir.mkdir(parents=True, exist_ok=True)
    return config


def _patch_config(monkeypatch: pytest.MonkeyPatch, config: DistillConfig) -> None:
    monkeypatch.setattr(_maintain, "get_config", lambda: config)


# ---------------------------------------------------------------------------
# costs() branches
# ---------------------------------------------------------------------------


def test_costs_human_empty_log_and_malformed_only_log(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    ops_dir = config.library_dir / ".distill"
    ops_dir.mkdir(parents=True, exist_ok=True)
    log_file = ops_dir / "cost_log.jsonl"

    # Empty valid file (cost_scan.complete == True, entries == []).
    log_file.write_text("", encoding="utf-8")
    res_empty = runner.invoke(app, ["costs"])
    assert res_empty.exit_code == 0
    assert "No cost entries found in the library cost ledger" in res_empty.output

    # Malformed-only file (cost_scan.complete == False, entries == []).
    log_file.write_text("not-json\n", encoding="utf-8")
    res_bad = runner.invoke(app, ["costs"])
    assert res_bad.exit_code == 0
    assert "No cost entries found in the library cost ledger" not in res_bad.output


def test_costs_human_unavailable_total_and_external_unknown(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    ops_dir = config.library_dir / ".distill"
    ops_dir.mkdir(parents=True, exist_ok=True)
    log_file = ops_dir / "cost_log.jsonl"
    log_file.write_text(
        json.dumps(
            {
                "timestamp": "2026-06-02T12:00:00",
                "command": "report",
                "actual_cost": 0.25,
                "external_cost_status": "unavailable",
                "metadata": {"topic": "ai"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Case 1: external_cost_status == "unavailable" with finite total_cost.
    res_ext = runner.invoke(app, ["costs"])
    assert res_ext.exit_code == 0
    assert "Known direct total across 1 runs" in res_ext.output
    assert "External provider cost is unavailable" in res_ext.output

    # Case 2: sum_recent_cost returns None (overflow/unaggregatable).
    monkeypatch.setattr(_maintain, "sum_recent_cost", lambda _rows: None)
    res_none = runner.invoke(app, ["costs"])
    assert res_none.exit_code == 0
    assert "unavailable because the cost values exceed the supported aggregate range" in " ".join(
        res_none.output.split()
    )


# ---------------------------------------------------------------------------
# cleanup() branches
# ---------------------------------------------------------------------------


def test_cleanup_requires_gemini_api_key(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path, gemini_api_key="")
    _patch_config(monkeypatch, config)

    result = runner.invoke(app, ["cleanup"])

    assert result.exit_code == ExitCode.CONFIG_ERROR
    assert "GEMINI_API_KEY required" in result.output


def test_cleanup_no_stores_at_all(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path, distill_cost_mode="paid-ok")
    _patch_config(monkeypatch, config)
    fake_genai = SimpleNamespace(Client=lambda **_kw: SimpleNamespace())
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=fake_genai))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
    monkeypatch.setattr("distill.pipeline.report.file_search.list_stores", lambda _c: [])

    result = runner.invoke(app, ["cleanup"])

    assert result.exit_code == 0, result.output
    assert "No orphaned stores found" in result.output
    assert "non-distill stores exist" not in result.output


# ---------------------------------------------------------------------------
# open_cmd() vault & standard branches
# ---------------------------------------------------------------------------


def test_open_vault_missing_library_and_path_validation(tmp_path: Path, monkeypatch) -> None:
    # Missing library_dir.
    missing_lib = tmp_path / "does-not-exist"
    cfg_missing = DistillConfig(
        xai_api_key="test-key",
        distill_output_dir=missing_lib,
    )
    _patch_config(monkeypatch, cfg_missing)
    res = runner.invoke(app, ["open", "--vault"])
    assert res.exit_code == ExitCode.NOT_FOUND
    assert "library directory does not exist" in res.output

    # Existing empty library_dir: path escape + missing subdir without available dirs.
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    res_escape = runner.invoke(app, ["open", "--vault", "--path", "../outside"])
    assert res_escape.exit_code == ExitCode.USAGE_ERROR
    assert "path escapes library directory" in res_escape.output

    res_no_subs = runner.invoke(app, ["open", "--vault", "--path", "missing-dir"])
    assert res_no_subs.exit_code == ExitCode.NOT_FOUND
    assert "Available subdirectories" not in res_no_subs.output

    # With an existing subdirectory, missing subdir lists available subdirectories.
    (config.library_dir / "topics").mkdir()
    res_with_subs = runner.invoke(app, ["open", "--vault", "--path", "missing-dir"])
    assert res_with_subs.exit_code == ExitCode.NOT_FOUND
    assert "Available subdirectories" in res_with_subs.output
    assert "topics" in res_with_subs.output


def test_open_vault_with_default_opener_and_custom_editor(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    sub = config.library_dir / "topics"
    sub.mkdir()

    # Default webbrowser.open when DISTILL_VAULT_EDITOR is unset.
    monkeypatch.delenv("DISTILL_VAULT_EDITOR", raising=False)
    opened_urls: list[str] = []
    monkeypatch.setattr(_maintain.webbrowser, "open", lambda target: opened_urls.append(target))

    res_default = runner.invoke(app, ["open", "--vault", "--path", "topics"])
    assert res_default.exit_code == 0
    assert opened_urls == [str(sub.resolve())]

    # DISTILL_VAULT_EDITOR set but executable not found -> CONFIG_ERROR.
    monkeypatch.setenv("DISTILL_VAULT_EDITOR", "obsidian-missing")
    monkeypatch.setattr("distill.process_security.resolve_executable", lambda _name: None)
    res_missing_ed = runner.invoke(app, ["open", "--vault"])
    assert res_missing_ed.exit_code == ExitCode.CONFIG_ERROR
    assert "DISTILL_VAULT_EDITOR program not found" in res_missing_ed.output

    # DISTILL_VAULT_EDITOR resolved -> invokes subprocess.run.
    monkeypatch.setenv("DISTILL_VAULT_EDITOR", "obsidian")
    monkeypatch.setattr(
        "distill.process_security.resolve_executable",
        lambda _name: "/usr/bin/obsidian",
    )
    ran_cmds: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: ran_cmds.append(list(cmd)) or SimpleNamespace(returncode=0),
    )
    res_editor = runner.invoke(app, ["open", "--vault"])
    assert res_editor.exit_code == 0
    assert ran_cmds == [["/usr/bin/obsidian", str(config.library_dir.resolve())]]


def test_open_standard_targets_validation_and_startfile(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@ChanA", "ChanA")

    # Unknown --what.
    res_bad = runner.invoke(app, ["open", "--what", "bogus"])
    assert res_bad.exit_code == ExitCode.USAGE_ERROR

    # --what report without topic.
    res_missing_topic = runner.invoke(app, ["open", "--what", "report"])
    assert res_missing_topic.exit_code == ExitCode.USAGE_ERROR

    # Missing target -> NOT_FOUND.
    res_not_found = runner.invoke(app, ["open", "--what", "synthesis", "ai"])
    assert res_not_found.exit_code == ExitCode.NOT_FOUND

    # Create topic dir, channel dir, report, topic synthesis, and channel synthesis.
    topic_dir = config.topic_dir("ai")
    channel_dir = config.channel_dir("ai", "ChanA")
    topic_dir.mkdir(parents=True, exist_ok=True)
    channel_dir.mkdir(parents=True, exist_ok=True)
    (topic_dir / "topic_synthesis.md").write_text("# Topic synth", encoding="utf-8")
    (channel_dir / "synthesis.md").write_text("# Channel synth", encoding="utf-8")
    report_file = topic_dir / "report.md"
    report_file.write_text("# Report", encoding="utf-8")
    monkeypatch.setattr(
        "distill.pipeline.report.deep_research._get_report_path",
        lambda _t, _c, _s, _ch: report_file,
    )

    started: list[Path] = []
    monkeypatch.setattr(os, "startfile", lambda target: started.append(Path(target)), raising=False)

    assert runner.invoke(app, ["open", "ai"]).exit_code == 0
    assert runner.invoke(app, ["open", "ai", "--channel", "ChanA"]).exit_code == 0
    assert runner.invoke(app, ["open", "--what", "report", "ai"]).exit_code == 0
    assert runner.invoke(app, ["open", "--what", "synthesis", "ai"]).exit_code == 0
    assert (
        runner.invoke(app, ["open", "--what", "synthesis", "ai", "--channel", "ChanA"]).exit_code
        == 0
    )

    assert started[0] == topic_dir
    assert started[1] == channel_dir
    assert started[2] == report_file
    assert started[3] == topic_dir / "topic_synthesis.md"
    assert started[4] == channel_dir / "synthesis.md"


# ---------------------------------------------------------------------------
# alerts() branches
# ---------------------------------------------------------------------------


def test_alerts_missing_and_present_in_json_and_human_modes(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)

    # Missing alert file: human & json.
    res_missing_human = runner.invoke(app, ["alerts"])
    assert res_missing_human.exit_code == 0
    assert "No watch alerts found." in res_missing_human.output

    res_missing_json = runner.invoke(app, ["--json", "alerts"])
    assert res_missing_json.exit_code == 0
    parsed_missing = json.loads(res_missing_json.output)
    assert parsed_missing["data"]["alerts"] is None

    # Present alert file: human & json.
    alert_file = config.library_dir / "watch_alerts.md"
    alert_file.write_text("# Watch Alerts\n- New release\n", encoding="utf-8")

    res_human = runner.invoke(app, ["alerts"])
    assert res_human.exit_code == 0
    assert "Watch Alerts" in res_human.output

    res_json = runner.invoke(app, ["--json", "alerts"])
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.output)
    assert "New release" in parsed["data"]["alerts"]


# ---------------------------------------------------------------------------
# status() branches
# ---------------------------------------------------------------------------


def test_status_empty_library(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)

    result = runner.invoke(app, ["status"])

    assert result.exit_code == 0
    assert "Library is empty." in result.output


def test_status_populated_offline_and_online_with_new_videos(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@ChanValid", "ChanValid")
    lib.add_channel("ai", "https://www.youtube.com/@ChanBadDate", "ChanBadDate")
    lib.add_to_watchlist("https://www.youtube.com/@ChanValid", "ai", "ChanValid")

    # Channel 1: valid last_refresh + channel_context.md.
    ch1_dir = config.channel_dir("ai", "ChanValid")
    ch1_dir.mkdir(parents=True, exist_ok=True)
    (ch1_dir / "state.json").write_text(
        json.dumps({"last_refresh": "2026-06-01T12:00:00", "videos": {}}),
        encoding="utf-8",
    )
    (ch1_dir / "channel_context.md").write_text("# Context", encoding="utf-8")

    # Channel 2: invalid last_refresh date string.
    ch2_dir = config.channel_dir("ai", "ChanBadDate")
    ch2_dir.mkdir(parents=True, exist_ok=True)
    (ch2_dir / "state.json").write_text(
        json.dumps({"last_refresh": "not-an-iso-date", "videos": {}}),
        encoding="utf-8",
    )

    # Topic-level output so topic_outs is populated.
    (config.topic_dir("ai") / "topic_synthesis.md").write_text("# Synth", encoding="utf-8")

    # Offline status (online=False).
    res_offline = runner.invoke(app, ["status"])
    assert res_offline.exit_code == 0
    assert "context" in res_offline.output
    assert "Jun 01" in res_offline.output
    assert "synthesis (" in res_offline.output
    assert "watching" in res_offline.output

    # Online status where one channel has a new video (total_new > 0).
    monkeypatch.setattr(
        _maintain,
        "discover_videos",
        lambda url, *_a, **_kw: (
            [SimpleNamespace(video_id="new-vid-1")] if "ChanValid" in url else []
        ),
    )
    res_online = runner.invoke(app, ["status", "--online"])
    assert res_online.exit_code == 0
    assert "1 new" in res_online.output
    assert "all up to date" not in res_online.output


# ---------------------------------------------------------------------------
# migrate() branches
# ---------------------------------------------------------------------------


def test_migrate_skips_edge_entries_shows_overflow_and_handles_abort(
    tmp_path: Path, monkeypatch
) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@EmptyChan", "EmptyChan")
    lib.add_channel("ai", "https://www.youtube.com/@MixedChan", "MixedChan")
    empty_videos_dir = config.videos_dir("ai", "EmptyChan")
    if empty_videos_dir.exists():
        empty_videos_dir.rmdir()

    videos_dir = config.videos_dir("ai", "MixedChan")
    videos_dir.mkdir(parents=True, exist_ok=True)
    # Non-directory entry inside videos/.
    (videos_dir / "notes.txt").write_text("ignore", encoding="utf-8")
    # Non-string video_id.
    bad_type = videos_dir / "bad_type"
    bad_type.mkdir()
    (bad_type / "metadata.json").write_text(
        json.dumps({"video_id": 123, "title": "Numeric ID"}), encoding="utf-8"
    )
    # Empty title.
    empty_title = videos_dir / "empty_title"
    empty_title.mkdir()
    (empty_title / "metadata.json").write_text(
        json.dumps({"video_id": "abc12345", "title": ""}), encoding="utf-8"
    )
    # Already migrated directory (name == slugify_title).
    already_name = slugify_title("Already Good", "good1234")
    already_dir = videos_dir / already_name
    already_dir.mkdir()
    (already_dir / "metadata.json").write_text(
        json.dumps({"video_id": "good1234", "title": "Already Good"}), encoding="utf-8"
    )
    # 11 directories needing migration -> triggers len(to_rename) > 10.
    for i in range(11):
        old_dir = videos_dir / f"raw_{i:02d}"
        old_dir.mkdir()
        (old_dir / "metadata.json").write_text(
            json.dumps({"video_id": f"vid0000{i}", "title": f"Video Title {i}"}),
            encoding="utf-8",
        )

    # Decline confirmation -> raises typer.Abort() (non-zero exit).
    monkeypatch.setattr(_maintain, "_tty_confirm", lambda _msg: False)
    res_abort = runner.invoke(app, ["migrate"])
    assert res_abort.exit_code != 0
    assert "... and 1 more" in res_abort.output
    # Ensure nothing was renamed on abort.
    assert (videos_dir / "raw_00").exists()


# ---------------------------------------------------------------------------
# corpus() & dashboard() branches
# ---------------------------------------------------------------------------


def test_corpus_with_inputs_estimates_budget_and_succeeds(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    budget_calls: list[tuple[str, float]] = []

    monkeypatch.setattr(_maintain, "has_corpus_synthesis_inputs", lambda _t, _c: True)
    monkeypatch.setattr(_maintain, "estimate_synthesis_workflow_cost", lambda **_kw: 0.42)
    monkeypatch.setattr(
        _maintain,
        "enforce_projected_workflow_budget",
        lambda _cfg, cmd, cost: budget_calls.append((cmd, cost)),
    )
    monkeypatch.setattr(_maintain, "_require_model", lambda: None)
    monkeypatch.setattr(_maintain, "synthesize_corpus", lambda _t, _c, **_kw: "# Synthesis")
    monkeypatch.setattr(_maintain, "display_summary", lambda *_a, **_kw: None)

    result = runner.invoke(app, ["corpus", "ai"])

    assert result.exit_code == 0, result.output
    assert budget_calls == [("corpus", 0.42)]


def test_dashboard_web_no_open_writes_html_without_launching_browser(
    tmp_path: Path, monkeypatch
) -> None:
    config = _config(tmp_path)
    _patch_config(monkeypatch, config)
    opened: list[str] = []
    monkeypatch.setattr(_maintain, "dashboard_snapshot", lambda _c: {})
    monkeypatch.setattr(_maintain, "render_dashboard_html", lambda _v, _s: "<html>ok</html>")
    monkeypatch.setattr(_maintain.webbrowser, "open", lambda url: opened.append(url))

    result = runner.invoke(app, ["dashboard", "--web", "--no-open"])

    assert result.exit_code == 0, result.output
    assert "Use --open to launch it in your browser" in result.output
    assert opened == []
