"""Durability and lost-reply reconciliation tests for MCP ``generate_report``."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from mcp import Client

from distill.config import DistillConfig
from distill.mcp._report_runs import (
    DEFAULT_REPORT_RUN_TTL_SECONDS,
    ReportRunRecord,
    begin_or_reconcile_report_run,
    read_report_run,
    request_cancel_report_run,
    settle_report_run,
    validate_idempotency_key,
)
from distill.mcp.results import CostSummary
from distill.mcp.server import LEAN_MCP_TOOLS, mcp
from distill.mcp.tools.reports import generate_report
from distill.pipeline.costs import BudgetExceededError, CostTracker, TokenUsage


def _config(tmp_path: Path, *, read_only: bool = False) -> DistillConfig:
    return DistillConfig(
        gemini_api_key="test-key",
        distill_output_dir=tmp_path / "library",
        distill_mcp_read_only=read_only,
    )


def _cost() -> CostSummary:
    return CostSummary(
        total_cost=0.12,
        total_input_tokens=1000,
        total_output_tokens=500,
        calls=2,
    )


def test_validate_idempotency_key_accepts_safe_charset_and_rejects_bad_keys() -> None:
    assert validate_idempotency_key("req-2026.12:abc_1") == "req-2026.12:abc_1"
    for bad in ("", "has space", "../escape", "a" * 129, "key/with/slash", " lead"):
        with pytest.raises(ValueError, match="idempotency_key"):
            validate_idempotency_key(bad)


def test_ledger_lifecycle_replay_conflict_lost_reply_expiry_and_cancel(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    assert read_report_run(lib, idempotency_key="missing") is None
    assert request_cancel_report_run(lib, idempotency_key="missing") is None

    action, rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="ai",
        channel=None,
        profile="accordion",
        now=100.0,
        ttl_seconds=60.0,
    )
    assert action == "start"
    assert rec.state == "running"
    assert read_report_run(lib, idempotency_key="run-1") == rec
    assert request_cancel_report_run(lib, idempotency_key="missing") is None

    # Lost reply while still running returns unknown and never restarts.
    action2, rec2 = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="ai",
        channel=None,
        profile="accordion",
        now=105.0,
    )
    assert action2 == "unknown"
    assert rec2.run_id == rec.run_id

    # Same key with different request tuple returns conflict without mutating.
    conflict_action, conflict_rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="other",
        channel=None,
        profile="accordion",
        now=106.0,
    )
    assert conflict_action == "conflict"
    assert conflict_rec.run_id == rec.run_id
    assert conflict_rec.state == "running"

    # Unknown run_id cannot settle someone else's record.
    with pytest.raises(ValueError, match="Unknown MCP report run_id"):
        settle_report_run(lib, idempotency_key="run-1", run_id="wrong", state="completed")

    # Cooperative cancel sets flag while keeping state running; completion wins truthfully.
    cancel_state, cancel_rec = request_cancel_report_run(
        lib,
        idempotency_key="run-1",
        cooperative=True,
        now=110.0,
    ) or ("", rec)
    assert cancel_state == "running"
    assert cancel_rec.cancellation_requested is True

    settled = settle_report_run(
        lib,
        idempotency_key="run-1",
        run_id=rec.run_id,
        state="completed",
        words=3,
        characters=15,
        report_preview="done report ok.",
        artifact_sha256="abc123",
        cost=_cost(),
        now=115.0,
    )
    assert settled.state == "completed"
    assert settled.cancellation_requested is True
    assert settled.cost == _cost()

    # Double settle and late cancellation do not clobber settled completion.
    re_settled = settle_report_run(
        lib,
        idempotency_key="run-1",
        run_id=rec.run_id,
        state="failed",
        error="late error",
        now=116.0,
    )
    assert re_settled.state == "completed"
    late_cancel = request_cancel_report_run(lib, idempotency_key="run-1", now=117.0)
    assert late_cancel is not None
    assert late_cancel[0] == "completed"

    # Replay before expiry returns retained completion.
    replay_action, replay_rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="ai",
        channel=None,
        profile="accordion",
        now=120.0,
    )
    assert replay_action == "replayed"
    assert replay_rec.report_preview == "done report ok."

    # Expiry transitions terminal record once and stays expired thereafter.
    exp_action, exp_rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="ai",
        channel=None,
        profile="accordion",
        now=161.0,
    )
    assert exp_action == "expired"
    assert exp_rec.state == "expired"

    exp_action2, exp_rec2 = begin_or_reconcile_report_run(
        lib,
        idempotency_key="run-1",
        topic="ai",
        channel=None,
        profile="accordion",
        now=200.0,
    )
    assert exp_action2 == "expired"
    assert exp_rec2.state == "expired"


def test_immediate_cancel_transitions_running_record_to_cancelled(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    action, rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="cancel-now",
        topic="ai",
        channel="ch1",
        profile="corpus-report",
        now=10.0,
        ttl_seconds=DEFAULT_REPORT_RUN_TTL_SECONDS,
    )
    assert action == "start"
    cancelled = request_cancel_report_run(lib, idempotency_key="cancel-now", now=12.0)
    assert cancelled is not None
    assert cancelled[0] == "cancelled"
    assert cancelled[1].cancellation_requested is True
    assert cancelled[1].run_id == rec.run_id

    retry_action, retry_rec = begin_or_reconcile_report_run(
        lib,
        idempotency_key="cancel-now",
        topic="ai",
        channel="ch1",
        profile="corpus-report",
        now=13.0,
    )
    assert retry_action == "cancelled"
    assert retry_rec.state == "cancelled"


def test_legacy_call_without_idempotency_key_stays_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    with patch("distill.mcp.tools.reports.run_report", return_value="Hello world") as mock_run:
        first = generate_report(topic="ai")
        second = generate_report(topic="ai")
    assert mock_run.call_count == 2
    assert first.outcome == "ok"
    assert first.reason == "complete"
    assert first.data is not None
    assert first.data.run_id == ""
    assert first.data.run_state == ""
    assert second.outcome == "ok"
    assert not (config.library_dir / ".distill" / "mcp_report_runs").exists()


def test_generate_report_keyed_replay_and_pre_ledger_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ro_config = _config(tmp_path, read_only=True)
    monkeypatch.setattr("distill.mcp.server._config", lambda: ro_config)
    ro_result = generate_report(topic="ai", idempotency_key="ro-key")
    assert ro_result.outcome == "refused"
    assert ro_result.reason == "read_only"
    assert not (ro_config.library_dir / ".distill" / "mcp_report_runs").exists()

    config = _config(tmp_path)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    bad_key = generate_report(topic="ai", idempotency_key="bad key with spaces")
    assert bad_key.outcome == "refused"
    assert bad_key.reason == "invalid_input"

    bad_profile = generate_report(topic="ai", profile="unknown-profile", idempotency_key="k-bad")
    assert bad_profile.outcome == "error"
    assert read_report_run(config.library_dir, idempotency_key="k-bad") is None

    no_gem = DistillConfig(gemini_api_key="", distill_output_dir=tmp_path / "library")
    monkeypatch.setattr("distill.mcp.server._config", lambda: no_gem)
    missing_key = generate_report(topic="ai", profile="accordion", idempotency_key="k-nokey")
    assert missing_key.outcome == "error"
    assert read_report_run(no_gem.library_dir, idempotency_key="k-nokey") is None

    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    with patch("distill.mcp.tools.reports.run_report", return_value="Generated body") as mock_run:
        first = generate_report(topic="ai", idempotency_key="k-replay")
        second = generate_report(topic="ai", idempotency_key="k-replay")
    assert mock_run.call_count == 1
    assert first.outcome == "ok"
    assert first.reason == "complete"
    assert first.data is not None
    assert first.data.run_id != ""
    assert first.data.run_state == "completed"

    assert second.outcome == "ok"
    assert second.reason == "replayed"
    assert second.data is not None
    assert second.data.run_id == first.data.run_id
    assert second.data.report == first.data.report

    # Reusing key for a different topic refuses with conflict.
    conflict = generate_report(topic="other", idempotency_key="k-replay")
    assert conflict.outcome == "refused"
    assert conflict.reason == "conflict"


def test_generate_report_denied_failed_empty_cancelled_and_expired_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)

    # Budget refusal settles denied before write_tool wraps it.
    def _over_budget(**kwargs: object) -> str:
        tracker = kwargs["tracker"]
        assert isinstance(tracker, CostTracker)
        tracker.record(
            TokenUsage(
                call_type="report",
                prompt_tokens=1000,
                completion_tokens=100,
                model="gemini-3.8-flash",
            )
        )
        raise BudgetExceededError(spent=1.5, budget=1.0)

    with patch("distill.mcp.tools.reports.run_report", side_effect=_over_budget) as mock_budget:
        first_budget = generate_report(topic="ai", idempotency_key="k-budget")
        retry_budget = generate_report(topic="ai", idempotency_key="k-budget")
        unkeyed_budget = generate_report(topic="ai")
    assert mock_budget.call_count == 2
    assert first_budget.outcome == "refused"
    assert first_budget.reason == "budget_exceeded"
    assert retry_budget.outcome == "refused"
    assert retry_budget.reason == "denied"
    assert unkeyed_budget.outcome == "refused"
    assert unkeyed_budget.reason == "budget_exceeded"

    # Runtime exception settles failed; retry returns retained failed without rerun.
    with patch("distill.mcp.tools.reports.run_report", side_effect=RuntimeError("boom")) as m_fail:
        first_fail = generate_report(topic="ai", idempotency_key="k-fail")
        retry_fail = generate_report(topic="ai", idempotency_key="k-fail")
    assert m_fail.call_count == 1
    assert first_fail.outcome == "error"
    assert first_fail.data is not None
    assert first_fail.data.run_state == "failed"
    assert retry_fail.outcome == "error"
    assert retry_fail.reason == "failed"

    # Empty output settles failed; retry returns retained failed.
    with patch("distill.mcp.tools.reports.run_report", return_value="") as mock_empty:
        first_empty = generate_report(topic="ai", idempotency_key="k-empty")
        retry_empty = generate_report(topic="ai", idempotency_key="k-empty")
    assert mock_empty.call_count == 1
    assert first_empty.outcome == "error"
    assert first_empty.reason == "failed"
    assert retry_empty.outcome == "error"
    assert retry_empty.reason == "failed"

    # Legacy unkeyed exception + empty paths return cleanly without ledger records.
    with patch("distill.mcp.tools.reports.run_report", side_effect=RuntimeError("boom2")):
        unkeyed_fail = generate_report(topic="ai")
    assert unkeyed_fail.outcome == "error"
    assert unkeyed_fail.data is None

    with patch("distill.mcp.tools.reports.run_report", return_value=""):
        unkeyed_empty = generate_report(topic="ai")
    assert unkeyed_empty.outcome == "error"
    assert unkeyed_empty.data is not None
    assert unkeyed_empty.data.run_state == ""

    # Lost reply (running), cancelled, and expired retained states over generate_report.
    now_ts = time.time()
    begin_or_reconcile_report_run(
        config.library_dir,
        idempotency_key="k-unknown",
        topic="ai",
        channel=None,
        profile="accordion",
        now=now_ts,
    )
    mock_never = MagicMock(side_effect=AssertionError("must not execute"))
    with patch("distill.mcp.tools.reports.run_report", mock_never):
        unknown_res = generate_report(topic="ai", idempotency_key="k-unknown")
        assert unknown_res.outcome == "degraded"
        assert unknown_res.reason == "unknown"

        request_cancel_report_run(config.library_dir, idempotency_key="k-unknown", now=now_ts + 1.0)
        cancelled_res = generate_report(topic="ai", idempotency_key="k-unknown")
        assert cancelled_res.outcome == "refused"
        assert cancelled_res.reason == "cancelled"

        _, exp_rec = begin_or_reconcile_report_run(
            config.library_dir,
            idempotency_key="k-expired",
            topic="ai",
            channel=None,
            profile="accordion",
            now=1.0,
            ttl_seconds=1.0,
        )
        settle_report_run(
            config.library_dir,
            idempotency_key="k-expired",
            run_id=exp_rec.run_id,
            state="completed",
            report_preview="old",
            now=1.5,
        )
        expired_res = generate_report(topic="ai", idempotency_key="k-expired")
        assert expired_res.outcome == "refused"
        assert expired_res.reason == "expired"


def test_cross_process_recovery_and_mcp_wire_is_error_semantics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    with patch("distill.mcp.tools.reports.run_report", return_value="Saved report text"):
        first = generate_report(topic="ai", idempotency_key="k-cross-proc")
    assert first.outcome == "ok"
    assert first.data is not None

    # Fresh Python process reads the exact retained ledger record.
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; "
                "from distill.mcp._report_runs import read_report_run; "
                f"rec = read_report_run(Path({str(config.library_dir)!r}), "
                "idempotency_key='k-cross-proc'); "
                "print(rec.model_dump_json() if rec else '')"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    recovered = ReportRunRecord.model_validate_json(probe.stdout.strip())
    assert recovered.run_id == first.data.run_id
    assert recovered.state == "completed"
    assert recovered.report_preview == first.data.report

    # Wire-level MCP call confirms is_error=True on conflict / invalid_input and lean untouched.
    async def _wire() -> None:
        async with Client(mcp) as client:
            conflict_res = await client.call_tool(
                "generate_report",
                {"topic": "different", "idempotency_key": "k-cross-proc"},
            )
            assert conflict_res.is_error is True
            assert json.loads(conflict_res.content[0].text)["reason"] == "conflict"  # type: ignore[union-attr]

            bad_res = await client.call_tool(
                "generate_report",
                {"topic": "ai", "idempotency_key": "bad space"},
            )
            assert bad_res.is_error is True
            assert json.loads(bad_res.content[0].text)["reason"] == "invalid_input"  # type: ignore[union-attr]

    asyncio.run(_wire())

    monkeypatch.setenv("DISTILL_MCP_PROFILE", "lean")
    lean_tools = asyncio.run(mcp.list_tools())
    assert {t.name for t in lean_tools} == LEAN_MCP_TOOLS
    assert "generate_report" not in {t.name for t in lean_tools}
