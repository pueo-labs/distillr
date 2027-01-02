# pyright: strict
"""Adapt usage trackers into per-call sinks and pre-call admission controls."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import cast

from distill.llm.types import UsageTracker
from distill.llm.usage import (
    LLMUsageAttempt,
    UsageAttemptAuthorizer,
    UsageAttemptBatchSink,
    UsageAttemptReservation,
    UsageAttemptSink,
)


def usage_admission(
    usage_tracker: UsageTracker | None,
    *,
    call_type: str,
) -> tuple[UsageAttemptAuthorizer | None, UsageAttemptReservation | None]:
    """Build strict pre-call controls only when a tracker carries a budget."""

    if usage_tracker is None or getattr(usage_tracker, "budget_limit", None) is None:
        return None, None
    raw_authorize: object = getattr(usage_tracker, "authorize_attempt", None)
    raw_reserve: object = getattr(usage_tracker, "reserve_attempt", None)
    if not callable(raw_authorize) or not callable(raw_reserve):
        raise TypeError(
            "a budget-carrying usage tracker must implement attempt authorization and reservation"
        )
    authorize_method = cast(Callable[..., None], raw_authorize)
    reserve_method = cast(Callable[..., AbstractContextManager[None]], raw_reserve)

    def authorize(attempt: LLMUsageAttempt) -> None:
        authorize_method(attempt, call_type=call_type)

    def reserve(attempt: LLMUsageAttempt) -> AbstractContextManager[None]:
        return reserve_method(attempt, call_type=call_type)

    return authorize, reserve


def usage_sinks(
    usage_tracker: UsageTracker | None,
    *,
    call_type: str,
) -> tuple[UsageAttemptSink | None, UsageAttemptBatchSink | None]:
    """Build one-call sinks that deliver each identified attempt once."""

    if usage_tracker is None:
        return None, None
    emitted_attempt_ids: set[str] = set()

    def record_one(attempt: LLMUsageAttempt) -> None:
        if attempt.attempt_id and attempt.attempt_id in emitted_attempt_ids:
            return
        if attempt.attempt_id:
            emitted_attempt_ids.add(attempt.attempt_id)
        usage_tracker.record_attempt(attempt, call_type=call_type)

    def record_batch(attempts: tuple[LLMUsageAttempt, ...]) -> None:
        pending: list[LLMUsageAttempt] = []
        for attempt in attempts:
            if attempt.attempt_id and attempt.attempt_id in emitted_attempt_ids:
                continue
            if attempt.attempt_id:
                emitted_attempt_ids.add(attempt.attempt_id)
            pending.append(attempt)
        if pending:
            usage_tracker.record_attempts(tuple(pending), call_type=call_type)

    return record_one, record_batch
