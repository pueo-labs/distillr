"""Branch and boundary tests for distill.commands.dashboard."""

from __future__ import annotations

from datetime import datetime
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from rich.console import Console

from distill.commands import dashboard as _dashboard


def _console_buffer(monkeypatch, *, is_terminal: bool = True, width: int = 140) -> StringIO:
    stream = StringIO()
    monkeypatch.setattr(
        _dashboard,
        "console",
        Console(file=stream, force_terminal=is_terminal, width=width, color_system=None),
    )
    return stream


def _channels(count: int) -> list[SimpleNamespace]:
    return [SimpleNamespace(name=f"Channel{i}") for i in range(count)]


def _watch(name: str, topic: str, *, days: int = 7, instructions: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        topic=topic,
        days=days,
        instructions=instructions,
        active_instructions=instructions,
    )


def _topic_watch(
    name: str,
    topic: str,
    *,
    cadence: str = "daily",
    days: int = 7,
    limit: int = 5,
    report: bool = False,
    max_run_cost: float | None = None,
    monthly_budget: float | None = None,
    paused: bool = False,
    last_run_at: str | None = None,
    ranking_mode: str = "balanced",
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        topic=topic,
        cadence=cadence,
        days=days,
        limit=limit,
        report=report,
        max_run_cost=max_run_cost,
        monthly_budget=monthly_budget,
        paused=paused,
        last_run_at=last_run_at,
        ranking_mode=ranking_mode,
    )


def _empty_snapshot(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "lib": SimpleNamespace(
            config=SimpleNamespace(library_dir=Path("library")),
            get_channels=lambda _topic: [],
        ),
        "topics": [],
        "watchlist": [],
        "topic_watchlist": [],
        "total_channels": 0,
        "total_videos": 0,
        "full_videos": 0,
        "scan_videos": 0,
        "site_count": 0,
        "page_count": 0,
        "paper_count": 0,
        "report_count": 0,
        "brief_count": 0,
        "synthesis_count": 0,
        "all_cost_entries": [],
        "cost_history_coverage": {
            "complete": True,
            "valid_rows": 0,
            "retained_rows": 0,
            "malformed_rows": 0,
            "omitted_valid_rows": 0,
            "invalid_timestamp_rows": 0,
            "read_error": False,
        },
        "recent_runs": [],
        "recent_spend": 0.0,
        "latest_results": {},
        "latest_issues": [],
        "recent_artifacts": [],
        "topic_changes": [],
        "topic_trends": {},
        "stale_topic_watches": [],
        "corpus_health_warnings": [],
        "next_sweep_cost": 0.0,
        "due_topic_watches": 0,
        "topic_spend_rollups": [],
        "source_spend_rollups": [],
        "cost_warnings": [],
        "budget_messages": [],
    }
    base.update(overrides)
    return base


def test_dashboard_metric_omits_note_line_when_note_is_empty() -> None:
    panel = _dashboard._dashboard_metric("Topics", "3")
    assert panel.title == "Topics"
    assert panel.renderable == "[bold]3[/bold]"


def test_show_plain_changes_handles_missing_trend_and_artifact_fallback(monkeypatch) -> None:
    stream = _console_buffer(monkeypatch, is_terminal=False, width=80)
    snap_with_change = _empty_snapshot(
        topic_changes=[("ai", "+1 video")],
        topic_trends={},
    )
    _dashboard._show_plain_changes(snap_with_change)
    out = stream.getvalue()
    assert "ai: +1 video" in out
    assert "trend:" not in out

    stream2 = _console_buffer(monkeypatch, is_terminal=False, width=80)
    snap_with_artifact = _empty_snapshot(
        topic_changes=[],
        recent_artifacts=[(datetime(2026, 6, 2, 12, 0), "report", "ai")],
    )
    _dashboard._show_plain_changes(snap_with_artifact)
    out2 = stream2.getvalue()
    assert "report: ai" in out2
    assert "No recent synthesis/report artifacts detected" not in out2


def test_show_dashboard_first_run_when_snapshot_is_empty(monkeypatch) -> None:
    stream = _console_buffer(monkeypatch, is_terminal=True, width=160)
    monkeypatch.setattr(_dashboard, "_get_version", lambda: "1.2.3")
    monkeypatch.setattr(_dashboard, "get_config", lambda: SimpleNamespace())
    monkeypatch.setattr(_dashboard, "_dashboard_snapshot", lambda _cfg: _empty_snapshot())

    _dashboard._show_dashboard()

    out = stream.getvalue()
    assert "First-Time Setup" in out
    assert "distill --cost-mode no-metered init" in out


def test_show_dashboard_rich_empty_collections_and_watch_state_warning(monkeypatch) -> None:
    """Rich terminal dashboard with only cost entries triggers empty-section and fresh-start branches."""
    stream = _console_buffer(monkeypatch, is_terminal=True, width=160)
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(_dashboard, "_get_version", lambda: "1.2.3")
    monkeypatch.setattr(_dashboard, "get_config", lambda: SimpleNamespace())
    snap = _empty_snapshot(
        all_cost_entries=[{"actual_cost": 0.5}],
        recent_runs=[],
        recent_spend=0.0,
        recent_artifacts=[],
        topic_changes=[],
    )
    monkeypatch.setattr(_dashboard, "_dashboard_snapshot", lambda _cfg: snap)

    _dashboard._show_dashboard()

    out = stream.getvalue()
    assert "No topics yet" in out
    assert "No channel watches configured" in out
    assert "No topic watches configured" in out
    assert "No runs logged yet" in out
    assert "No recent synthesis/report artifacts detected" in out
    assert "No recent synthesis or reports yet" in out
    assert "No recurring watches configured yet" in out
    assert "Create a fresh stay-current topic" in out


def test_show_dashboard_rich_compact_lists_artifact_changes_and_clean_status(monkeypatch) -> None:
    """Rich terminal dashboard with <=5 watches, <=6 topics, artifact fallback, and zero warnings."""
    stream = _console_buffer(monkeypatch, is_terminal=True, width=160)
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(_dashboard, "_get_version", lambda: "1.2.3")
    monkeypatch.setattr(_dashboard, "get_config", lambda: SimpleNamespace())
    snap = _empty_snapshot(
        lib=SimpleNamespace(
            config=SimpleNamespace(library_dir=Path("library")),
            get_channels=lambda _topic: _channels(1),
        ),
        topics=["ai", "systems"],
        watchlist=[_watch("watch1", "ai")],
        topic_watchlist=[_topic_watch("tw1", "ai")],
        total_channels=1,
        recent_artifacts=[(datetime(2026, 6, 2, 14, 30), "brief", "ai")],
        topic_changes=[],
    )
    monkeypatch.setattr(_dashboard, "_dashboard_snapshot", lambda _cfg: snap)

    _dashboard._show_dashboard()

    out = stream.getvalue()
    assert "ai" in out
    assert "more" not in out
    assert "brief" in out
    assert "No immediate issues detected from the latest run logs" in out


def test_show_dashboard_rich_topic_change_without_trend(monkeypatch) -> None:
    stream = _console_buffer(monkeypatch, is_terminal=True, width=160)
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(_dashboard, "_get_version", lambda: "1.2.3")
    monkeypatch.setattr(_dashboard, "get_config", lambda: SimpleNamespace())
    snap = _empty_snapshot(
        topics=["ai"],
        watchlist=[_watch("watch1", "ai")],
        topic_changes=[("ai", "+1 page")],
        topic_trends={},
    )
    monkeypatch.setattr(_dashboard, "_dashboard_snapshot", lambda _cfg: snap)

    _dashboard._show_dashboard()

    out = stream.getvalue()
    assert "+1 page" in out
    assert "trend:" not in out


def test_show_dashboard_dispatches_terminal_and_json_modes(monkeypatch) -> None:
    called: list[str] = []
    monkeypatch.setattr("distill.commands._json.json_mode_active", lambda: False)
    monkeypatch.setattr(_dashboard, "_show_dashboard", lambda: called.append("terminal"))

    _dashboard.show_dashboard()
    assert called == ["terminal"]

    emitted: list[dict[str, object]] = []
    sentinel_config = SimpleNamespace(tag="cfg")
    snap = _empty_snapshot(topics=["ai"])
    monkeypatch.setattr("distill.commands._json.json_mode_active", lambda: True)
    monkeypatch.setattr("distill.commands._json.emit_json", lambda data: emitted.append(data))
    monkeypatch.setattr(_dashboard, "_get_version", lambda: "9.9.9")
    monkeypatch.setattr(_dashboard, "get_config", lambda: sentinel_config)
    monkeypatch.setattr(
        _dashboard,
        "_shared_dashboard_snapshot",
        lambda cfg: snap if cfg is sentinel_config else _empty_snapshot(),
    )

    _dashboard.show_dashboard()

    assert len(emitted) == 1
    assert emitted[0]["schema_version"] == "dashboard.v2"
    assert emitted[0]["version"] == "9.9.9"
    assert emitted[0]["first_run"] is False


def test_render_dashboard_html_without_trend_and_clean_attention_with_runs() -> None:
    snap = _empty_snapshot(
        topics=["ai"],
        topic_changes=[("ai", "+2 papers")],
        topic_trends={},
        recent_runs=[
            {
                "timestamp": "2026-06-02T09:00:00",
                "command": "papers",
                "actual_cost": 0.1,
                "elapsed_seconds": 3.0,
            }
        ],
    )

    html = _dashboard.render_dashboard_html("1.0.0", snap)

    assert "ai: +2 papers" in html
    assert "No immediate issues from the latest run logs" in html
