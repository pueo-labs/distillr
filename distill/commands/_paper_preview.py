# pyright: strict
"""Paper preview accounting, policy, replay identity and receipt rendering."""

from __future__ import annotations

import shlex
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from distill._console import console
from distill.commands._json import ExitCode, emit_json, emit_json_refusal, json_mode_active
from distill.llm.cost_policy import CostPolicyError, evaluate_route_cost_policy
from distill.llm.router import ConfigurationError, RouterConfig
from distill.pipeline.costs import BudgetExceededError, CostTracker, save_run_log

if TYPE_CHECKING:
    from distill.config import DistillConfig
    from distill.ingestors.papers.search_receipts import SearchReceipt
    from distill.pipeline.paper_shortlist import PaperShortlist, ShortlistStorageAdmission
    from distill.pipeline.ranking import RankedPaper
    from distill.pipeline.summary import RunSummary


def configure_papers_ops(ctx: typer.Context, *, preview: bool) -> None:
    from distill._logging import configure_logging
    from distill.llm.run_context import suppress_generic_ops, update_current_run

    if preview:
        # The root has installed console-only logging. Keep all ordinary phase
        # and provider telemetry out of the library; the anchored cost receipt
        # is the only operational write authorized by preview.
        update_current_run(clear_ops_dir=True)
        ctx.with_resource(suppress_generic_ops())
        return
    root_obj: object = ctx.find_root().obj
    if not isinstance(root_obj, dict):
        return
    # Context shape is checked, keys and values remain untrusted objects.
    options = cast("dict[object, object]", root_obj)
    if "papers_logging_debug" in options:
        target = options.get("papers_logging_ops_dir")
        ops_dir = target if isinstance(target, Path) else None
        update_current_run(ops_dir=ops_dir)
        configure_logging(debug=bool(options["papers_logging_debug"]), ops_dir=ops_dir)


def preview_storage_refusal_message(message: str) -> str:
    if message.startswith("Windows shortlist ACL held:"):
        message += (
            ". Select a new, nonexistent library directory under a trusted location "
            "or ask its owner to review the existing Windows owner/DACL. "
            "Distill will not change existing ownership or permissions."
        )
    return message


def preview_cost_receipt(tracker: CostTracker) -> dict[str, object]:
    """Report the recorded direct ledger without calling missing external prices zero."""
    host = sum(entry.provider_type == "host-managed" for entry in tracker.entries)
    unavailable = (
        tracker.gemini_queries
        + sum(
            entry.provider_type != "host-managed"
            and (
                entry.external_cost_unavailable
                or (
                    entry.provider_type not in {"local", "included-plan", "cloud"}
                    and entry.billed_cost_usd is None
                )
            )
            for entry in tracker.entries
        )
        + sum(row.external_cost_unavailable for row in tracker.transcriptions)
    )
    model_calls = len(tracker.entries) + tracker.gemini_queries
    direct = tracker.total_cost
    incomplete = bool(host or unavailable)
    return {
        "cost_usd": None if incomplete else direct,
        "direct_recorded_cost_usd": direct,
        "external_cost_status": (
            "unavailable"
            if incomplete
            else "not_used"
            if not model_calls and not tracker.transcriptions
            else "no_gap_recorded"
        ),
        "coverage": "direct_ledger_only" if incomplete else "recorded_ledger",
        "model_calls": model_calls,
        "transcription_calls": len(tracker.transcriptions),
        "host_managed_calls": host,
        "unknown_external_cost_calls": unavailable,
        "input_tokens": tracker.total_input_tokens,
        "output_tokens": tracker.total_output_tokens,
    }


def finalize_preview(
    summary: RunSummary,
    tracker: CostTracker,
    admission: ShortlistStorageAdmission | None,
    *,
    outcome: str,
) -> dict[str, object]:
    """Record only through anchored storage, never the generic path-writing summary."""
    from distill.pipeline.paper_shortlist import PaperShortlistError, append_preview_cost_log

    receipt = preview_cost_receipt(tracker)
    summary.set_metadata(preview_outcome=outcome)
    if getattr(tracker, "preview_budget_log_attempted", False):
        receipt["ledger_status"] = (
            "persisted" if getattr(tracker, "budget_failure_logged", False) else "held"
        )
    elif getattr(tracker, "budget_failure_logged", False):
        # Non-preview guard records are not independently anchored here.
        receipt["ledger_status"] = "budget_guard_reported_unverified"
    elif admission is None:
        receipt["ledger_status"] = "held"
    else:
        try:
            save_run_log(
                admission.library,
                summary.command,
                tracker,
                estimated_cost=summary.estimated_cost,
                elapsed_seconds=summary.elapsed,
                metadata=summary.metadata,
                preview=True,
                append_entry=lambda row: append_preview_cost_log(admission, row),
            )
        except (PaperShortlistError, OSError, ValueError, TimeoutError):
            receipt["ledger_status"] = "held"
        else:
            receipt["ledger_status"] = "persisted"
    if receipt["cost_usd"] is None:
        console.print(
            f"Recorded preview direct usage: ${tracker.total_cost:.4f}; external cost unavailable"
        )
    else:
        console.print(f"Recorded preview usage: {tracker.format_cost()}")
    if receipt["ledger_status"] != "persisted":
        console.print(
            "[yellow]Preview cost ledger persistence is unverified; retain this receipt.[/yellow]"
        )
    return receipt


@contextmanager
def preview_budget_boundary(
    preview: bool,
    summary: RunSummary,
    tracker: CostTracker,
    admission: ShortlistStorageAdmission | None,
) -> Generator[None, None, None]:
    """Emit one terminal receipt for refused or post-record budget failures."""
    try:
        yield
    except BudgetExceededError as exc:
        if not preview:
            raise
        summary.set_metadata(terminal="budget_exceeded")
        actual = finalize_preview(summary, tracker, admission, outcome="budget_exceeded")
        if json_mode_active():
            emit_json_refusal(
                reason="budget_exceeded",
                error=str(exc),
                phase="gate.budget",
                action="papers",
                extra={"preview_actual": actual, "shortlist_id": None},
            )
        else:
            console.print(f"[red]{exc}[/red]")
        raise typer.Exit(int(ExitCode.BUDGET_EXCEEDED)) from exc


def paper_route_preflight(
    router_config: RouterConfig, *, concepts_flag: bool
) -> tuple[bool, list[dict[str, object]]]:
    """Configuration-only preflight of possible ingest workloads; no generation."""
    routes: list[dict[str, object]] = []
    # Paper mode is selected at analysis time: single pass uses site, multipass
    # uses analysis; corpus and optional concepts use their own workload routes.
    workloads = ("site", "analysis", "synthesis") + (("concepts",) if concepts_flag else ())
    for workload in workloads:
        row: dict[str, object] = {"workload": workload}
        try:
            provider, model = router_config.resolve(workload)
            row.update(provider=provider, model=model)
            decision = evaluate_route_cost_policy(
                cost_mode=router_config.cost_mode, provider=provider, workload=workload
            )
            row["cost_class"] = decision.cost_class
            if not decision.allowed:
                row["state"] = "policy_blocked"
            else:
                router_config.validate_config(workload)
                row["state"] = "configuration_passed"
        except CostPolicyError:
            row["state"] = "policy_blocked"
        except ConfigurationError:
            row["state"] = "configuration_unverified"
        routes.append(row)
    return all(row["state"] == "configuration_passed" for row in routes), routes


def print_replay_command(argv: list[str]) -> None:
    """Keep exact copyable shell arguments on one physical output line."""
    console.print(shlex.join(argv), markup=False, highlight=False, soft_wrap=True)


def shortlist_refusal(message: str) -> None:
    if json_mode_active():
        emit_json_refusal(
            reason="config_error", error=message, phase="gate.config", action="papers"
        )
    else:
        console.print(f"[red]{message}[/red]")
    raise typer.Exit(int(ExitCode.CONFIG_ERROR))


def explicit_paid_override(ctx: typer.Context) -> bool:
    root = ctx.find_root()
    source = root.get_parameter_source("cost_mode")
    value = root.params.get("cost_mode")
    return (
        source is not None
        and source.name == "COMMANDLINE"
        and isinstance(value, str)
        and value.strip().lower() == "paid-ok"
    )


def analysis_model_label(router_config: RouterConfig) -> str:
    try:
        provider, model = router_config.resolve("analysis")
    except ConfigurationError:
        return "unresolved"
    return f"{provider}/{model}"


def save_preview_shortlist(
    config: DistillConfig,
    *,
    topic: str,
    query: str,
    expansion_queries: list[str],
    router_config: RouterConfig,
    ranked: list[RankedPaper],
    storage_admission: ShortlistStorageAdmission,
    search_receipts: tuple[SearchReceipt, ...] = (),
):
    from distill.pipeline.paper_shortlist import save_paper_shortlist

    return save_paper_shortlist(
        config,
        topic=topic,
        query=query,
        expansion_queries=expansion_queries,
        model=analysis_model_label(router_config),
        ranked=ranked,
        search_receipts=search_receipts,
        cost_mode=router_config.cost_mode,
        storage_admission=storage_admission,
    )


def load_saved_shortlist(config: DistillConfig, topic: str, shortlist_id: str):
    from distill.pipeline.paper_shortlist import (
        PaperShortlistError,
        load_library_last,
        load_topic_latest,
        load_topic_shortlist,
    )

    try:
        loaded: PaperShortlist
        if shortlist_id:
            if topic:
                loaded = load_topic_shortlist(config, topic, shortlist_id)
            else:
                loaded = load_library_last(config)
                if loaded.id != shortlist_id:
                    raise PaperShortlistError(
                        "Pass --topic to load that shortlist. "
                        "The library's last preview has a different id."
                    )
        elif topic:
            loaded = load_topic_latest(config, topic)
        else:
            loaded = load_library_last(config)
        return loaded
    except PaperShortlistError as exc:
        if json_mode_active():
            emit_json_refusal(
                reason="runtime_error", error=str(exc), phase="gate.runtime", action="papers"
            )
        else:
            console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc


def render_saved_preview(
    *,
    saved: PaperShortlist,
    ranked: list[RankedPaper],
    concepts_flag: bool,
    lens: str,
    verify: str,
    summary: RunSummary,
    tracker: CostTracker,
    configured: bool,
    projected_cost: float | None,
    routes: list[dict[str, object]],
) -> None:
    """Emit the exact saved selection, accounting and replay arguments."""
    exact_argv = [
        "distill",
        "--cost-mode",
        saved.cost_mode,
        "papers",
        "--from-shortlist",
        saved.id,
        "--topic",
        saved.topic,
        "--limit",
        str(len(ranked)),
    ]
    if concepts_flag:
        exact_argv.append("--concepts")
    latest_argv = [
        "distill",
        "--cost-mode",
        saved.cost_mode,
        "papers",
        "--run-last-preview",
        "--topic",
        saved.topic,
        "--limit",
        str(len(ranked)),
    ]
    if concepts_flag:
        latest_argv.append("--concepts")
    for command in (exact_argv, latest_argv):
        if lens:
            command.extend(["--lens", lens])
        if verify:
            command.extend(["--verify", verify])
    summary.set_metadata(shortlist_id=saved.id, shortlist_cost_policy=saved.cost_mode)
    actual = finalize_preview(summary, tracker, saved.storage_admission, outcome="selection_saved")
    if actual["ledger_status"] != "persisted":
        message = "Preview selection saved, but current storage/accounting could not be confirmed; review before replay."
        if json_mode_active():
            emit_json_refusal(
                reason="config_error",
                error=message,
                phase="gate.config",
                action="papers",
                extra={"preview_actual": actual, "shortlist_id": saved.id},
            )
        else:
            console.print(f"[red]{message}[/red]")
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    console.print(
        f"[dim]Saved shortlist {saved.id}. Recheck route readiness and replay the exact set:[/dim]"
    )
    print_replay_command(exact_argv)
    console.print("[dim]Or use the mutable latest pointer:[/dim]")
    print_replay_command(latest_argv)
    if json_mode_active():
        emit_json(
            {
                "kind": "paper_shortlist_preview",
                "shortlist_id": saved.id,
                "topic": saved.topic,
                "query": saved.query,
                "cost_mode": saved.cost_mode,
                "selection": [
                    {
                        "paper_id": item.paper.paper_id,
                        "title": item.paper.title,
                        "source": item.paper.source,
                        "score": item.final_score,
                        "abs_url": item.paper.abs_url,
                        "selected_by": item.selected_by,
                    }
                    for item in ranked
                ],
                "search_receipts": [receipt.to_row() for receipt in saved.search_receipts],
                "preview_actual": actual,
                "ingestion_projection": {
                    "state": "configuration_passed" if configured else "held",
                    "cost_usd": projected_cost,
                    "routes": routes,
                    "live_readiness_verified": False,
                },
                "replay_argv": exact_argv,
                "latest_replay_argv": latest_argv,
            }
        )


def render_converged_preview(
    summary: RunSummary,
    tracker: CostTracker,
    admission: ShortlistStorageAdmission | None,
    router_config: RouterConfig,
    search_receipts: tuple[SearchReceipt, ...],
) -> None:
    """Record a preview which found no new papers, without asserting currency."""
    actual = finalize_preview(summary, tracker, admission, outcome="no_new_papers")
    if json_mode_active():
        emit_json(
            {
                "kind": "paper_shortlist_preview",
                "state": "no_new_papers",
                "shortlist_id": None,
                "cost_mode": router_config.cost_mode,
                "selection": [],
                "preview_actual": actual,
                "search_receipts": [receipt.to_row() for receipt in search_receipts],
            }
        )
