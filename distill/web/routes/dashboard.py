# pyright: strict
"""Dashboard route - main overview page."""

from __future__ import annotations

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.library.paths import artifact_exists
from distill.pipeline.dashboard_data import dashboard_snapshot
from distill.pipeline.dashboard_records import DashboardSnapshot
from distill.web._helpers import collect_recent_documents

router = APIRouter()


def _topic_meta_label(config: DistillConfig, snapshot: DashboardSnapshot, topic: str) -> str:
    channels = len(snapshot["lib"].get_channels(topic))
    papers_dir = config.papers_dir(topic)
    papers = (
        sum(
            1
            for d in papers_dir.iterdir()
            if d.is_dir() and (artifact_exists(d, "paper") or artifact_exists(d, "insights"))
        )
        if papers_dir.is_dir()
        else 0
    )
    sites_dir = config.sites_dir(topic)
    sites = sum(1 for d in sites_dir.iterdir() if d.is_dir()) if sites_dir.is_dir() else 0
    parts: list[str] = []
    if channels:
        parts.append(f"{channels} ch")
    if papers:
        parts.append(f"{papers} paper" + ("" if papers == 1 else "s"))
    if sites:
        parts.append(f"{sites} site" + ("" if sites == 1 else "s"))
    return " · ".join(parts) if parts else "0 sources"


def _recent_spend_label(snapshot: DashboardSnapshot) -> str:
    recent_spend = snapshot["recent_spend"]
    if recent_spend is None:
        return "Unavailable"
    has_external_unknown = any(
        entry.get("cost_status") == "external_unknown" or bool(entry.get("external_cost_unknown"))
        for entry in snapshot["recent_runs"]
    )
    if has_external_unknown:
        return f"${recent_spend:.2f} + ext"
    return f"${recent_spend:.2f}"


@router.get("/")
async def index(request: Request):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    snapshot = dashboard_snapshot(config)
    topics = list(snapshot["topics"])
    recent_documents = collect_recent_documents(config, topics, limit=4)
    topic_meta = {topic: _topic_meta_label(config, snapshot, topic) for topic in topics[:8]}
    recent_spend_display = _recent_spend_label(snapshot)

    from importlib.metadata import version

    ver = "dev"
    for dist in ("distillr", "distill"):
        try:
            found = version(dist)
        except Exception:  # never let version lookup 500 the dashboard
            continue
        if found:
            ver = found
            break

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "request": request,
            "version": ver,
            "recent_documents": recent_documents,
            "topic_meta": topic_meta,
            "recent_spend_display": recent_spend_display,
            **snapshot,
        },
    )
