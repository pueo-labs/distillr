# pyright: strict
"""Site routes - captured website overview and individual page reader."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from distill.config import DistillConfig
from distill.library.paths import artifact_exists, find_artifact
from distill.web._helpers import (
    confine_subdir,
    estimate_reading_stats,
    load_verify_summary,
    read_web_json,
    read_web_text,
    relative_artifact_path,
    resolve_artifact_backlinks,
    safe_http_url,
    sibling_source_nav,
)

router = APIRouter()


def _collect_site_pages(site_dir: Path, library_dir: Path) -> list[dict[str, object]]:
    pages_dir = site_dir / "pages"
    if not pages_dir.is_dir():
        return []
    pages: list[dict[str, object]] = []
    for page_dir in sorted(pages_dir.iterdir(), key=lambda p: p.name.casefold()):
        if not page_dir.is_dir():
            continue
        meta = read_web_json(page_dir / "metadata.json", library_dir)
        has_insights = artifact_exists(page_dir, "insights")
        has_content = artifact_exists(page_dir, "content")
        pages.append(
            {
                "slug": page_dir.name,
                "title": str(meta.get("title") or page_dir.name.replace("-", " ")),
                "url": safe_http_url(meta.get("url")),
                "has_insights": has_insights,
                "has_content": has_content,
                "verify": load_verify_summary(page_dir, library_dir),
            }
        )
    return pages


@router.get("/topics/{topic}/sites/{site}")
async def site_detail(request: Request, topic: str, site: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    site_dir = confine_subdir(topic_dir / "sites", site)
    if not site_dir.is_dir():
        raise HTTPException(status_code=404)

    pages = _collect_site_pages(site_dir, config.library_dir)
    synthesis = read_web_text(
        find_artifact(site_dir, "site_synthesis", identity=f"{topic}_{site}"),
        config.library_dir,
    )
    manifest = read_web_json(site_dir / "manifest.json", config.library_dir)
    seed_url = safe_http_url(manifest.get("seed_url") or manifest.get("url"))

    return templates.TemplateResponse(
        request,
        "site_detail.html",
        {
            "request": request,
            "topic": topic,
            "site": site,
            "seed_url": seed_url,
            "pages": pages,
            "page_count": len(pages),
            "synthesis": synthesis,
        },
    )


@router.get("/topics/{topic}/sites/{site}/pages/{page}")
async def site_page_detail(request: Request, topic: str, site: str, page: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    site_dir = confine_subdir(topic_dir / "sites", site)
    page_dir = confine_subdir(site_dir / "pages", page)
    if not page_dir.is_dir():
        raise HTTPException(status_code=404)

    meta = read_web_json(page_dir / "metadata.json", config.library_dir)
    insights_path = find_artifact(page_dir, "insights")
    content_path = find_artifact(page_dir, "content")
    insights = read_web_text(insights_path, config.library_dir)
    content = read_web_text(content_path, config.library_dir)
    verify = load_verify_summary(page_dir, config.library_dir)
    reading = estimate_reading_stats(insights or content)
    artifact_rel_path = relative_artifact_path(
        insights_path if insights else content_path,
        config.library_dir,
    )
    backlinks = resolve_artifact_backlinks(
        config.library_dir, artifact_rel_path, aliases=(page, f"{page}_Insights")
    )
    prev_item, next_item = sibling_source_nav(
        site_dir / "pages",
        page,
        f"/topics/{quote(topic, safe='')}/sites/{quote(site, safe='')}/pages",
        config.library_dir,
    )

    return templates.TemplateResponse(
        request,
        "site_page_detail.html",
        {
            "request": request,
            "topic": topic,
            "site": site,
            "page": page,
            "title": str(meta.get("title") or page.replace("-", " ")),
            "external_url": safe_http_url(meta.get("url")),
            "meta": meta,
            "insights": insights,
            "content": content,
            "verify": verify,
            "reading": reading,
            "artifact_rel_path": artifact_rel_path,
            "backlinks": backlinks,
            "prev_item": prev_item,
            "next_item": next_item,
        },
    )
