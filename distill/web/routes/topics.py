"""Topic routes — list and detail views."""

import contextlib
from typing import cast

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.library import Library
from distill.library.confined import read_confined_text
from distill.library.paths import artifact_exists, find_artifact
from distill.parsing import LENIENT_LOCAL_JSON_ERRORS, strict_json_loads

_MAX_WEB_METADATA_BYTES = 512 * 1024
_MAX_WEB_ARTIFACT_BYTES = 4 * 1024 * 1024

router = APIRouter()


def _topic_summary(config: DistillConfig, lib: Library, topic: str) -> dict[str, object]:
    channels = lib.get_channels(topic)
    video_count = 0
    for ch in channels:
        vdir = config.channel_dir(topic, ch.name) / "videos"
        if vdir.exists():
            video_count += sum(
                1 for d in vdir.iterdir() if d.is_dir() and artifact_exists(d, "insights")
            )
    site_count = 0
    sites_dir = config.sites_dir(topic)
    if sites_dir.exists():
        site_count = sum(1 for d in sites_dir.iterdir() if d.is_dir())
    paper_count = 0
    papers_dir = config.papers_dir(topic)
    if papers_dir.exists():
        paper_count = sum(
            1 for d in papers_dir.iterdir() if d.is_dir() and artifact_exists(d, "paper")
        )
    topic_dir = config.topic_dir(topic)
    has_synthesis = artifact_exists(topic_dir, "topic_synthesis", identity=topic)
    has_report = artifact_exists(topic_dir, "report", identity=topic)
    has_brief = artifact_exists(topic_dir, "brief", identity=topic)
    return {
        "name": topic,
        "channels": channels,
        "channel_count": len(channels),
        "video_count": video_count,
        "site_count": site_count,
        "paper_count": paper_count,
        "has_synthesis": has_synthesis,
        "has_report": has_report,
        "has_brief": has_brief,
    }


@router.get("/topics")
async def topic_list(request: Request):
    config = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)
    topics = [_topic_summary(config, lib, t) for t in lib.get_topics()]
    return templates.TemplateResponse(
        request, "topic_list.html", {"request": request, "topics": topics}
    )


@router.get("/topics/{topic}")
async def topic_detail(request: Request, topic: str):
    config = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)
    summary = _topic_summary(config, lib, topic)
    topic_dir = config.topic_dir(topic)

    synthesis = (
        read_confined_text(
            find_artifact(topic_dir, "topic_synthesis", identity=topic),
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )
    brief = (
        read_confined_text(
            find_artifact(topic_dir, "brief", identity=topic),
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )

    # Gather sites
    sites: list[dict[str, object]] = []
    sites_dir = config.sites_dir(topic)
    if sites_dir.exists():
        for site_dir in sites_dir.iterdir():
            if not site_dir.is_dir():
                continue
            page_count = 0
            pages_dir = site_dir / "pages"
            if pages_dir.exists():
                page_count = sum(
                    1 for p in pages_dir.iterdir() if p.is_dir() and artifact_exists(p, "content")
                )
            sites.append({"name": site_dir.name, "page_count": page_count})

    # Gather papers
    papers: list[dict[str, object]] = []
    papers_dir = config.papers_dir(topic)
    if papers_dir.exists():
        for paper_dir in papers_dir.iterdir():
            if not paper_dir.is_dir():
                continue
            meta: dict[str, object] = {}
            meta_text = read_confined_text(
                paper_dir / "metadata.json",
                config.library_dir,
                max_bytes=_MAX_WEB_METADATA_BYTES,
            )
            if meta_text is not None:
                with contextlib.suppress(*LENIENT_LOCAL_JSON_ERRORS):
                    raw = strict_json_loads(meta_text)
                    if isinstance(raw, dict):
                        meta = cast(dict[str, object], raw)
            papers.append(
                {
                    "slug": paper_dir.name,
                    "title": meta.get("title", paper_dir.name),
                }
            )

    return templates.TemplateResponse(
        request,
        "topic_detail.html",
        {
            "request": request,
            "topic": summary,
            "synthesis": synthesis,
            "brief": brief,
            "sites": sites,
            "papers": papers,
        },
    )
