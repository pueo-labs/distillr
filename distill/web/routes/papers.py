# pyright: strict
"""Paper routes - individual paper detail reader."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from distill.config import DistillConfig
from distill.library.paths import find_artifact
from distill.web._helpers import (
    confine_subdir,
    estimate_reading_stats,
    format_authors,
    load_paper_capture_info,
    load_verify_summary,
    read_web_json,
    read_web_text,
    relative_artifact_path,
    resolve_artifact_backlinks,
    safe_http_url,
    sibling_source_nav,
)

router = APIRouter()


@router.get("/topics/{topic}/papers/{slug}")
async def paper_detail(request: Request, topic: str, slug: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    paper_dir = confine_subdir(topic_dir / "papers", slug)
    if not paper_dir.is_dir():
        raise HTTPException(status_code=404)

    meta = read_web_json(paper_dir / "metadata.json", config.library_dir)
    insights_path = find_artifact(paper_dir, "insights")
    paper_path = find_artifact(paper_dir, "paper")
    insights = read_web_text(insights_path, config.library_dir)
    paper_text = read_web_text(paper_path, config.library_dir)
    capture_info = load_paper_capture_info(paper_dir, config.library_dir, paper_text)
    verify = load_verify_summary(paper_dir, config.library_dir)
    reading = estimate_reading_stats(insights or paper_text)
    artifact_rel_path = relative_artifact_path(
        insights_path if insights else paper_path,
        config.library_dir,
    )
    backlinks = resolve_artifact_backlinks(
        config.library_dir, artifact_rel_path, aliases=(slug, f"{slug}_Insights")
    )

    title = str(meta.get("title") or slug.replace("-", " ").replace("_", " "))
    authors = format_authors(meta.get("authors"))
    external_url = safe_http_url(meta.get("url") or meta.get("pdf_url"))
    published = str(meta.get("published") or meta.get("year") or "")
    arxiv_id = str(meta.get("arxiv_id") or "")
    prev_item, next_item = sibling_source_nav(
        config.papers_dir(topic),
        slug,
        f"/topics/{quote(topic, safe='')}/papers",
        config.library_dir,
    )

    return templates.TemplateResponse(
        request,
        "paper_detail.html",
        {
            "request": request,
            "topic": topic,
            "slug": slug,
            "title": title,
            "authors": authors,
            "published": published,
            "arxiv_id": arxiv_id,
            "external_url": external_url,
            "meta": meta,
            "insights": insights,
            "paper_text": paper_text,
            "capture_info": capture_info,
            "verify": verify,
            "reading": reading,
            "artifact_rel_path": artifact_rel_path,
            "backlinks": backlinks,
            "prev_item": prev_item,
            "next_item": next_item,
        },
    )
