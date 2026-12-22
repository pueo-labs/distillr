# pyright: strict
"""MCP tools -- JIT retrieval: find_insights, read_insight."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from distill.library.confined import read_confined_text
from distill.library.insights import insight_content_sha256
from distill.library.paths import strip_frontmatter
from distill.mcp.results import (
    DeliveredRange,
    FindInsightsData,
    FindInsightsResult,
    InsightSearchHit,
    ReadInsightData,
    ReadInsightResult,
)
from distill.mcp.server import (
    READ_TOOL_ANNOTATIONS,
    agent_safe_error,
    load_config,
    mcp,
    resolve_within_library,
)
from distill.mcp.tools.evidence import (
    LOGICAL_DIGEST_MEANING,
    evidence_for_snapshot,
    expected_digest_is_valid,
)
from distill.pipeline.search import (
    MAX_SEARCH_QUERY_CHARS,
    MAX_SEARCH_RESULTS,
    extract_section_with_xrefs,
    is_corpus_artifact_path,
    search_all_topics,
    search_corpus,
)

__all__: list[str] = []

_MAX_READ_INSIGHT_PATH_CHARS = 4_096
_MAX_READ_INSIGHT_SECTION_CHARS = 256
_MAX_READ_INSIGHT_BYTES = 1 * 1024 * 1024
_MAX_READ_INSIGHT_RESPONSE_CHARS = 200_000


def _bounded_content(content: str) -> tuple[str, bool]:
    if len(content) <= _MAX_READ_INSIGHT_RESPONSE_CHARS:
        return content, False
    return content[:_MAX_READ_INSIGHT_RESPONSE_CHARS], True


@mcp.tool(title="Find insights", annotations=READ_TOOL_ANNOTATIONS)
def find_insights(
    topic: str,
    query: Annotated[str, Field(min_length=1, max_length=MAX_SEARCH_QUERY_CHARS)],
    limit: Annotated[int, Field(ge=1, le=MAX_SEARCH_RESULTS)] = 10,
) -> FindInsightsResult:
    """Search topic corpus; return ranked path/preview/score tuples.

    Args:
        topic: Topic name to search within
        query: Search query terms
        limit: Max results to return
    """
    config = load_config()

    # Check topic exists (unless searching across the whole library with 'all')
    if topic != "all":
        topic_dir = config.topic_dir(topic)
        if not topic_dir.exists():
            available: list[str] = []
            topics_dir = config.topics_dir()
            if topics_dir.exists():
                available = [d.name for d in topics_dir.iterdir() if d.is_dir()]
            return FindInsightsResult(
                outcome="error",
                reason="error",
                error=f"Topic '{topic}' not found. Available: {', '.join(available) or 'none'}",
            )

    try:
        results = (
            search_all_topics(config, query, limit=limit)
            if topic == "all"
            else search_corpus(config, topic, query, limit=limit)
        )
    except ValueError as exc:
        return FindInsightsResult(outcome="error", reason="error", error=agent_safe_error(exc))

    if not results:
        return FindInsightsResult(
            outcome="empty",
            reason="no_matches",
            message=f"No results found for '{query}' in topic '{topic}'.",
            data=FindInsightsData(
                results=[],
                count=0,
                topic=topic,
                content_sha256_meaning=LOGICAL_DIGEST_MEANING,
            ),
        )

    return FindInsightsResult(
        outcome="ok",
        reason="ok",
        data=FindInsightsData(
            results=[
                InsightSearchHit(
                    path=r.path,
                    preview=r.preview,
                    score=round(r.score, 3),
                    artifact_type=r.artifact_type,
                    origin=r.origin,
                    content_sha256=r.content_sha256,
                )
                for r in results
            ],
            count=len(results),
            topic=topic,
            content_sha256_meaning=LOGICAL_DIGEST_MEANING,
        ),
    )


@mcp.tool(title="Read insight", annotations=READ_TOOL_ANNOTATIONS)
def read_insight(
    path: Annotated[str, Field(min_length=1, max_length=_MAX_READ_INSIGHT_PATH_CHARS)],
    section: Annotated[
        str | None,
        Field(min_length=1, max_length=_MAX_READ_INSIGHT_SECTION_CHARS),
    ] = None,
    expected_content_sha256: Annotated[
        str | None,
        Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64),
    ] = None,
) -> ReadInsightResult:
    """Read artifact content by path, optionally filtered to a section.

    Args:
        path: Relative path from library root
        section: Optional section heading to extract
        expected_content_sha256: Optional logical Markdown digest from find_insights
    """
    config = load_config()
    if not path or len(path) > _MAX_READ_INSIGHT_PATH_CHARS:
        return ReadInsightResult(
            outcome="error", reason="error", error="Artifact path is empty or too long."
        )
    if section is not None and (
        not section.strip() or len(section) > _MAX_READ_INSIGHT_SECTION_CHARS
    ):
        return ReadInsightResult(
            outcome="error", reason="error", error="Section name is empty or too long."
        )
    if expected_content_sha256 is not None and not expected_digest_is_valid(
        expected_content_sha256
    ):
        return ReadInsightResult(
            outcome="error",
            reason="error",
            error="Expected digest must be 64 lowercase hexadecimal characters.",
        )
    full_path = resolve_within_library(config.library_dir, path)

    if full_path is None or not is_corpus_artifact_path(config, full_path):
        return ReadInsightResult(
            outcome="error",
            reason="error",
            error="Path must identify a Markdown artifact inside library/topics.",
        )

    raw = read_confined_text(
        full_path,
        config.library_dir,
        max_bytes=_MAX_READ_INSIGHT_BYTES,
    )
    if raw is None:
        return ReadInsightResult(
            outcome="error",
            reason="error",
            error="Artifact is missing, unsafe, unreadable, or exceeds the read limit.",
        )

    evidence = evidence_for_snapshot(config, path, full_path, raw)
    digest = insight_content_sha256(raw)
    if expected_content_sha256 is not None and expected_content_sha256 != digest:
        return ReadInsightResult(
            outcome="refused",
            reason="conflict",
            retryable=True,
            error=(
                "The artifact no longer matches the expected logical digest. "
                "The earlier snapshot was not delivered."
            ),
            data=ReadInsightData(
                path=path,
                expected_content_sha256=expected_content_sha256,
                content_sha256=digest,
                evidence=evidence,
            ),
        )

    body = strip_frontmatter(raw)

    if section:
        content, found, appended_xrefs = extract_section_with_xrefs(body, section)
        if not found:
            return ReadInsightResult(
                outcome="error",
                reason="error",
                error=f"Section '{section}' was not found.",
                data=ReadInsightData(
                    path=path,
                    section=section,
                    section_found=False,
                    evidence=evidence,
                ),
            )
        content, truncated = _bounded_content(content)
        return ReadInsightResult(
            outcome="ok",
            reason="ok",
            data=ReadInsightData(
                path=path,
                content=content,
                section=section,
                section_found=True,
                truncated=truncated,
                evidence=evidence,
                delivered=_delivered("section", section, truncated, digest),
                appended_xref_sections=list(appended_xrefs),
            ),
        )

    content, truncated = _bounded_content(body)
    return ReadInsightResult(
        outcome="ok",
        reason="ok",
        data=ReadInsightData(
            path=path,
            content=content,
            truncated=truncated,
            evidence=evidence,
            delivered=_delivered("body", None, truncated, digest),
        ),
    )


def _delivered(
    delivered_range: str,
    section: str | None,
    truncated: bool,
    digest: str,
) -> DeliveredRange:
    return DeliveredRange(
        range=delivered_range,
        section=section,
        truncated=truncated,
        whole_artifact_sha256=digest,
        meaning=(
            "Evidence describes the whole artifact snapshot. "
            "This object describes only the returned range."
        ),
    )
