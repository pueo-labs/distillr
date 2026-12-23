# pyright: strict
"""Topic routes - list and detail views."""

from __future__ import annotations

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.library import Library
from distill.library.paths import artifact_exists, find_artifact
from distill.web._helpers import (
    confine_subdir,
    estimate_reading_stats,
    format_authors,
    load_paper_capture_info,
    load_verify_summary,
    read_web_json,
    read_web_text,
    relative_artifact_path,
)
from distill.web.routes.answers import collect_topic_answers
from distill.web.routes.evidence import collect_topic_evidence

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
            1
            for d in papers_dir.iterdir()
            if d.is_dir() and (artifact_exists(d, "paper") or artifact_exists(d, "insights"))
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
        "total_sources": video_count + site_count + paper_count,
        "has_synthesis": has_synthesis,
        "has_report": has_report,
        "has_brief": has_brief,
    }


def _collect_sites(config: DistillConfig, topic: str) -> list[dict[str, object]]:
    sites: list[dict[str, object]] = []
    sites_dir = config.sites_dir(topic)
    if not sites_dir.exists():
        return sites
    for site_dir in sorted(sites_dir.iterdir(), key=lambda p: p.name.casefold()):
        if not site_dir.is_dir():
            continue
        page_count = 0
        pages_dir = site_dir / "pages"
        if pages_dir.exists():
            page_count = sum(
                1 for p in pages_dir.iterdir() if p.is_dir() and artifact_exists(p, "content")
            )
        has_synthesis = artifact_exists(
            site_dir, "site_synthesis", identity=f"{topic}_{site_dir.name}"
        )
        sites.append(
            {
                "name": site_dir.name,
                "page_count": page_count,
                "has_synthesis": has_synthesis,
            }
        )
    return sites


def _collect_papers(config: DistillConfig, topic: str) -> list[dict[str, object]]:
    papers: list[dict[str, object]] = []
    papers_dir = config.papers_dir(topic)
    if not papers_dir.exists():
        return papers
    for paper_dir in sorted(papers_dir.iterdir(), key=lambda p: p.name.casefold()):
        if not paper_dir.is_dir():
            continue
        meta = read_web_json(paper_dir / "metadata.json", config.library_dir)
        authors = format_authors(meta.get("authors"), limit=3)
        capture_info = load_paper_capture_info(paper_dir, config.library_dir)
        papers.append(
            {
                "slug": paper_dir.name,
                "title": str(meta.get("title") or paper_dir.name),
                "authors": authors,
                "published": str(meta.get("published") or meta.get("year") or ""),
                "has_insights": artifact_exists(paper_dir, "insights"),
                "capture_info": capture_info,
                "verify": load_verify_summary(paper_dir, config.library_dir),
            }
        )
    return papers


@router.get("/topics")
async def topic_list(request: Request):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)
    topics = [_topic_summary(config, lib, t) for t in lib.get_corpus_topics()]
    return templates.TemplateResponse(
        request, "topic_list.html", {"request": request, "topics": topics}
    )


@router.get("/topics/{topic}")
async def topic_detail(request: Request, topic: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    lib = Library(config)
    summary = _topic_summary(config, lib, topic)

    synthesis_path = find_artifact(topic_dir, "topic_synthesis", identity=topic)
    brief_path = find_artifact(topic_dir, "brief", identity=topic)
    report_path = find_artifact(topic_dir, "report", identity=topic)

    synthesis = read_web_text(synthesis_path, config.library_dir)
    brief = read_web_text(brief_path, config.library_dir)
    report = read_web_text(report_path, config.library_dir)
    sites = _collect_sites(config, topic)
    papers = _collect_papers(config, topic)
    answers = collect_topic_answers(config, topic)
    evidence = collect_topic_evidence(config, topic)

    default_tab = "channels"
    if not summary["channel_count"]:
        if synthesis:
            default_tab = "synthesis"
        elif papers:
            default_tab = "papers"
        elif sites:
            default_tab = "sites"
        elif report:
            default_tab = "report"
        elif brief:
            default_tab = "brief"

    return templates.TemplateResponse(
        request,
        "topic_detail.html",
        {
            "request": request,
            "topic": summary,
            "default_tab": default_tab,
            "synthesis": synthesis,
            "synthesis_path": relative_artifact_path(synthesis_path, config.library_dir),
            "synthesis_stats": estimate_reading_stats(synthesis),
            "brief": brief,
            "brief_path": relative_artifact_path(brief_path, config.library_dir),
            "brief_stats": estimate_reading_stats(brief),
            "report": report,
            "report_path": relative_artifact_path(report_path, config.library_dir),
            "report_stats": estimate_reading_stats(report),
            "sites": sites,
            "papers": papers,
            "answers": answers,
            "evidence": evidence,
        },
    )
