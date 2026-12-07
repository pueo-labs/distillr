"""Distill CLI - thin wiring module.

This module is the public entry point for the ``distill`` command.
Command groups live in focused ``distill.commands.*`` modules, while
``distill._cli_impl`` preserves private compatibility exports.

The ``app`` and ``main()`` exported here are the canonical runtime
instances used by ``pyproject.toml [project.scripts]``.

Implementation note: we re-export every public and private name from
``_cli_impl`` so that existing test code that monkeypatches attributes
on ``distill.cli`` (e.g. ``monkeypatch.setattr(cli, "resolve_channel_name", ...)``)
continues to work without changes.  This shim will shrink further once
the test suite patches the canonical module paths directly.
"""

from __future__ import annotations

# Intentional private compatibility re-exports for legacy test monkeypatches.
# pyright: reportPrivateUsage=false
from distill import _bootstrap as _bootstrap

# Re-export everything from _cli_impl so tests that monkeypatch
# attributes on ``distill.cli`` keep working.
from distill._cli_impl import *  # noqa: F403
from distill._cli_impl import (
    _append_topic_change_history as _append_topic_change_history,
)
from distill._cli_impl import (
    _apply_ranked_channel_cap as _apply_ranked_channel_cap,
)
from distill._cli_impl import (
    _auto_skeptical_mode as _auto_skeptical_mode,
)
from distill._cli_impl import (
    _collect_topic_change_details as _collect_topic_change_details,
)
from distill._cli_impl import (
    _dedupe_candidates as _dedupe_candidates,
)
from distill._cli_impl import (
    _dedupe_query_strings as _dedupe_query_strings,
)
from distill._cli_impl import (
    _default_report_focus as _default_report_focus,
)
from distill._cli_impl import (
    _discover_fetch_videos as _discover_fetch_videos,
)
from distill._cli_impl import (
    _discover_generate_queries as _discover_generate_queries,
)
from distill._cli_impl import (
    _discover_rerank as _discover_rerank,
)
from distill._cli_impl import (
    _display_ranked_discover as _display_ranked_discover,
)
from distill._cli_impl import (
    _effective_days as _effective_days,
)
from distill._cli_impl import (
    _expand_learning_queries as _expand_learning_queries,
)
from distill._cli_impl import (
    _expand_paper_queries as _expand_paper_queries,
)
from distill._cli_impl import (
    _filter_recent_candidates as _filter_recent_candidates,
)
from distill._cli_impl import (
    _format_metric as _format_metric,
)
from distill._cli_impl import (
    _generate_and_export_topic_brief as _generate_and_export_topic_brief,
)
from distill._cli_impl import (
    _heuristic_learning_queries as _heuristic_learning_queries,
)
from distill._cli_impl import (
    _llm_expand_learning_queries as _llm_expand_learning_queries,
)
from distill._cli_impl import (
    _llm_expand_paper_queries as _llm_expand_paper_queries,
)
from distill._cli_impl import (
    _load_topic_change_history as _load_topic_change_history,
)
from distill._cli_impl import (
    _preflight as _preflight,
)
from distill._cli_impl import (
    _preview_learning_selection as _preview_learning_selection,
)
from distill._cli_impl import (
    _process_learning_selection as _process_learning_selection,
)
from distill._cli_impl import (
    _process_video as _process_video,
)
from distill._cli_impl import (
    _RankedDiscoverItem as _RankedDiscoverItem,
)
from distill._cli_impl import (
    _read_json_file as _read_json_file,
)
from distill._cli_impl import (
    _render_topic_diff_markdown as _render_topic_diff_markdown,
)
from distill._cli_impl import (
    _render_topic_trends_markdown as _render_topic_trends_markdown,
)
from distill._cli_impl import (
    _replace_case_insensitive as _replace_case_insensitive,
)
from distill._cli_impl import (
    _resolve_topic_diff_baseline as _resolve_topic_diff_baseline,
)
from distill._cli_impl import (
    _run_learning_command as _run_learning_command,
)
from distill._cli_impl import (
    _run_scope_report as _run_scope_report,
)
from distill._cli_impl import (
    _select_learning_videos as _select_learning_videos,
)
from distill._cli_impl import (
    _strip_intent_terms as _strip_intent_terms,
)
from distill._cli_impl import (
    _strip_noise_terms as _strip_noise_terms,
)
from distill._cli_impl import (
    _topic_diff_output_path as _topic_diff_output_path,
)
from distill._cli_impl import (
    _topic_trend_direction as _topic_trend_direction,
)
from distill._cli_impl import (
    _topic_trends_output_path as _topic_trends_output_path,
)
from distill._cli_impl import (
    _topic_watch_alert_lines as _topic_watch_alert_lines,
)
from distill._cli_impl import (
    _truncate_channel_list as _truncate_channel_list,
)
from distill._cli_impl import (
    _watch_alerts_output_path as _watch_alerts_output_path,
)
from distill._cli_impl import (
    _window_label as _window_label,
)
from distill._cli_impl import (
    _write_topic_change_briefing as _write_topic_change_briefing,
)
from distill._cli_impl import (
    _write_watch_alert_digest as _write_watch_alert_digest,
)
from distill._cli_impl import (
    app as app,
)
from distill._cli_impl import (
    console as console,
)
from distill._cli_impl import (
    get_config as get_config,
)
from distill.cli_shared import format_date as _shared_format_date
from distill.commands import _site_ingest as _site_ingest_support

# _file_link's canonical home is _helpers; _logic no longer imports it, so
# re-export from the source to preserve cli._file_link for tests.
from distill.commands._helpers import _file_link as _file_link

# Register commands defined in dedicated modules. The import side-effect
# attaches each command to ``app``.
from distill.commands.ask import register as _register_ask
from distill.commands.audit import register as _register_audit
from distill.commands.bench import register as _register_bench
from distill.commands.claude_md import register as _register_claude_md
from distill.commands.concepts import concepts_app
from distill.commands.concepts import register as _register_concepts_recovery

# Home-screen/dashboard renderers moved to commands/dashboard.py; re-export
# _show_dashboard so tests patching cli._show_dashboard keep working.
from distill.commands.dashboard import _show_dashboard as _show_dashboard
from distill.commands.discover import register as _register_discover
from distill.commands.doctor import register as _register_doctor
from distill.commands.editorial import register as _register_editorial
from distill.commands.eval import register as _register_eval
from distill.commands.ingest import register as _register_ingest
from distill.commands.init import register as _register_init
from distill.commands.intent import register as _register_intent
from distill.commands.learn import register as _register_learn
from distill.commands.maintain import register as _register_maintain
from distill.commands.okf import okf_app as okf_app
from distill.commands.okf import register as _register_okf
from distill.commands.papers import register as _register_papers
from distill.commands.process import register as _register_process
from distill.commands.profile import profile_app as profile_app
from distill.commands.profile import register as _register_profile
from distill.commands.provider import register as _register_provider
from distill.commands.reports import register as _register_reports
from distill.commands.reprocess import register as _register_reprocess
from distill.commands.roles import register as _register_roles
from distill.commands.skill import skill_app
from distill.commands.theme import theme_app
from distill.commands.topic import (
    _collect_topic_bundle_files as _collect_topic_bundle_files,
)
from distill.commands.topic import (
    _export_topic_bundle as _export_topic_bundle,
)
from distill.commands.topic import (
    _load_topic_profile as _load_topic_profile,
)
from distill.commands.topic import (
    _render_topic_summary as _render_topic_summary,
)
from distill.commands.topic import (
    _resolve_topic_workflow_config as _resolve_topic_workflow_config,
)
from distill.commands.topic import (
    _run_topic_workflow as _run_topic_workflow,
)
from distill.commands.topic import (
    _save_topic_profile as _save_topic_profile,
)
from distill.commands.topic import (
    _topic_bundle_manifest as _topic_bundle_manifest,
)
from distill.commands.topic import (
    _topic_exists as _topic_exists,
)
from distill.commands.topic import (
    _topic_profile_path as _topic_profile_path,
)
from distill.commands.topic import (
    register as _register_topic,
)
from distill.commands.topic import (
    topic_app as topic_app,
)
from distill.commands.topic_watch import register as _register_topic_watch
from distill.commands.topic_watch import topic_watch_app as topic_watch_app
from distill.commands.update import register as _register_update
from distill.commands.view import register as _register_view
from distill.commands.watch import register as _register_watch
from distill.commands.worker import worker_app
from distill.pipeline.costs import CostTracker as CostTracker

_format_date = _shared_format_date
_content_hash = _site_ingest_support.content_hash
_process_site_seed = _site_ingest_support.process_site_seed
_site_section_change_summary = _site_ingest_support.site_section_change_summary

_register_ingest(app)
app.add_typer(concepts_app, name="concepts", rich_help_panel="Library")
_register_concepts_recovery(concepts_app)
_register_claude_md(app)
_register_audit(app)
_register_ask(app)
_register_update(app)
_register_init(app)
_register_intent(app)
_register_maintain(app)
_register_provider(app)
_register_doctor(app)
_register_editorial(app)
_register_bench(app)
_register_roles(app)
_register_eval(app)
_register_reprocess(app)
_register_okf(app)
_register_topic(app)
_register_reports(app)
_register_discover(app)
_register_learn(app)
_register_papers(app)
_register_profile(app)
_register_process(app)
_register_view(app)
_register_topic_watch(app)
_register_watch(app)
app.add_typer(worker_app, name="worker", rich_help_panel="Operations")
app.add_typer(skill_app, name="skill", rich_help_panel="Operations")
app.add_typer(theme_app, name="theme", rich_help_panel="Operations")

__all__ = ["app", "main"]


def _mark_cli_exit_outcome(code: object) -> None:
    """Preserve the public process-status taxonomy in local run telemetry."""
    from distill.commands._json import ExitCode
    from distill.llm.run_context import mark_current_run_outcome

    exit_outcomes = {
        int(ExitCode.RUNTIME_ERROR): "error",
        int(ExitCode.USAGE_ERROR): "usage_error",
        int(ExitCode.CONFIG_ERROR): "config_error",
        int(ExitCode.NETWORK_ERROR): "network_error",
        int(ExitCode.NOT_FOUND): "not_found",
        int(ExitCode.BUDGET_EXCEEDED): "budget_exceeded",
    }
    if code is None or (isinstance(code, int) and code == int(ExitCode.SUCCESS)):
        return
    outcome = exit_outcomes.get(code, "error") if isinstance(code, int) else "error"
    mark_current_run_outcome(outcome)


def _handle_provider_cli_error(exc: Exception, message: str) -> int:
    """Render one recognized provider failure and return its semantic status."""
    from rich.markup import escape

    from distill.commands._json import (
        handle_cli_error,
        json_mode_active,
        map_exception_to_exit_code,
    )

    if json_mode_active():
        return handle_cli_error(exc, json_mode=True)
    console.print(f"\n[red]{escape(message)}[/red]")
    return int(map_exception_to_exit_code(exc))


def main() -> None:
    """Entry point for the ``distill`` CLI command.

    Wraps the Typer app so that *expected* provider failures (credits exhausted,
    bad key, rate limit) print a clean one-line message instead of a full
    traceback. Unrecognized errors propagate unchanged.
    """
    from distill.commands._json import (
        ExitCode,
        emit_json,
        json_mode_active,
    )
    from distill.llm.cost_policy import CostPolicyError
    from distill.llm.errors import describe_provider_error
    from distill.llm.run_context import mark_current_run_outcome, run_scope
    from distill.pipeline.costs import (
        BudgetExceededError,
        ProjectedBudgetExceededError,
        UnboundedProviderCostError,
    )

    app.pretty_exceptions_enable = False
    with run_scope(invocation_type="cli", command="cli"):
        try:
            _run_app_with_terminal_receipt()
        except SystemExit as exc:
            _mark_cli_exit_outcome(exc.code)
            raise
        except CostPolicyError as exc:
            mark_current_run_outcome("refused")
            if json_mode_active():
                from distill.commands._json import loop_refusal_fields

                emit_json(
                    {
                        "reason": "cost_policy_blocked",
                        **loop_refusal_fields(
                            action="cli",
                            phase="gate.cost_policy",
                            limit={"kind": "cost_mode"},
                        ),
                    },
                    error=str(exc),
                )
            else:
                console.print(f"\n[red]{exc}[/red]")
            raise SystemExit(int(ExitCode.CONFIG_ERROR)) from exc
        except BudgetExceededError as exc:
            mark_current_run_outcome("budget_exceeded")
            if json_mode_active():
                from distill.commands._json import loop_refusal_fields

                payload: dict[str, object] = {
                    "reason": "budget_exceeded",
                    "spent_usd": round(exc.spent, 6),
                    "budget_usd": round(exc.budget, 6),
                    **loop_refusal_fields(
                        action="cli",
                        phase="gate.budget",
                        limit={
                            "kind": "budget",
                            "spent_usd": round(exc.spent, 6),
                            "budget_usd": round(exc.budget, 6),
                        },
                    ),
                }
                if isinstance(exc, ProjectedBudgetExceededError):
                    payload["projected"] = True
                    payload["projected_usd"] = round(exc.projected, 6)
                if isinstance(exc, UnboundedProviderCostError):
                    payload["unbounded_external_cost"] = True
                    payload["provider"] = exc.provider
                emit_json(payload, error=str(exc))
            else:
                label = (
                    "Budget cannot be enforced"
                    if isinstance(exc, UnboundedProviderCostError)
                    else "Budget exceeded"
                )
                console.print(f"\n[red]{label}: {exc}[/red]")
            raise SystemExit(int(ExitCode.BUDGET_EXCEEDED)) from exc
        except Exception as exc:
            message = describe_provider_error(exc)
            if message is None:
                raise
            exit_code = _handle_provider_cli_error(exc, message)
            _mark_cli_exit_outcome(exit_code)
            raise SystemExit(exit_code) from exc


def _run_app_with_terminal_receipt() -> None:
    """Invoke the CLI and close a successful profile child's receipt contract."""

    from distill.pipeline.costs import ensure_terminal_profile_receipt

    completed_successfully = False
    try:
        app()
        completed_successfully = True
    except SystemExit as exc:
        completed_successfully = exc.code in (None, 0)
        raise
    finally:
        if completed_successfully:
            ensure_terminal_profile_receipt()
