# pyright: strict
"""Cost routes - spending history and rollups."""

from __future__ import annotations

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.llm.telemetry import top_n_by_tokens
from distill.pipeline.cost_history import (
    cost_history_integrity_message,
    scan_confined_cost_log,
    select_cost_log_path,
)
from distill.pipeline.dashboard_data import (
    source_cost_rollups,
    sum_recent_cost,
    topic_cost_rollups,
)

router = APIRouter()


@router.get("/costs")
async def costs_page(request: Request):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates

    ops_log = config.library_dir / ".distill" / "cost_log.jsonl"
    legacy_log = config.library_dir / "cost_log.jsonl"
    cost_log = select_cost_log_path(config.library_dir) or ops_log
    cost_scan = scan_confined_cost_log(cost_log, config.library_dir)
    all_entries = list(cost_scan.rows)
    total_spend = sum_recent_cost(all_entries) if cost_scan.complete else None
    has_external_unknown = any(
        entry.get("cost_status") == "external_unknown" or bool(entry.get("external_cost_unknown"))
        for entry in all_entries
    )
    aggregate_available = total_spend is not None
    recent_entries = all_entries[-20:]
    topic_rollups = (
        topic_cost_rollups(all_entries, days=30, limit=10) if aggregate_available else []
    )
    source_rollups = source_cost_rollups(all_entries, days=30) if aggregate_available else []
    max_topic_cost = max((cost for _, cost, _ in topic_rollups), default=0.0)
    max_source_cost = max((cost for _, cost, _ in source_rollups), default=0.0)
    biggest_prompts = [
        {
            "timestamp": record.timestamp,
            "workload_tag": record.workload_tag,
            "call_type": record.call_type,
            "model": record.model,
            "provider": record.provider_name or record.provider_type,
            "total_tokens": record.input_tokens + record.output_tokens,
            "tokens_label": f"{record.input_tokens + record.output_tokens:,}",
            "elapsed_seconds": record.elapsed_seconds,
        }
        for record in top_n_by_tokens(str(config.library_dir / ".distill"), n=10)
    ]

    return templates.TemplateResponse(
        request,
        "costs.html",
        {
            "request": request,
            "entries": list(reversed(recent_entries)),
            "total_runs": len(all_entries),
            "total_spend": total_spend,
            "has_external_unknown": has_external_unknown,
            "cost_aggregate_available": aggregate_available,
            "cost_history": cost_scan.coverage(),
            "cost_history_message": (
                cost_history_integrity_message(cost_log, cost_scan)
                if not cost_scan.complete
                else (
                    "Valid cost values exceed the supported aggregate range. "
                    "Retained runs remain visible, but totals and rollups are unavailable."
                    if not aggregate_available
                    else ""
                )
            ),
            "topic_rollups": topic_rollups,
            "source_rollups": source_rollups,
            "max_topic_cost": max_topic_cost,
            "max_source_cost": max_source_cost,
            "biggest_prompts": biggest_prompts,
            "cost_log_path": str(ops_log),
            "legacy_cost_log_path": str(legacy_log),
            "telemetry_path": str(config.library_dir / ".distill" / "telemetry.jsonl"),
        },
    )
