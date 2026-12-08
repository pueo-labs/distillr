# pyright: strict
"""Channel routes - channel detail with video list."""

from __future__ import annotations

from fastapi import APIRouter, Request

from distill.config import DistillConfig
from distill.library import Library
from distill.library.paths import artifact_exists, find_artifact
from distill.web._helpers import (
    confine_subdir,
    estimate_reading_stats,
    load_verify_summary,
    read_web_json,
    read_web_text,
    safe_http_url,
)

router = APIRouter()


def _collect_videos(config: DistillConfig, topic: str, channel: str) -> list[dict[str, object]]:
    videos_dir = config.videos_dir(topic, channel)
    if not videos_dir.exists():
        return []
    vid_list: list[dict[str, object]] = []
    for vid_dir in videos_dir.iterdir():
        if not vid_dir.is_dir():
            continue
        meta = read_web_json(vid_dir / "metadata.json", config.library_dir)
        if not meta:
            continue
        meta["_slug"] = vid_dir.name
        meta["_has_insights"] = artifact_exists(vid_dir, "insights")
        meta["_has_transcript"] = artifact_exists(vid_dir, "transcript", extension="txt")
        meta["_verify"] = load_verify_summary(vid_dir, config.library_dir)
        vid_list.append(meta)
    vid_list.sort(key=lambda v: str(v.get("upload_date", "")), reverse=True)
    return vid_list


@router.get("/topics/{topic}/channels/{channel}")
async def channel_detail(request: Request, topic: str, channel: str):
    config: DistillConfig = request.app.state.config
    templates = request.app.state.templates
    topic_dir = confine_subdir(config.topics_dir(), topic)
    channel_dir = confine_subdir(topic_dir / "channels", channel)
    lib = Library(config)

    ch_info = lib.get_channel_by_name(topic, channel)
    channel_url = safe_http_url(ch_info.url if ch_info else None)
    videos = _collect_videos(config, topic, channel)

    synthesis = read_web_text(
        find_artifact(channel_dir, "synthesis", identity=f"{topic}_{channel}"),
        config.library_dir,
    )
    context = read_web_text(channel_dir / "channel_context.md", config.library_dir)

    return templates.TemplateResponse(
        request,
        "channel_detail.html",
        {
            "request": request,
            "topic": topic,
            "channel": channel,
            "ch_info": ch_info,
            "channel_url": channel_url,
            "videos": videos,
            "synthesis": synthesis,
            "synthesis_stats": estimate_reading_stats(synthesis),
            "context": context,
            "video_count": len(videos),
        },
    )
