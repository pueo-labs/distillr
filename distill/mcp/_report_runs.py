# pyright: strict
"""Durable request/run identity and lost-reply reconciliation for MCP reports.

Provides a confined, cross-process ledger under
``<library>/.distill/mcp_report_runs/`` keyed by caller-supplied
``idempotency_key``. A retry after a lost reply returns the retained terminal
outcome or ``unknown`` for an in-flight run without launching a second report.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel

from distill.library.confined_state import (
    atomic_write_confined_text,
    confined_state_lock_path,
    read_confined_state_text,
)
from distill.library.locking import exclusive_path_lock
from distill.mcp.results import CostSummary

ReportRunState = Literal[
    "accepted",
    "running",
    "completed",
    "failed",
    "denied",
    "cancelled",
    "expired",
    "unknown",
]
ReportRunTerminalState = Literal["completed", "failed", "denied", "cancelled"]
ReportRunAction = Literal[
    "start",
    "replayed",
    "unknown",
    "conflict",
    "failed",
    "denied",
    "cancelled",
    "expired",
]

TERMINAL_REPORT_RUN_STATES: frozenset[str] = frozenset(
    {"completed", "failed", "denied", "cancelled", "expired"}
)
DEFAULT_REPORT_RUN_TTL_SECONDS: float = 86_400.0
MAX_REPORT_PREVIEW_CHARS: int = 6_000

_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_LOCK_PURPOSE = "mcp-report-runs"
_LOCK_TIMEOUT_SECONDS = 10.0
_MAX_RECORD_BYTES = 64 * 1024
_RUN_DIR_PARTS = (".distill", "mcp_report_runs")


class ReportRunRecord(BaseModel):
    """Persisted ledger record for one keyed MCP ``generate_report`` request."""

    run_id: str
    idempotency_key: str
    request_fingerprint: str
    state: ReportRunState
    created_at: float
    updated_at: float
    expires_at: float
    profile: str
    words: int = 0
    characters: int = 0
    report_preview: str = ""
    artifact_path: str = ""
    artifact_sha256: str = ""
    cost: CostSummary | None = None
    error: str = ""
    cancellation_requested: bool = False


def validate_idempotency_key(idempotency_key: str) -> str:
    """Validate caller-supplied idempotency key syntax before hashing."""
    if not _KEY_PATTERN.fullmatch(idempotency_key):
        raise ValueError("idempotency_key must be 1 to 128 characters using only [A-Za-z0-9._:-].")
    return idempotency_key


def report_request_fingerprint(*, topic: str, channel: str | None, profile: str) -> str:
    """Compute canonical SHA-256 fingerprint for a report request tuple."""
    canonical = json.dumps(
        {"channel": channel, "profile": profile, "topic": topic},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _record_path(library_dir: Path, idempotency_key: str) -> Path:
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    return library_dir.joinpath(*_RUN_DIR_PARTS, f"{digest}.json")


def _ensure_library_root(library_dir: Path) -> None:
    if not library_dir.exists() and not library_dir.is_symlink():
        library_dir.mkdir(parents=True, exist_ok=True)


def _load_record(path: Path, library_dir: Path) -> ReportRunRecord | None:
    raw = read_confined_state_text(path, library_dir, max_bytes=_MAX_RECORD_BYTES)
    if raw is None:
        return None
    return ReportRunRecord.model_validate_json(raw)


def _save_record(path: Path, library_dir: Path, record: ReportRunRecord) -> None:
    atomic_write_confined_text(path, record.model_dump_json(), library_dir)


def _classify_existing(
    existing: ReportRunRecord,
    *,
    fingerprint: str,
    current_time: float,
    path: Path,
    library_dir: Path,
) -> tuple[ReportRunAction, ReportRunRecord]:
    if existing.request_fingerprint != fingerprint:
        return "conflict", existing
    if existing.state in TERMINAL_REPORT_RUN_STATES and current_time >= existing.expires_at:
        if existing.state != "expired":
            expired = existing.model_copy(update={"state": "expired", "updated_at": current_time})
            _save_record(path, library_dir, expired)
            return "expired", expired
        return "expired", existing
    if existing.state == "completed":
        return "replayed", existing
    if existing.state in {"accepted", "running"}:
        return "unknown", existing
    return cast("ReportRunAction", existing.state), existing


def begin_or_reconcile_report_run(
    library_dir: Path,
    *,
    idempotency_key: str,
    topic: str,
    channel: str | None,
    profile: str,
    now: float | None = None,
    ttl_seconds: float = DEFAULT_REPORT_RUN_TTL_SECONDS,
) -> tuple[ReportRunAction, ReportRunRecord]:
    """Claim a new keyed report run or return the retained reconciliation state."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = report_request_fingerprint(topic=topic, channel=channel, profile=profile)
    current_time = time.time() if now is None else now
    _ensure_library_root(library_dir)
    path = _record_path(library_dir, key)
    lock_path = confined_state_lock_path(path, library_dir, _LOCK_PURPOSE)

    with exclusive_path_lock(
        lock_path,
        timeout_seconds=_LOCK_TIMEOUT_SECONDS,
        timeout_message="Timed out locking MCP report run ledger.",
    ):
        existing = _load_record(path, library_dir)
        if existing is not None:
            return _classify_existing(
                existing,
                fingerprint=fingerprint,
                current_time=current_time,
                path=path,
                library_dir=library_dir,
            )
        record = ReportRunRecord(
            run_id=uuid.uuid4().hex,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            state="running",
            created_at=current_time,
            updated_at=current_time,
            expires_at=current_time + max(0.0, ttl_seconds),
            profile=profile,
        )
        _save_record(path, library_dir, record)
        return "start", record


def settle_report_run(
    library_dir: Path,
    *,
    idempotency_key: str,
    run_id: str,
    state: ReportRunTerminalState,
    words: int = 0,
    characters: int = 0,
    report_preview: str = "",
    artifact_path: str = "",
    artifact_sha256: str = "",
    cost: CostSummary | None = None,
    error: str = "",
    now: float | None = None,
) -> ReportRunRecord:
    """Persist the authoritative terminal outcome for an active report run.

    If a cooperative cancellation was requested while the report finished,
    completion still wins truthfully so the artifact and actual spend remain
    recorded rather than claiming refunded spend.
    """
    key = validate_idempotency_key(idempotency_key)
    current_time = time.time() if now is None else now
    path = _record_path(library_dir, key)
    lock_path = confined_state_lock_path(path, library_dir, _LOCK_PURPOSE)

    with exclusive_path_lock(
        lock_path,
        timeout_seconds=_LOCK_TIMEOUT_SECONDS,
        timeout_message="Timed out locking MCP report run ledger.",
    ):
        existing = _load_record(path, library_dir)
        if existing is None or existing.run_id != run_id:
            raise ValueError(f"Unknown MCP report run_id '{run_id}' for idempotency key.")
        if existing.state in TERMINAL_REPORT_RUN_STATES:
            return existing
        updated = existing.model_copy(
            update={
                "state": state,
                "updated_at": current_time,
                "words": words,
                "characters": characters,
                "report_preview": report_preview[:MAX_REPORT_PREVIEW_CHARS],
                "artifact_path": artifact_path,
                "artifact_sha256": artifact_sha256,
                "cost": cost,
                "error": error,
            }
        )
        _save_record(path, library_dir, updated)
        return updated


def request_cancel_report_run(
    library_dir: Path,
    *,
    idempotency_key: str,
    cooperative: bool = False,
    now: float | None = None,
) -> tuple[ReportRunState, ReportRunRecord] | None:
    """Record a cancellation request without clobbering settled completions."""
    key = validate_idempotency_key(idempotency_key)
    current_time = time.time() if now is None else now
    path = _record_path(library_dir, key)
    if not library_dir.exists():
        return None
    lock_path = confined_state_lock_path(path, library_dir, _LOCK_PURPOSE)

    with exclusive_path_lock(
        lock_path,
        timeout_seconds=_LOCK_TIMEOUT_SECONDS,
        timeout_message="Timed out locking MCP report run ledger.",
    ):
        existing = _load_record(path, library_dir)
        if existing is None:
            return None
        if existing.state in TERMINAL_REPORT_RUN_STATES:
            return existing.state, existing
        next_state: ReportRunState = existing.state if cooperative else "cancelled"
        error_msg = existing.error if cooperative else "Report run cancelled before completion."
        updated = existing.model_copy(
            update={
                "state": next_state,
                "updated_at": current_time,
                "cancellation_requested": True,
                "error": error_msg,
            }
        )
        _save_record(path, library_dir, updated)
        return updated.state, updated


def read_report_run(library_dir: Path, *, idempotency_key: str) -> ReportRunRecord | None:
    """Read one persisted report run record without mutating state."""
    key = validate_idempotency_key(idempotency_key)
    if not library_dir.exists():
        return None
    return _load_record(_record_path(library_dir, key), library_dir)
