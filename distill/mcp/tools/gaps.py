# pyright: strict
"""MCP tools — gaps: research_gaps."""

from __future__ import annotations

from distill.mcp.results import ResearchGapsData, ResearchGapsResult
from distill.mcp.server import READ_TOOL_ANNOTATIONS, load_config, mcp
from distill.pipeline.gaps import topic_gap_summary

__all__: list[str] = []


@mcp.tool(title="Research gaps", annotations=READ_TOOL_ANNOTATIONS)
def research_gaps(topic: str) -> ResearchGapsResult:
    """Assess corpus gaps and suggest next research actions for a topic.

    Args:
        topic: Topic name to inspect
    """
    config = load_config()
    summary = topic_gap_summary(config, topic)
    error = summary.get("_error")
    if error:
        return ResearchGapsResult(outcome="error", reason="error", error=error)
    return ResearchGapsResult(
        outcome="ok",
        reason="ok",
        data=ResearchGapsData(
            topic=summary["topic"],
            channels=summary["channels"],
            videos=summary["videos"],
            sites=summary["sites"],
            pages=summary["pages"],
            papers=summary["papers"],
            x_posts=summary["x_posts"],
            active_source_types=list(summary["active_source_types"]),
            latest_video_date=summary["latest_video_date"],
            recency_status=summary["recency_status"],
            missing_artifacts=list(summary["missing_artifacts"]),
            missing_insights=list(summary["missing_insights"]),
            missing_transcripts=list(summary["missing_transcripts"]),
            thin_insights=list(summary["thin_insights"]),
            gaps=list(summary["gaps"]),
            recommended_actions=list(summary["recommended_actions"]),
            next_actions=list(summary["next_actions"]),
        ),
    )
