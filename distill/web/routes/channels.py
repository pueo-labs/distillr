"""Channel routes — channel detail with video list."""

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


def _collect_videos(config: DistillConfig, topic: str, channel: str) -> list[dict[str, object]]:
    videos_dir = config.videos_dir(topic, channel)
    if not videos_dir.exists():
        return []
    vid_list: list[dict[str, object]] = []
    for vid_dir in videos_dir.iterdir():
        if not vid_dir.is_dir():
            continue
        meta_text = read_confined_text(
            vid_dir / "metadata.json",
            config.library_dir,
            max_bytes=_MAX_WEB_METADATA_BYTES,
        )
        if meta_text is None:
            continue
        try:
            raw = strict_json_loads(meta_text)
        except LENIENT_LOCAL_JSON_ERRORS:
            continue
        if not isinstance(raw, dict):
            continue
        meta = cast(dict[str, object], raw)
        meta["_slug"] = vid_dir.name
        meta["_has_insights"] = artifact_exists(vid_dir, "insights")
        meta["_has_transcript"] = artifact_exists(vid_dir, "transcript", extension="txt")
        vid_list.append(meta)
    vid_list.sort(key=lambda v: str(v.get("upload_date", "")), reverse=True)
    return vid_list


@router.get("/topics/{topic}/channels/{channel}")
async def channel_detail(request: Request, topic: str, channel: str):
    config = request.app.state.config
    templates = request.app.state.templates
    lib = Library(config)

    ch_info = lib.get_channel_by_name(topic, channel)
    videos = _collect_videos(config, topic, channel)
    channel_dir = config.channel_dir(topic, channel)

    synthesis = (
        read_confined_text(
            find_artifact(channel_dir, "synthesis", identity=f"{topic}_{channel}"),
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )

    context = (
        read_confined_text(
            channel_dir / "channel_context.md",
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )

    return templates.TemplateResponse(
        request,
        "channel_detail.html",
        {
            "request": request,
            "topic": topic,
            "channel": channel,
            "ch_info": ch_info,
            "videos": videos,
            "synthesis": synthesis,
            "context": context,
            "video_count": len(videos),
        },
    )
