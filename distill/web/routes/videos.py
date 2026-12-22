# pyright: strict
"""Video routes - individual video detail."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.library.paths import find_artifact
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


@router.get("/topics/{topic}/channels/{channel}/videos/{slug}")
async def video_detail(request: Request, topic: str, channel: str, slug: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates

    topic_dir = confine_subdir(config.topics_dir(), topic)
    channel_dir = confine_subdir(topic_dir / "channels", channel)
    vid_dir = confine_subdir(channel_dir / "videos", slug)
    meta = read_web_json(vid_dir / "metadata.json", config.library_dir)
    insights_path = find_artifact(vid_dir, "insights")
    insights = read_web_text(insights_path, config.library_dir)
    transcript = read_web_text(
        find_artifact(vid_dir, "transcript", extension="txt"),
        config.library_dir,
    )
    verify = load_verify_summary(vid_dir, config.library_dir)
    reading = estimate_reading_stats(insights)
    external_url = safe_http_url(meta.get("url"))
    artifact_rel_path = relative_artifact_path(insights_path, config.library_dir)
    backlinks = resolve_artifact_backlinks(
        config.library_dir, artifact_rel_path, aliases=(slug, f"{slug}_Insights")
    )
    prev_item, next_item = sibling_source_nav(
        config.videos_dir(topic, channel),
        slug,
        f"/topics/{quote(topic, safe='')}/channels/{quote(channel, safe='')}/videos",
        config.library_dir,
    )

    return templates.TemplateResponse(
        request,
        "video_detail.html",
        {
            "request": request,
            "topic": topic,
            "channel": channel,
            "slug": slug,
            "meta": meta,
            "external_url": external_url,
            "insights": insights,
            "transcript": transcript,
            "verify": verify,
            "reading": reading,
            "artifact_rel_path": artifact_rel_path,
            "backlinks": backlinks,
            "prev_item": prev_item,
            "next_item": next_item,
        },
    )
