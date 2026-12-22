# pyright: strict
"""Read-only Evidence, Trust, Verification, and Contested Concepts desk."""

from __future__ import annotations

from pathlib import Path
from typing import TypedDict

from fastapi import APIRouter, Query, Request
from starlette.responses import JSONResponse, PlainTextResponse

from distill.concepts.contradictions import ContestedConcept, find_contested
from distill.config import DistillConfig
from distill.library import Library
from distill.pipeline.audit import collect_staleness, collect_verify_rollup
from distill.pipeline.audit_records import StalePromptRecord
from distill.pipeline.evidence_matrix import (
    build_evidence_matrix,
    evidence_matrix_to_dict,
    render_evidence_matrix_markdown,
)
from distill.pipeline.impact import (
    build_impact_report,
    impact_report_to_dict,
    render_impact_report_markdown,
)
from distill.web._helpers import resolve_artifact_backlinks, resolve_search_result_target

router = APIRouter()


class ContestedConceptRow(TypedDict):
    topic: str
    name: str
    slug: str
    kind: str
    is_entity: bool
    source_count: int
    helpful_lower: int
    helpful_count: int
    harmful_lower: int
    harmful_count: int
    neutral_count: int
    confirmed_disagreement: bool
    bounds_label: str


class FlaggedClaimRow(TypedDict):
    topic: str
    insight: str
    label: str
    url: str
    token: str
    kind: str
    context: str


class TopicEvidenceRow(TypedDict):
    topic: str
    insights_total: int
    checked: int
    clean: int
    unverified: int
    verified_pct: int
    flagged: list[FlaggedClaimRow]
    contested: list[ContestedConceptRow]
    confirmed_contested: int
    possible_contested: int
    stale_count: int
    stale_items: list[StalePromptRecord]


def _format_contested_row(topic: str, item: ContestedConcept) -> ContestedConceptRow:
    return {
        "topic": topic,
        "name": item.name,
        "slug": item.slug,
        "kind": item.kind or "concept",
        "is_entity": item.is_entity,
        "source_count": item.source_count,
        "helpful_lower": item.helpful_lower,
        "helpful_count": item.helpful_count,
        "harmful_lower": item.harmful_lower,
        "harmful_count": item.harmful_count,
        "neutral_count": item.neutral_count,
        "confirmed_disagreement": item.confirmed_disagreement,
        "bounds_label": item.format_bounds(),
    }


def _flag_target_url(topic: str, insight_label: str) -> tuple[str, str]:
    normalized = insight_label.replace("\\", "/").lstrip("/")
    rel = normalized if normalized.startswith("topics/") else f"topics/{topic}/{normalized}"
    target = resolve_search_result_target(rel)
    url = target["url"]
    if (
        any(seg in url for seg in ("/papers/", "/videos/", "/pages/"))
        and "?" not in url
        and "#" not in url
    ):
        url = f"{url}?split=1"
    return url, target["label"]


def _contested_sort_key(row: ContestedConceptRow) -> tuple[bool, int, str]:
    return (not row["confirmed_disagreement"], -row["source_count"], row["name"].casefold())


def collect_topic_evidence(config: DistillConfig, topic: str) -> TopicEvidenceRow:
    """Collect deterministic, zero-cost verification, staleness, and contested state for one topic."""
    topic_dir: Path = config.topic_dir(topic)
    if not topic_dir.is_dir():
        return {
            "topic": topic,
            "insights_total": 0,
            "checked": 0,
            "clean": 0,
            "unverified": 0,
            "verified_pct": 0,
            "flagged": [],
            "contested": [],
            "confirmed_contested": 0,
            "possible_contested": 0,
            "stale_count": 0,
            "stale_items": [],
        }

    verify = collect_verify_rollup(topic_dir)
    staleness = collect_staleness(topic_dir)
    contested_raw = find_contested(topic_dir)

    flagged_rows: list[FlaggedClaimRow] = []
    for flag in verify.flagged:
        url, label = _flag_target_url(topic, flag["insight"])
        flagged_rows.append(
            {
                "topic": topic,
                "insight": flag["insight"],
                "label": label,
                "url": url,
                "token": flag["token"],
                "kind": flag["kind"],
                "context": flag["context"],
            }
        )

    contested_rows = [_format_contested_row(topic, item) for item in contested_raw]
    contested_rows.sort(key=_contested_sort_key)
    confirmed_count = sum(1 for row in contested_rows if row["confirmed_disagreement"])
    verified_pct = (
        round((verify.clean / verify.insights_total) * 100) if verify.insights_total > 0 else 0
    )

    return {
        "topic": topic,
        "insights_total": verify.insights_total,
        "checked": verify.checked,
        "clean": verify.clean,
        "unverified": verify.unverified,
        "verified_pct": verified_pct,
        "flagged": flagged_rows,
        "contested": contested_rows,
        "confirmed_contested": confirmed_count,
        "possible_contested": len(contested_rows) - confirmed_count,
        "stale_count": len(staleness.stale),
        "stale_items": list(staleness.stale[:20]),
    }


@router.get("/evidence")
async def evidence_page(request: Request):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)
    topics = lib.get_corpus_topics()

    topic_rows: list[TopicEvidenceRow] = []
    all_flagged: list[FlaggedClaimRow] = []
    all_contested: list[ContestedConceptRow] = []
    total_insights = 0
    total_clean = 0
    total_checked = 0
    total_stale = 0
    confirmed_contested = 0

    for topic in topics:
        ev = collect_topic_evidence(config, topic)
        topic_rows.append(ev)
        total_insights += ev["insights_total"]
        total_clean += ev["clean"]
        total_checked += ev["checked"]
        total_stale += ev["stale_count"]
        confirmed_contested += ev["confirmed_contested"]
        all_flagged.extend(ev["flagged"])
        all_contested.extend(ev["contested"])

    all_contested.sort(key=_contested_sort_key)
    overall_verified_pct = round((total_clean / total_insights) * 100) if total_insights > 0 else 0

    return templates.TemplateResponse(
        request,
        "evidence.html",
        {
            "request": request,
            "topics": topics,
            "topic_rows": topic_rows,
            "total_insights": total_insights,
            "total_clean": total_clean,
            "total_checked": total_checked,
            "overall_verified_pct": overall_verified_pct,
            "all_flagged": all_flagged[:40],
            "total_flagged": len(all_flagged),
            "all_contested": all_contested[:40],
            "total_contested": len(all_contested),
            "confirmed_contested": confirmed_contested,
            "possible_contested": len(all_contested) - confirmed_contested,
            "total_stale": total_stale,
        },
    )


@router.get("/api/evidence-matrix", response_model=None)
async def evidence_matrix_api(
    request: Request,
    topic: str = "all",
    output_format: str = Query("json", alias="format"),
) -> JSONResponse | PlainTextResponse:
    """Return the deterministic Living Evidence Matrix as JSON or Markdown ($0 spend)."""
    config: DistillConfig = request.app.state.config
    matrix = build_evidence_matrix(config, topic=topic.strip() or "all")
    if output_format.strip().lower() in {"md", "markdown"}:
        return PlainTextResponse(
            render_evidence_matrix_markdown(matrix),
            media_type="text/markdown; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        evidence_matrix_to_dict(matrix),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/backlinks")
async def backlinks_api(
    request: Request,
    target: str = "",
) -> JSONResponse:
    """Return inbound wiki-link citations referencing a corpus artifact stem or path."""
    config: DistillConfig = request.app.state.config
    cleaned = target.strip()
    rows = resolve_artifact_backlinks(config.library_dir, cleaned)
    return JSONResponse(
        {"target": cleaned, "count": len(rows), "backlinks": rows},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/impact", response_model=None)
async def impact_api(
    request: Request,
    topic: str = "all",
    output_format: str = Query("json", alias="format"),
) -> JSONResponse | PlainTextResponse:
    """Return the deterministic Citation Impact & Selective-Refresh Report ($0 spend)."""
    config: DistillConfig = request.app.state.config
    report = build_impact_report(config, topic=topic.strip() or "all")
    if output_format.strip().lower() in {"md", "markdown"}:
        return PlainTextResponse(
            render_impact_report_markdown(report),
            media_type="text/markdown; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        impact_report_to_dict(report),
        headers={"Cache-Control": "no-store"},
    )
