"""Branch coverage tests for distill.library.state."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from distill.config import DistillConfig
from distill.library import state as state_mod
from distill.library.state import (
    ChannelState,
    Library,
    WatchEntry,
    _bool,
    _float,
    _int,
    _load_state,
    _next_corrupt_backup,
    _str_or_none,
    _validated_budget,
)


def test_watch_entry_active_instructions_requires_approval() -> None:
    unapproved = WatchEntry(
        url="https://www.youtube.com/@Alpha",
        name="Alpha",
        topic="ai",
        instructions="focus on evals",
        instructions_approved=False,
    )
    approved = WatchEntry(
        url="https://www.youtube.com/@Alpha",
        name="Alpha",
        topic="ai",
        instructions="focus on evals",
        instructions_approved=True,
    )
    assert unapproved.active_instructions == ""
    assert approved.active_instructions == "focus on evals"


def test_boundary_coercion_helpers() -> None:
    assert _int(5, 10) == 5
    assert _int(True, 10) == 10
    assert _int("bad", 10) == 10

    assert _float(True, 1.5) == 1.5
    assert _float("2.5", 1.5) == 1.5
    assert _float(-1.0, 1.5) == 1.5
    assert _float(math.inf, 1.5) == 1.5
    assert _float(math.nan, 1.5) == 1.5
    assert _float(3, 1.5) == 3.0
    assert _float(2.25, 1.5) == 2.25

    assert _bool(True, False) is True
    assert _bool("yes", False) is False

    assert _str_or_none("ok") == "ok"
    assert _str_or_none(123) is None

    assert _validated_budget(0, field_name="max_run_cost") == 0.0
    assert _validated_budget(4.5, field_name="max_run_cost") == 4.5
    for bad in (True, "5.0", -0.1, math.inf, math.nan):
        with pytest.raises(ValueError, match="finite non-negative"):
            _validated_budget(bad, field_name="max_run_cost")


def test_next_corrupt_backup_raises_when_all_slots_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_mod, "_MAX_CORRUPT_BACKUPS", 2)
    target = tmp_path / "library.json"
    target.write_text("{}", encoding="utf-8")
    (tmp_path / "library.json.bak").write_text("0", encoding="utf-8")
    (tmp_path / "library.json.bak.1").write_text("1", encoding="utf-8")

    with pytest.raises(OSError, match="No free corrupt-state backup slot"):
        _next_corrupt_backup(target)


def test_load_state_locked_recheck_handles_deleted_or_repaired_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")

    # 1. Unlocked read raises ValueError, locked recheck sees FileNotFoundError -> empty.
    calls_deleted = {"n": 0}

    def _read_then_missing(_path: Path) -> object:
        calls_deleted["n"] += 1
        if calls_deleted["n"] == 1:
            raise ValueError("transient partial write")
        raise FileNotFoundError("removed concurrently")

    monkeypatch.setattr(state_mod, "_read_state_json", _read_then_missing)
    loaded_missing = _load_state(path, parse=lambda raw: raw, empty=lambda: {"empty": True})
    assert loaded_missing == {"empty": True}

    # 2. Unlocked read raises ValueError, locked recheck succeeds -> returns parsed state.
    calls_repaired = {"n": 0}

    def _read_then_valid(_path: Path) -> object:
        calls_repaired["n"] += 1
        if calls_repaired["n"] == 1:
            raise ValueError("transient partial write")
        return {"repaired": True}

    monkeypatch.setattr(state_mod, "_read_state_json", _read_then_valid)
    loaded_repaired = _load_state(path, parse=lambda raw: raw, empty=lambda: {"empty": True})
    assert loaded_repaired == {"repaired": True}


def test_library_mutate_recovers_corrupt_utf8_json_text(config: DistillConfig) -> None:
    lib = Library(config)
    assert lib.add_channel("ai", "https://www.youtube.com/@First", "First") is True
    lib.library_file.write_text("{broken json", encoding="utf-8")

    assert lib.add_channel("ml", "https://www.youtube.com/@Second", "Second") is True
    assert lib.get_topics() == ["ml"]
    assert lib.library_file.with_suffix(".json.bak").read_text(encoding="utf-8") == "{broken json"


def test_library_remove_channel_invalid_url_and_find_channel(config: DistillConfig) -> None:
    lib = Library(config)
    assert lib.remove_channel("ai", "https://example.com/not-youtube") is False

    assert lib.add_channel("ai", "https://www.youtube.com/@Alpha", "Alpha") is True
    assert lib.add_channel("ml", "https://www.youtube.com/@Beta", "Beta") is True

    found = lib.find_channel("beta")
    assert found is not None
    assert found.name == "Beta"
    assert found.topic == "ml"
    assert lib.find_channel("missing") is None


def test_library_corpus_discovery_handles_oserrors(
    config: DistillConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = Library(config)
    assert lib.add_channel("ai", "https://www.youtube.com/@Alpha", "Alpha") is True

    # Missing topics directory triggers iterdir OSError branch cleanly.
    config_empty = DistillConfig(distill_output_dir=config.library_dir / "nested_empty")
    lib_empty = Library(config_empty)
    assert lib_empty.get_corpus_topics() == []
    assert lib_empty.get_corpus_channel_names("ai") == []

    # Prepare topic & channel directories, then make one child raise OSError on is_dir().
    topics_dir = config.topics_dir()
    flaky_topic = topics_dir / "flaky_topic"
    flaky_topic.mkdir(parents=True, exist_ok=True)
    good_topic = topics_dir / "good_topic"
    good_topic.mkdir(parents=True, exist_ok=True)

    channels_dir = config.topic_dir("ai") / "channels"
    flaky_channel = channels_dir / "flaky_channel"
    flaky_channel.mkdir(parents=True, exist_ok=True)
    good_channel = channels_dir / "good_channel"
    good_channel.mkdir(parents=True, exist_ok=True)

    real_is_dir = Path.is_dir

    def _flaky_is_dir(self: Path) -> bool:
        if self in {flaky_topic, flaky_channel}:
            raise OSError("permission denied")
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", _flaky_is_dir)
    topics = lib.get_corpus_topics()
    assert "good_topic" in topics
    assert "flaky_topic" not in topics

    channel_names = lib.get_corpus_channel_names("ai")
    assert "good_channel" in channel_names
    assert "flaky_channel" not in channel_names


def test_library_watchlist_full_lifecycle(config: DistillConfig) -> None:
    lib = Library(config)

    with pytest.raises(ValueError, match="invalid YouTube channel URL"):
        lib.add_to_watchlist("https://example.com/bad", "Bad")

    # Add first watch entry (creates topic and channel).
    assert (
        lib.add_to_watchlist(
            "https://www.youtube.com/@FirstWatch",
            "FirstWatch",
            topic="watch",
            instructions="prioritize benchmarks",
            days=21,
        )
        is True
    )
    # Duplicate watchlist URL returns False.
    assert lib.add_to_watchlist("https://www.youtube.com/@FirstWatch", "FirstWatch") is False

    # Pre-register a channel in an existing topic, then add it to watchlist
    # (exercises existing topic + already-registered channel branches).
    assert lib.add_channel("watch", "https://www.youtube.com/@SecondWatch", "SecondWatch") is True
    assert (
        lib.add_to_watchlist(
            "https://www.youtube.com/@SecondWatch",
            "SecondWatch",
            topic="watch",
        )
        is True
    )

    entries = lib.get_watchlist()
    assert [e.name for e in entries] == ["FirstWatch", "SecondWatch"]
    assert entries[0].active_instructions == "prioritize benchmarks"
    assert entries[1].active_instructions == ""

    # Lookup (match on second entry after skipping first, plus miss).
    found = lib.get_watch_entry("secondwatch")
    assert found is not None and found.name == "SecondWatch"
    assert lib.get_watch_entry("unknown") is None

    # Update days (match on second entry + miss).
    assert lib.update_watch_days("secondwatch", 30) is True
    assert lib.update_watch_days("unknown", 30) is False
    updated = lib.get_watch_entry("SecondWatch")
    assert updated is not None and updated.days == 30

    # Update instructions (set non-empty, clear to empty, plus miss).
    assert lib.update_watch_instructions("secondwatch", "track releases") is True
    second = lib.get_watch_entry("SecondWatch")
    assert second is not None and second.active_instructions == "track releases"
    assert lib.update_watch_instructions("secondwatch", "") is True
    second_cleared = lib.get_watch_entry("SecondWatch")
    assert second_cleared is not None and second_cleared.instructions_approved is False
    assert lib.update_watch_instructions("unknown", "ignored") is False

    # Remove (hit and miss).
    assert lib.remove_from_watchlist("firstwatch") is True
    assert lib.remove_from_watchlist("firstwatch") is False
    assert [e.name for e in lib.get_watchlist()] == ["SecondWatch"]


def test_library_topic_watchlist_full_lifecycle(config: DistillConfig) -> None:
    lib = Library(config)

    with pytest.raises(ValueError, match="max_run_cost"):
        lib.add_to_topic_watchlist("bad", "q", max_run_cost=-1.0)
    with pytest.raises(ValueError, match="monthly_budget"):
        lib.add_to_topic_watchlist("bad", "q", monthly_budget=math.nan)

    assert (
        lib.add_to_topic_watchlist(
            "AlphaWatch",
            "agent evals",
            topic="evals",
            cadence="daily",
            days=3,
            limit=5,
            max_run_cost=1.5,
            monthly_budget=15.0,
        )
        is True
    )
    # Case-insensitive duplicate returns False.
    assert lib.add_to_topic_watchlist("alphawatch", "agent evals") is False

    assert lib.add_to_topic_watchlist("BetaWatch", "rag systems", topic="rag") is True

    entries = lib.get_topic_watchlist()
    assert [e.name for e in entries] == ["AlphaWatch", "BetaWatch"]

    # Lookup (second entry after skipping first, plus miss).
    beta = lib.get_topic_watch_entry("betawatch")
    assert beta is not None and beta.query == "rag systems"
    assert lib.get_topic_watch_entry("missing") is None

    # Field updates on second entry + misses.
    assert lib.update_topic_watch_days("betawatch", 14) is True
    assert lib.update_topic_watch_cadence("betawatch", "monthly") is True
    assert lib.update_topic_watch_ranking_mode("betawatch", "recent") is True
    assert lib.mark_topic_watch_run("betawatch", "2026-05-01T00:00:00Z") is True
    assert lib.set_topic_watch_paused("betawatch", True) is True
    assert lib.update_topic_watch_days("missing", 14) is False

    # Budget updates: run cost only, monthly only, both, miss, invalid.
    assert lib.update_topic_watch_budget("betawatch", max_run_cost=2.0) is True
    assert lib.update_topic_watch_budget("betawatch", monthly_budget=25.0) is True
    assert lib.update_topic_watch_budget("betawatch", max_run_cost=3.0, monthly_budget=30.0) is True
    assert lib.update_topic_watch_budget("missing", max_run_cost=1.0) is False
    with pytest.raises(ValueError, match="max_run_cost"):
        lib.update_topic_watch_budget("betawatch", max_run_cost=-2.0)

    updated = lib.get_topic_watch_entry("BetaWatch")
    assert updated is not None
    assert updated.days == 14
    assert updated.cadence == "monthly"
    assert updated.ranking_mode == "recent"
    assert updated.last_run_at == "2026-05-01T00:00:00Z"
    assert updated.paused is True
    assert updated.max_run_cost == 3.0
    assert updated.monthly_budget == 30.0

    # Reload from disk to exercise _watch_row and _topic_watch_row parsing on load.
    reloaded = Library(config)
    assert len(reloaded.get_topic_watchlist()) == 2

    # Remove (hit and miss).
    assert lib.remove_from_topic_watchlist("alphawatch") is True
    assert lib.remove_from_topic_watchlist("alphawatch") is False
    assert [e.name for e in lib.get_topic_watchlist()] == ["BetaWatch"]


def test_channel_state_branches_and_invalid_utf8_mutation_recovery(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"

    # Empty init.
    state = ChannelState(state_file)
    assert state.get_processed_count() == 0
    assert state.processed_video_ids() == []
    assert state.get_last_refresh() is None
    assert state.is_processed("dQw4w9WgXcQ") is False
    assert state.get_analysis_mode("dQw4w9WgXcQ") == "full"

    # Invalid video ID refused before write.
    with pytest.raises(ValueError, match="invalid YouTube video id"):
        state.mark_processed("bad?id=1", "Bad", "20260501")

    # Valid mark + reload exercises _parse_channel_state with populated dict.
    state.mark_processed("dQw4w9WgXcQ", "Title", "20260501", analysis_mode="scan")
    reloaded = ChannelState(state_file)
    assert reloaded.is_processed("dQw4w9WgXcQ") is True
    assert reloaded.get_analysis_mode("dQw4w9WgXcQ") == "scan"
    assert reloaded.get_processed_count() == 1
    assert reloaded.processed_video_ids() == ["dQw4w9WgXcQ"]
    assert reloaded.get_last_refresh() is not None

    # Corrupt JSON text created after load -> recovered inside update().
    state_file.write_text("{broken", encoding="utf-8")
    reloaded.mark_processed("abcdefghijk", "Recovered1", "20260502")
    assert reloaded.processed_video_ids() == ["abcdefghijk"]

    # Invalid UTF-8 bytes created after load -> recovered via recover_invalid().
    state_file.write_bytes(b"\xff\xfe")
    reloaded.mark_processed("lmnopqrstuv", "Recovered2", "20260503")
    assert reloaded.processed_video_ids() == ["lmnopqrstuv"]
    assert (tmp_path / "state.json.bak.1").read_bytes() == b"\xff\xfe"

    # Parse persisted file with both empty processed_videos and watchlist/topic_watchlist shapes.
    state_file.write_text(
        json.dumps({"processed_videos": {}, "last_refresh": None}),
        encoding="utf-8",
    )
    empty_reloaded = ChannelState(state_file)
    assert empty_reloaded.get_processed_count() == 0
    assert empty_reloaded.get_last_refresh() is None


def test_library_parses_persisted_watchlist_and_topic_watchlist_rows(config: DistillConfig) -> None:
    config.library_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "topics": {},
        "watchlist": [
            {
                "url": "https://www.youtube.com/@Persisted",
                "name": "Persisted",
                "topic": "watch",
                "added_at": "2026-05-01T00:00:00",
                "instructions": "note",
                "instructions_approved": True,
                "days": 10,
            }
        ],
        "topic_watchlist": [
            {
                "name": "PersistedTopic",
                "query": "llm evals",
                "topic": "evals",
                "days": 5,
                "max_run_cost": 2.5,
                "monthly_budget": 10.0,
                "paused": False,
            }
        ],
    }
    (config.library_dir / "library.json").write_text(json.dumps(payload), encoding="utf-8")
    lib = Library(config)
    assert len(lib.get_watchlist()) == 1
    assert lib.get_watchlist()[0].active_instructions == "note"
    assert len(lib.get_topic_watchlist()) == 1
    assert lib.get_topic_watchlist()[0].max_run_cost == 2.5
