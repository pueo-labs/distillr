# pyright: strict
"""MCP tools -- reports: generate_report, resynthesize_topic."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from distill.config import DistillConfig
from distill.llm.availability import model_available
from distill.llm.cost_policy import CostPolicyError
from distill.mcp._report_runs import (
    ReportRunAction,
    ReportRunRecord,
    begin_or_reconcile_report_run,
    settle_report_run,
)
from distill.mcp._tool_schemas import (
    GenerateReportData,
    GenerateReportResult,
    ResynthesizeTopicData,
    ResynthesizeTopicResult,
    SynthesisScopeItem,
)
from distill.mcp.server import (
    agent_safe_error,
    capped_tracker,
    cost_summary,
    library,
    load_config,
    mcp,
    write_tool,
    write_tool_annotations,
)
from distill.pipeline.costs import BudgetExceededError, CostTracker
from distill.pipeline.report.facade import ReportProfileName, run_report
from distill.pipeline.report.profiles import parse_report_profile

__all__: list[str] = []


class TopicSynthesizer(Protocol):
    def __call__(
        self,
        topic: str,
        config: DistillConfig,
        tracker: CostTracker | None = None,
    ) -> str: ...


def _retained_run_response(
    action: ReportRunAction,
    record: ReportRunRecord,
    *,
    profile: str,
) -> GenerateReportResult:
    data = GenerateReportData(
        words=record.words,
        characters=record.characters,
        profile=record.profile or profile,
        report=record.report_preview,
        run_id=record.run_id,
        run_state=record.state,
        cost=record.cost,
    )
    if action == "replayed":
        return GenerateReportResult(outcome="ok", reason="replayed", data=data)
    if action == "conflict":
        return GenerateReportResult(
            outcome="refused",
            reason="conflict",
            error="Idempotency key already bound to a different report request.",
            data=data,
        )
    if action == "unknown":
        return GenerateReportResult(
            outcome="degraded",
            reason="unknown",
            error=(
                "Report run is already in progress or its prior reply was lost; "
                "not starting a duplicate run."
            ),
            data=data,
        )
    if action == "denied":
        return GenerateReportResult(
            outcome="refused",
            reason="denied",
            error=record.error or "Prior report run was denied.",
            data=data,
        )
    if action == "cancelled":
        return GenerateReportResult(
            outcome="refused",
            reason="cancelled",
            error=record.error or "Report run was cancelled.",
            data=data,
        )
    if action == "expired":
        return GenerateReportResult(
            outcome="refused",
            reason="expired",
            error=(
                "Retained report run outcome has expired; "
                "supply a new idempotency_key to start a new run."
            ),
            data=data,
        )
    return GenerateReportResult(
        outcome="error",
        reason="failed",
        error=record.error or "Prior report run failed.",
        data=data,
    )


def _execute_report(
    *,
    topic: str,
    channel: str | None,
    selected_profile: ReportProfileName,
    config: DistillConfig,
    library_dir: Path,
    idempotency_key: str | None,
    run_id: str,
) -> GenerateReportResult:
    tracker = capped_tracker()
    scope = "channel" if channel else "topic"

    try:
        result = run_report(
            topic=topic,
            config=config,
            profile=selected_profile,
            scope=scope,
            channel_name=channel,
            tracker=tracker,
        )
    except (BudgetExceededError, CostPolicyError) as exc:
        if idempotency_key is not None:
            settle_report_run(
                library_dir,
                idempotency_key=idempotency_key,
                run_id=run_id,
                state="denied",
                cost=cost_summary(tracker),
                error=agent_safe_error(exc),
            )
        raise  # spend cap and cost-policy refusals are hard stops; write_tool answers
    except Exception as exc:
        safe_error = agent_safe_error(exc)
        settled_state = ""
        if idempotency_key is not None:
            settled = settle_report_run(
                library_dir,
                idempotency_key=idempotency_key,
                run_id=run_id,
                state="failed",
                cost=cost_summary(tracker),
                error=safe_error,
            )
            settled_state = settled.state
        return GenerateReportResult(
            outcome="error",
            reason="error",
            retryable=True,
            error=safe_error,
            data=(
                GenerateReportData(
                    profile=selected_profile.value,
                    run_id=run_id,
                    run_state=settled_state,
                    cost=cost_summary(tracker),
                )
                if idempotency_key is not None
                else None
            ),
        )

    summary = cost_summary(tracker)
    if result:
        preview = result[:5000] + "\n\n... (truncated, full report saved to disk)"
        words = len(result.split())
        characters = len(result)
        settled_state = ""
        if idempotency_key is not None:
            settled = settle_report_run(
                library_dir,
                idempotency_key=idempotency_key,
                run_id=run_id,
                state="completed",
                words=words,
                characters=characters,
                report_preview=preview,
                artifact_sha256=hashlib.sha256(result.encode("utf-8")).hexdigest(),
                cost=summary,
            )
            settled_state = settled.state
        return GenerateReportResult(
            outcome="ok",
            reason="complete",
            data=GenerateReportData(
                words=words,
                characters=characters,
                profile=selected_profile.value,
                report=preview,
                run_id=run_id,
                run_state=settled_state,
                cost=summary,
            ),
        )
    settled_state = ""
    if idempotency_key is not None:
        settled = settle_report_run(
            library_dir,
            idempotency_key=idempotency_key,
            run_id=run_id,
            state="failed",
            cost=summary,
            error="Report generation returned empty output.",
        )
        settled_state = settled.state
    return GenerateReportResult(
        outcome="error",
        reason="failed",
        retryable=True,
        error="Report generation returned empty output.",
        data=GenerateReportData(
            profile=selected_profile.value,
            run_id=run_id,
            run_state=settled_state,
            cost=summary,
        ),
    )


@mcp.tool(
    title="Generate report",
    annotations=write_tool_annotations(destructive=True, idempotent=False, open_world=True),
)
@write_tool("generate_report", result_model=GenerateReportResult, ledger_command="report")
def generate_report(
    topic: str,
    channel: str | None = None,
    profile: str = ReportProfileName.ACCORDION.value,
    idempotency_key: str | None = None,
) -> GenerateReportResult:
    """Generate a report for a topic through the canonical report facade.

    Args:
        topic: Topic to report on
        channel: Specific channel scope
        profile: corpus-report, accordion, or deep-research
        idempotency_key: Optional caller key for durable replay and lost-reply reconciliation
    """
    config = load_config()
    try:
        selected_profile = parse_report_profile(profile)
    except ValueError as exc:
        return GenerateReportResult(outcome="error", reason="error", error=str(exc))
    if selected_profile is not ReportProfileName.CORPUS_REPORT and not config.gemini_api_key:
        return GenerateReportResult(
            outcome="error",
            reason="error",
            retryable=True,
            error="GEMINI_API_KEY not configured. Required for reports.",
        )

    run_id = ""
    if idempotency_key is not None:
        try:
            action, record = begin_or_reconcile_report_run(
                config.library_dir,
                idempotency_key=idempotency_key,
                topic=topic,
                channel=channel,
                profile=selected_profile.value,
            )
        except ValueError as exc:
            return GenerateReportResult(
                outcome="refused",
                reason="invalid_input",
                error=str(exc),
            )
        if action != "start":
            return _retained_run_response(action, record, profile=selected_profile.value)
        run_id = record.run_id

    return _execute_report(
        topic=topic,
        channel=channel,
        selected_profile=selected_profile,
        config=config,
        library_dir=config.library_dir,
        idempotency_key=idempotency_key,
        run_id=run_id,
    )


@mcp.tool(
    title="Resynthesize topic",
    annotations=write_tool_annotations(destructive=True, idempotent=False, open_world=False),
)
@write_tool(
    "resynthesize_topic",
    result_model=ResynthesizeTopicResult,
    ledger_command="resynthesize-topic",
)
def resynthesize_topic(topic: str, channel: str | None = None) -> ResynthesizeTopicResult:
    """Regenerate synthesis from existing insights without re-analysis.

    Args:
        topic: Topic to resynthesize
        channel: Single channel scope
    """
    from distill.pipeline.synthesis.corpus import synthesize_corpus
    from distill.pipeline.synthesis.topic import synthesize_channel, synthesize_topic

    config = load_config()
    if not model_available():
        return ResynthesizeTopicResult(
            outcome="error",
            reason="error",
            retryable=True,
            error="No model configured (set a cloud key or DISTILL_PROVIDER).",
        )

    lib = library(config)
    tracker = capped_tracker()
    channels = lib.get_channels(topic)
    if channel:
        channels = [ch for ch in channels if ch.name == channel]

    results: list[SynthesisScopeItem] = []
    for ch in channels:
        try:
            synthesize_channel(topic, ch.name, config, tracker=tracker)
            results.append(SynthesisScopeItem(channel=ch.name, status="ok"))
        except (BudgetExceededError, CostPolicyError):
            raise  # the per-call spend cap is a hard stop; write_tool answers
        except Exception as e:
            results.append(
                SynthesisScopeItem(channel=ch.name, status="error", error=agent_safe_error(e))
            )

    if not channel:
        results += _resynthesize_topic_level(
            topic,
            config,
            tracker,
            synthesize_topic=synthesize_topic,
            synthesize_corpus=synthesize_corpus,
        )

    return ResynthesizeTopicResult(
        outcome="ok" if results else "empty",
        reason="ok" if results else "empty",
        data=ResynthesizeTopicData(results=results, cost=cost_summary(tracker)),
    )


def _resynthesize_topic_level(
    topic: str,
    config: DistillConfig,
    tracker: CostTracker,
    *,
    synthesize_topic: TopicSynthesizer,
    synthesize_corpus: TopicSynthesizer,
) -> list[SynthesisScopeItem]:
    """Topic + corpus regeneration rows; budget aborts re-raise."""
    results: list[SynthesisScopeItem] = []
    try:
        synthesize_topic(topic, config, tracker=tracker)
        results.append(SynthesisScopeItem(topic=topic, status="ok"))
    except (BudgetExceededError, CostPolicyError):
        raise  # spend cap and cost-policy refusals are hard stops; write_tool answers
    except Exception as e:
        results.append(SynthesisScopeItem(topic=topic, status="error", error=agent_safe_error(e)))

    try:
        corpus = synthesize_corpus(topic, config, tracker=tracker)
        if corpus:
            results.append(SynthesisScopeItem(corpus=topic, status="ok"))
        else:
            results.append(
                SynthesisScopeItem(
                    corpus=topic, status="skipped", reason="no mixed-source material"
                )
            )
    except (BudgetExceededError, CostPolicyError):
        raise
    except Exception as e:
        results.append(SynthesisScopeItem(corpus=topic, status="error", error=agent_safe_error(e)))
    return results
