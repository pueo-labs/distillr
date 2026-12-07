"""Video routes — individual video detail."""

import contextlib
from typing import cast

from fastapi import APIRouter, HTTPException, Request

from distill.library.confined import read_confined_text
from distill.library.paths import find_artifact
from distill.parsing import LENIENT_LOCAL_JSON_ERRORS, strict_json_loads

_MAX_WEB_METADATA_BYTES = 512 * 1024
_MAX_WEB_ARTIFACT_BYTES = 4 * 1024 * 1024

router = APIRouter()


@router.get("/topics/{topic}/channels/{channel}/videos/{slug}")
async def video_detail(request: Request, topic: str, channel: str, slug: str):
    config = request.app.state.config
    templates = request.app.state.templates

    # slug is a raw URL path param; confine it under the channel's videos/ dir
    # so a percent-encoded "../" cannot read arbitrary filesystem locations.
    base = config.videos_dir(topic, channel).resolve()
    vid_dir = (base / slug).resolve()
    if vid_dir != base and base not in vid_dir.parents:
        raise HTTPException(status_code=404)
    meta: dict[str, object] = {}
    meta_text = read_confined_text(
        vid_dir / "metadata.json",
        config.library_dir,
        max_bytes=_MAX_WEB_METADATA_BYTES,
    )
    if meta_text is not None:
        with contextlib.suppress(*LENIENT_LOCAL_JSON_ERRORS):
            raw = strict_json_loads(meta_text)
            if isinstance(raw, dict):
                meta = cast(dict[str, object], raw)

    insights = (
        read_confined_text(
            find_artifact(vid_dir, "insights"),
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
    )
    transcript = (
        read_confined_text(
            find_artifact(vid_dir, "transcript", extension="txt"),
            config.library_dir,
            max_bytes=_MAX_WEB_ARTIFACT_BYTES,
        )
        or ""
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
            "insights": insights,
            "transcript": transcript,
        },
    )
