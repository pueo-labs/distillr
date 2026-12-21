# pyright: strict
"""Read-only BM25 corpus search routes (HTML workspace + JSON palette API)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from distill.config import DistillConfig
from distill.library import Library
from distill.pipeline.search import (
    MAX_SEARCH_RESULTS,
    SearchResult,
    search_all_topics,
    search_corpus,
)
from distill.web._helpers import (
    read_web_json,
    resolve_search_result_target,
    split_highlighted_preview,
)

router = APIRouter()

_DEFAULT_HTML_LIMIT = 30
_DEFAULT_API_LIMIT = 12


def _metadata_title(config: DistillConfig, rel_path: str) -> str:
    artifact_dir = (config.library_dir / Path(rel_path)).parent
    meta = read_web_json(artifact_dir / "metadata.json", config.library_dir)
    title = meta.get("title")
    return title.strip() if isinstance(title, str) and title.strip() else ""


def _format_hit(
    config: DistillConfig, result: SearchResult, query: str = "", *, include_html: bool = False
) -> dict[str, object]:
    target = resolve_search_result_target(result.path)
    label = _metadata_title(config, result.path) or target["label"]
    row: dict[str, object] = {
        "path": result.path,
        "url": target["url"],
        "topic": target["topic"],
        "label": label,
        "section": target["section"],
        "preview": result.preview,
        "score": round(result.score, 2),
        "artifact_type": result.artifact_type,
        "origin": result.origin,
    }
    if include_html:
        row["preview_segments"] = split_highlighted_preview(result.preview, query)
    return row


def _run_corpus_search(
    config: DistillConfig,
    topics: list[str],
    query: str,
    *,
    topic_filter: str = "",
    artifact_filter: str = "",
    origin_filter: str = "",
    limit: int = _DEFAULT_HTML_LIMIT,
    include_html: bool = False,
) -> tuple[list[dict[str, object]], str]:
    cleaned = query.strip()
    if not cleaned:
        return [], ""

    if topic_filter:
        if topic_filter not in topics:
            return [], ""
        selected_topics = [topic_filter]
    else:
        selected_topics = topics
    if not selected_topics:
        return [], ""

    raw_hits: list[SearchResult]
    if topic_filter:
        per_topic_limit = min(MAX_SEARCH_RESULTS, max(limit, 10))
        try:
            raw_hits = search_corpus(config, topic_filter, cleaned, limit=per_topic_limit)
        except ValueError as exc:
            return [], str(exc)
    else:
        unified_limit = min(MAX_SEARCH_RESULTS, max(limit * 2, 20))
        try:
            raw_hits = search_all_topics(config, cleaned, limit=unified_limit)
        except ValueError as exc:
            return [], str(exc)

    if artifact_filter:
        raw_hits = [hit for hit in raw_hits if hit.artifact_type == artifact_filter]
    if origin_filter in {"source", "derived"}:
        raw_hits = [hit for hit in raw_hits if hit.origin == origin_filter]

    raw_hits.sort(key=lambda hit: (-hit.score, hit.path))
    return [
        _format_hit(config, hit, cleaned, include_html=include_html) for hit in raw_hits[:limit]
    ], ""


@router.get("/search")
async def search_page(
    request: Request,
    q: str = "",
    topic: str = "",
    kind: str = "",
    origin: str = "",
):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)
    topics = lib.get_corpus_topics()
    selected_origin = origin if origin in {"source", "derived"} else ""
    results, error = _run_corpus_search(
        config,
        topics,
        q,
        topic_filter=topic,
        artifact_filter=kind,
        origin_filter=selected_origin,
        limit=_DEFAULT_HTML_LIMIT,
        include_html=True,
    )
    return templates.TemplateResponse(
        request,
        "search.html",
        {
            "request": request,
            "query": q.strip(),
            "selected_topic": topic,
            "selected_kind": kind,
            "selected_origin": selected_origin,
            "topics": topics,
            "results": results,
            "error": error,
        },
    )


@router.get("/api/search")
async def search_api(
    request: Request,
    q: str = "",
    topic: str = "",
    kind: str = "",
    origin: str = "",
    limit: int = _DEFAULT_API_LIMIT,
) -> JSONResponse:
    config: DistillConfig = request.app.state.config
    lib = Library(config)
    topics = lib.get_corpus_topics()
    bounded_limit = max(1, min(limit, MAX_SEARCH_RESULTS))
    selected_origin = origin if origin in {"source", "derived"} else ""
    results, error = _run_corpus_search(
        config,
        topics,
        q,
        topic_filter=topic,
        artifact_filter=kind,
        origin_filter=selected_origin,
        limit=bounded_limit,
    )
    status_code = 400 if error else 200
    return JSONResponse(
        {"query": q.strip(), "results": results, "error": error},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )
