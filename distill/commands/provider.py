# pyright: strict
"""``distill provider`` -- show, list, and set the analysis route."""

from __future__ import annotations

import os
from typing import NoReturn

import typer
from rich.markup import escape
from rich.table import Table

from distill._console import console
from distill.commands._helpers import isatty, tty_prompt
from distill.commands._json import ExitCode, emit_json, json_mode_active
from distill.commands.init import env_file_path, set_env_var
from distill.llm.cost_policy import LOCAL_PROVIDER_NAMES
from distill.llm.provider_catalog import (
    PROVIDER_HELP,
    ROUTABLE_PROVIDERS,
    catalog_freshness_status,
    default_model_for_provider,
    known_models_for_provider,
    normalize_provider_name,
    price_summary,
    pricing_audit_for_provider,
    stale_provider_catalogs,
    upcoming_catalog_notices,
    validate_provider_route,
)
from distill.llm.router import RouterConfig

__all__ = ["provider_app", "register"]

provider_app = typer.Typer(
    help="Show, list, or set the analysis provider and model.",
    invoke_without_command=True,
    no_args_is_help=False,
)


def register(app: typer.Typer) -> None:
    """Attach provider commands under Maintain."""
    app.add_typer(provider_app, name="provider", rich_help_panel="Maintain")


@provider_app.callback(invoke_without_command=True)
def provider_root(ctx: typer.Context) -> None:
    """Show the active analysis route when no subcommand is given."""
    if ctx.invoked_subcommand is None:
        provider_show_cmd()


@provider_app.command("show")
def provider_show_cmd() -> None:
    """Show the active analysis provider and model route.

    Examples:
      distill provider
      distill provider show
      distill --json provider show
    """
    payload = _current_route_payload()
    if json_mode_active():
        emit_json(payload)
        return

    console.print(
        f"  Provider  [bold]{escape(str(payload['provider']))}[/bold]  "
        f"[dim]{escape(str(payload['provider_help']))}[/dim]"
    )
    model = str(payload["model"]) or "(no model yet)"
    console.print(f"  Model     [bold]{escape(model)}[/bold]")
    if payload.get("price"):
        console.print(f"  Pricing   [dim]{escape(str(payload['price']))}[/dim]")
        audit = pricing_audit_for_provider(str(payload["provider"]))
        if audit:
            console.print(
                f"  Verified  [dim]{escape(str(audit['verified_on']))}  "
                f"{escape(str(audit['source']))}[/dim]"
            )
    console.print(f"  Cost mode [dim]{escape(str(payload['cost_mode']))}[/dim]")
    console.print(f"  Env file  [dim]{escape(str(payload['env_file']))}[/dim]")
    console.print()
    console.print("[dim]Change default:[/dim]  distill provider set <provider> [model]")
    console.print(
        "[dim]One run only:[/dim]  distill --provider <provider> --model <model> <command>"
    )


def _render_provider_models_list(name: str) -> None:
    models = known_models_for_provider(name)
    freshness = catalog_freshness_status(name)
    notices = upcoming_catalog_notices(provider=name)
    payload: dict[str, object] = {
        "provider": name,
        "help": PROVIDER_HELP[name],
        "default_model": default_model_for_provider(name),
        "models": [{"id": model_id, "price": price_summary(model_id)} for model_id in models],
        "note": _list_note(name),
        "pricing_audit": pricing_audit_for_provider(name),
        "catalog_freshness": freshness.to_dict() if freshness is not None else None,
        "upcoming_notices": [notice.to_dict() for notice in notices],
    }
    if json_mode_active():
        emit_json(payload)
        return
    console.print(f"[bold]{escape(name)}[/bold]  [dim]{escape(PROVIDER_HELP[name])}[/dim]")
    if not models:
        console.print(f"  [dim]{_list_note(name)}[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("Model")
    table.add_column("Price (standard paid)")
    preferred = default_model_for_provider(name)
    for model_id in models:
        label = f"{model_id}  (Distill default)" if model_id == preferred else model_id
        table.add_row(label, price_summary(model_id))
    console.print(table)
    audit = pricing_audit_for_provider(name)
    stale_suffix = ""
    if freshness is not None and freshness.stale:
        stale_suffix = (
            f" [yellow](stale: {freshness.age_days}d old; >{freshness.stale_after_days}d)[/yellow]"
        )
    console.print(
        "[dim]Pricing verified "
        f"{escape(audit['verified_on'])}: {escape(audit['source'])}[/dim]{stale_suffix}"
    )
    for notice in notices:
        console.print(
            f"[yellow]Notice ({escape(notice.effective_date)}, "
            f"in {notice.days_until}d)[/yellow] "
            f"{escape(notice.model)}: {escape(notice.message)}"
        )


@provider_app.command("list")
def provider_list_cmd(
    provider: str | None = typer.Argument(
        None,
        help="Optional provider to list models for (xai, gemini, anthropic, ...).",
    ),
) -> None:
    """List routable providers and known cloud models.

    Examples:
      distill provider list
      distill provider list gemini
      distill --json provider list
    """
    if provider:
        try:
            name = normalize_provider_name(provider)
        except ValueError as exc:
            _exit_usage(str(exc))
        _render_provider_models_list(name)
        return

    providers_payload: list[dict[str, object]] = []
    for name in ROUTABLE_PROVIDERS:
        freshness = catalog_freshness_status(name)
        providers_payload.append(
            {
                "id": name,
                "help": PROVIDER_HELP[name],
                "default_model": default_model_for_provider(name),
                "models": known_models_for_provider(name),
                "note": _list_note(name),
                "catalog_freshness": freshness.to_dict() if freshness is not None else None,
            }
        )
    if json_mode_active():
        emit_json({"providers": providers_payload})
        return

    table = Table(show_header=True, header_style="bold")
    table.add_column("Provider")
    table.add_column("Default model")
    table.add_column("Notes")
    for row in providers_payload:
        default = str(row["default_model"] or "-")
        table.add_row(str(row["id"]), default, str(row["help"]))
    console.print(table)
    stale_catalogs = stale_provider_catalogs()
    if stale_catalogs:
        stale_summary = ", ".join(f"{item.provider} ({item.age_days}d)" for item in stale_catalogs)
        console.print(f"[yellow]Stale pricing catalogs (>30d):[/yellow] {escape(stale_summary)}")
    console.print()
    console.print("[dim]Models for one provider:[/dim]  distill provider list gemini")
    console.print("[dim]Set default route:[/dim]     distill provider set gemini gemini-3.8-flash")


@provider_app.command("set")
def provider_set_cmd(
    provider: str | None = typer.Argument(
        None,
        help=("Provider id: xai, gemini, anthropic, openrouter, ollama, lmstudio, agent."),
    ),
    model: str | None = typer.Argument(
        None,
        help="Model id. Optional for cloud providers that have a catalog default.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Accept interactive defaults without prompting (non-TTY safe).",
    ),
) -> None:
    """Persist DISTILL_PROVIDER and DISTILL_MODEL in the working-directory .env.

    Interactive when run on a TTY without arguments. Non-interactive shells must
    pass an explicit provider (and a model for local or agent routes).

    Examples:
      distill provider set gemini gemini-3.8-flash
      distill provider set gemini
      distill provider set ollama qwen3.5:27b
      distill provider set
    """
    try:
        chosen_provider, chosen_model = _resolve_set_selection(
            provider=provider,
            model=model,
            yes=yes,
        )
    except ValueError as exc:
        _exit_usage(str(exc))

    env_path = env_file_path()
    try:
        set_env_var(env_path, "DISTILL_PROVIDER", chosen_provider)
        set_env_var(env_path, "DISTILL_MODEL", chosen_model)
        # A per-workload key (DISTILL_ANALYSIS_PROVIDER and friends) outranks
        # DISTILL_PROVIDER in RouterConfig.resolve, so writing only the bare key
        # reported success while leaving the effective route unchanged: `provider
        # set` and `provider show` disagreed about the same command group. Clear
        # the per-workload overrides so the persisted default is authoritative.
        # fallback_provider is left alone; it is the credit-error fallback, not
        # part of route resolution.
        for field_name in RouterConfig.model_fields:
            if field_name.endswith("_provider") and field_name != "fallback_provider":
                set_env_var(env_path, f"DISTILL_{field_name.upper()}", "")
    except (OSError, ValueError) as exc:
        message = f"Could not update {env_path}: {exc}"
        if json_mode_active():
            emit_json(
                {"reason": "env_file_error", "env_file": str(env_path)},
                error=message,
            )
        else:
            console.print(f"[red]{message}[/red]")
        raise typer.Exit(int(ExitCode.RUNTIME_ERROR)) from exc

    os.environ["DISTILL_PROVIDER"] = chosen_provider
    os.environ["DISTILL_MODEL"] = chosen_model

    price = _catalog_price(chosen_provider, chosen_model)
    unknown_warning = _unknown_cloud_model_warning(chosen_provider, chosen_model)
    payload: dict[str, object] = {
        "provider": chosen_provider,
        "model": chosen_model,
        "price": price,
        "pricing_audit": pricing_audit_for_provider(chosen_provider),
        "env_file": str(env_path),
        "provider_help": PROVIDER_HELP[chosen_provider],
    }
    if unknown_warning:
        payload["catalog_known"] = False
        payload["warning"] = unknown_warning

    if json_mode_active():
        emit_json(payload)
        return

    console.print(
        f"  [green]Set[/green] DISTILL_PROVIDER={escape(chosen_provider)}  "
        f"DISTILL_MODEL={escape(chosen_model)}"
    )
    console.print(f"  [dim]Wrote[/dim] {escape(str(env_path))}")
    if unknown_warning:
        console.print(f"  [yellow]Warning[/yellow] {escape(unknown_warning)}")
    if price:
        console.print(f"  [dim]Pricing[/dim] {escape(price)}")
        audit = pricing_audit_for_provider(chosen_provider)
        console.print(
            f"  [dim]Verified[/dim] {escape(audit['verified_on'])}  {escape(audit['source'])}"
        )
    console.print()
    follow_up = "no-metered" if chosen_provider in LOCAL_PROVIDER_NAMES else "paid-ok"
    console.print(f"[dim]Check readiness:[/dim]  distill --cost-mode {follow_up} doctor")
    console.print(
        "[dim]One-run override:[/dim]  distill --provider "
        f"{escape(chosen_provider)} --model {escape(chosen_model)} <command>"
    )


def _catalog_price(provider: str, model_id: str) -> str:
    if provider in LOCAL_PROVIDER_NAMES:
        return ""
    from distill.llm.cost import has_known_pricing

    if has_known_pricing(model_id):
        return price_summary(model_id)
    return ""


def _unknown_cloud_model_warning(provider: str, model_id: str) -> str:
    if provider not in {"xai", "gemini", "anthropic"}:
        return ""
    if model_id.strip().lower() in {item.lower() for item in known_models_for_provider(provider)}:
        return ""
    from distill.llm.cost import has_known_pricing

    if has_known_pricing(model_id):
        return ""
    return (
        f"Model '{model_id}' is not in Distill's known catalog for '{provider}'. "
        f"Check for typos or run 'distill provider list {provider}'; "
        "unrecognized ids fail at call time and fall back to default cost estimates."
    )


def _current_route_payload() -> dict[str, object]:
    config = RouterConfig()
    provider_name, model_id = config.resolve("analysis")
    if provider_name in LOCAL_PROVIDER_NAMES and not config.has_explicit_local_model("analysis"):
        model_id = ""
    help_text = PROVIDER_HELP.get(provider_name, "custom or unrecognized provider")
    return {
        "provider": provider_name,
        "model": model_id,
        "provider_help": help_text,
        "price": _catalog_price(provider_name, model_id),
        "pricing_audit": pricing_audit_for_provider(provider_name),
        "cost_mode": config.cost_mode,
        "env_file": str(env_file_path()),
    }


def _list_note(provider: str) -> str:
    if provider in {"ollama", "lmstudio", "llamacpp"}:
        return "Use an exact model id from the local inventory (see distill doctor)."
    if provider == "agent":
        return "Host-managed deferred work; not a live cloud API route."
    if provider == "openrouter":
        return (
            "Use a lowercase concrete author/model slug. OpenRouter routers, aliases, "
            "and variants are intentionally excluded."
        )
    return "Catalog models from Distill pricing; any API-valid id is also accepted."


def _resolve_set_selection(
    *,
    provider: str | None,
    model: str | None,
    yes: bool,
) -> tuple[str, str]:
    # Never prompt in --json mode: click writes the prompt string to *stdout*
    # (only ``console`` is redirected to stderr), so an interactive run corrupted
    # the JSON channel and blocked waiting for input, then aborted with exit 1
    # instead of the reserved usage code. Falling through to the non-interactive
    # branch produces the correct error envelope and exit 2.
    interactive = isatty() and not yes and not json_mode_active()
    chosen_provider = (provider or "").strip()
    chosen_model = (model or "").strip()

    if not chosen_provider:
        if not interactive:
            raise ValueError(
                "Provider is required without a TTY. "
                "Example: distill provider set gemini gemini-3.8-flash"
            )
        chosen_provider = _prompt_provider()

    name = normalize_provider_name(chosen_provider)

    if not chosen_model:
        default = default_model_for_provider(name)
        if default and (yes or not interactive):
            chosen_model = default
        elif interactive:
            chosen_model = _prompt_model(name, default=default)
        else:
            raise ValueError(
                f"Model is required for provider '{name}'. "
                f"Example: distill provider set {name} <model-id>"
            )

    if not chosen_model:
        raise ValueError(
            f"Model is required for provider '{name}'. "
            f"Example: distill provider set {name} <model-id>"
        )

    return validate_provider_route(name, chosen_model)


def _prompt_provider() -> str:
    console.print("[bold]Provider[/bold]")
    for index, name in enumerate(ROUTABLE_PROVIDERS, start=1):
        console.print(f"  {index}. {name:<10}  [dim]{escape(PROVIDER_HELP[name])}[/dim]")
    answer = tty_prompt(
        "Choose provider number or name",
        default="1",
        non_tty_default="",
    ).strip()
    if not answer:
        raise ValueError("No provider selected.")
    if answer.isdigit():
        index = int(answer)
        if 1 <= index <= len(ROUTABLE_PROVIDERS):
            return ROUTABLE_PROVIDERS[index - 1]
        raise ValueError(f"Provider choice out of range: {answer}")
    return answer


def _prompt_model(provider: str, *, default: str) -> str:
    models = known_models_for_provider(provider)
    if models:
        console.print(f"[bold]Model ({escape(provider)})[/bold]")
        for index, model_id in enumerate(models, start=1):
            marker = "  (Distill default)" if model_id == default else ""
            console.print(
                f"  {index}. {model_id:<28}  [dim]{escape(price_summary(model_id))}{marker}[/dim]"
            )
        console.print("  Or type an exact API model id not listed above.")
        answer = tty_prompt(
            "Choose model number or id",
            default="1" if default else "",
            non_tty_default=default,
        ).strip()
        if not answer:
            return default
        if answer.isdigit():
            index = int(answer)
            if 1 <= index <= len(models):
                return models[index - 1]
            raise ValueError(f"Model choice out of range: {answer}")
        return answer

    answer = tty_prompt(
        f"Exact model id for {provider}",
        default=default,
        non_tty_default=default,
    ).strip()
    if not answer:
        raise ValueError(f"Model is required for provider '{provider}'.")
    return answer


def _exit_usage(message: str) -> NoReturn:
    if json_mode_active():
        emit_json({"reason": "usage_error"}, error=message)
    else:
        console.print(f"[red]{message}[/red]")
    raise typer.Exit(int(ExitCode.USAGE_ERROR))
