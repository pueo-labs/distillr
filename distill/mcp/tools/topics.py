# pyright: strict
"""MCP tools — topics: process_video_url."""

from __future__ import annotations

from distill.library.paths import find_artifact
from distill.llm.availability import model_available
from distill.mcp._tool_schemas import ProcessVideoData, ProcessVideoResult
from distill.mcp.results import RefusalInfo
from distill.mcp.server import (
    agent_visible_path,
    capped_tracker,
    cost_summary,
    library,
    load_config,
    mcp,
    refuse_if_host_not_allowed,
    write_tool,
    write_tool_annotations,
)
from distill.youtube_urls import normalize_youtube_video_url

__all__: list[str] = []


@mcp.tool(
    title="Process a video URL",
    annotations=write_tool_annotations(destructive=False, idempotent=False, open_world=True),
)
@write_tool("process_video_url", result_model=ProcessVideoResult, ledger_command="video")
def process_video_url(url: str, topic: str = "ai") -> ProcessVideoResult:
    """Transcribe and analyze a single YouTube video.

    Args:
        url: YouTube video URL
        topic: Topic to file under
    """
    from distill.cli_shared import ensure_channel_context, process_video, resolve_video_channel_name
    from distill.ingestors.youtube.discovery import (
        get_video_info,
        resolve_channel_name,
        video_info_failure_message,
    )
    from distill.pipeline.summary import RunSummary

    canonical = normalize_youtube_video_url(url)
    if not canonical:
        return ProcessVideoResult(
            outcome="refused",
            reason="usage_error",
            error="URL is not a supported YouTube video URL.",
            refusal=RefusalInfo(action="process_video_url", phase="gate.usage").model_dump(
                exclude_none=True
            ),
        )
    refusal = refuse_if_host_not_allowed(
        canonical,
        action="process_video_url",
        result_model=ProcessVideoResult,
    )
    if refusal is not None:
        return refusal
    config = load_config()
    if not model_available():
        return ProcessVideoResult(
            outcome="error",
            reason="error",
            retryable=True,
            error="No model configured (set a cloud key or DISTILL_PROVIDER).",
        )

    info = get_video_info(canonical)
    if not info:
        return ProcessVideoResult(
            outcome="error",
            reason="error",
            retryable=True,
            error=video_info_failure_message(),
        )

    channel_name = resolve_video_channel_name(url, info, resolve_channel_name)
    tracker = capped_tracker()
    summary = RunSummary(command="video")
    lib = library(config)
    lib.add_channel(topic, info.channel_url or url, channel_name)

    ensure_channel_context(topic, channel_name, [info], config, tracker)
    success = process_video(topic, channel_name, info, config, tracker, summary)

    insights_path: str | None = None
    if success:
        insights_file = find_artifact(
            config.video_dir_slug(topic, channel_name, info.title, info.video_id),
            "insights",
        )
        if insights_file.exists():
            insights_path = agent_visible_path(config.library_dir, insights_file)

    return ProcessVideoResult(
        outcome="ok" if success else "error",
        reason="ok" if success else "failed",
        error=None if success else "Video processing failed.",
        data=ProcessVideoData(
            title=info.title,
            channel=channel_name,
            success=success,
            insights_path=insights_path,
            cost=cost_summary(tracker),
        ),
    )
