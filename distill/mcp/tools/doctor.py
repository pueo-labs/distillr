# pyright: strict
"""MCP tools — doctor: check environment health."""

from __future__ import annotations

import shutil
from importlib.util import find_spec

from distill.doctor.checks import doctor_validate_key
from distill.mcp.results import DoctorCheckItem, DoctorData, DoctorResult
from distill.mcp.server import READ_TOOL_ANNOTATIONS, load_config, mcp

_YT_DLP_BASENAME = "yt-dlp"

__all__: list[str] = []


@mcp.tool(title="Check server configuration", annotations=READ_TOOL_ANNOTATIONS)
def doctor() -> DoctorResult:
    """Check environment health: API keys, yt-dlp, dependencies."""
    config = load_config()
    checks: list[DoctorCheckItem] = []

    # MCP diagnostics are configuration-only. Live provider probes can create
    # spend and do not pass through this tool's per-call tracker or ledger.
    # Configured keys therefore remain unknown until the operator runs the local
    # CLI doctor, where live validation is explicit and cost policy is visible.
    for provider, label in (
        ("xai", "xai_api_key"),
        ("gemini", "gemini_api_key"),
        ("anthropic", "anthropic_api_key"),
        ("openai", "openai_api_key"),
        ("openrouter", "openrouter_api_key"),
    ):
        status, detail = doctor_validate_key(provider, config, live=False)
        checks.append(
            DoctorCheckItem(
                check=label,
                status=status,
                detail=detail[:120] if status in ("invalid", "unknown", "skipped") else None,
            )
        )

    # yt-dlp: report basename only so MCP does not leak install layout.
    yt_dlp_path = shutil.which(_YT_DLP_BASENAME)
    checks.append(
        DoctorCheckItem(
            check="yt-dlp",
            status="ok" if yt_dlp_path else "missing",
            path=_YT_DLP_BASENAME if yt_dlp_path else "",
        )
    )

    # Library directory: the confided corpus root is presented as "." so the
    # host absolute path never appears in agent-visible tool results.
    lib_exists = config.library_dir.exists()
    checks.append(
        DoctorCheckItem(
            check="library_dir",
            status="ok" if lib_exists else "missing",
            path=".",
        )
    )

    # Playwright
    checks.append(
        DoctorCheckItem(
            check="playwright",
            status="ok" if find_spec("playwright") else "missing",
        )
    )

    # Retired models
    from distill.llm.router import RETIRED_MODELS, RETIREMENT_DATE

    model_fields = [
        "xai_fast_model",
        "xai_premium_model",
        "xai_analysis_model",
        "xai_rerank_model",
        "xai_synthesis_model",
        "xai_site_model",
        "accordion_section_model",
    ]
    for field in model_fields:
        value = getattr(config, field, "")
        if value and value in RETIRED_MODELS:
            checks.append(
                DoctorCheckItem(
                    check="retired_model",
                    status="warning",
                    field=field,
                    model=value,
                    retirement_date=RETIREMENT_DATE,
                    replacement=RETIRED_MODELS[value],
                )
            )

    # "not_set" = an optional key (gemini/openai) is absent -- not a failure.
    # "missing" (required xai absent), "invalid" (present but auth-rejected),
    # "unknown" (present but unverifiable), and "skipped" (live validation
    # blocked by policy) flip the overall status to warning.
    all_ok = all(c.status in ("ok", "optional", "not_set") for c in checks)
    return DoctorResult(
        outcome="ok" if all_ok else "degraded",
        reason="ok" if all_ok else "warning",
        data=DoctorData(checks=checks),
    )
