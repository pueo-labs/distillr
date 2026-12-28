# pyright: strict
"""MCP tool -- ask: corpus-grounded question answering.

The one deliberate tool addition since the 0.9.30 consolidation. Returns the
answer text plus the artifact path (paths-not-payloads for the sources --
drill into them with ``read_insight``). Promotion (``--save``) is CLI-only
until MCP write-gating ships: re-ingesting generated content is a corpus
mutation, and connected agents do not get it silently.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from distill.llm.availability import model_available
from distill.mcp.results import AskData, AskResult
from distill.mcp.server import (
    agent_visible_path,
    capped_tracker,
    cost_summary,
    load_config,
    mcp,
    write_tool,
    write_tool_annotations,
)
from distill.pipeline.ask import (
    MAX_ASK_ANSWER_CHARS,
    MAX_ASK_EXTRA_QUERIES,
    MAX_ASK_QUESTION_CHARS,
)
from distill.pipeline.search import MAX_SEARCH_QUERY_CHARS

__all__: list[str] = []


@mcp.tool(
    title="Ask the corpus",
    annotations=write_tool_annotations(destructive=False, idempotent=False, open_world=False),
)
@write_tool("ask", result_model=AskResult)
def ask(
    topic: Annotated[str, Field(min_length=1, max_length=128)],
    question: Annotated[str, Field(min_length=1, max_length=MAX_ASK_QUESTION_CHARS)],
    queries: Annotated[
        list[str] | None,
        Field(default=None, max_length=MAX_ASK_EXTRA_QUERIES),
    ] = None,
) -> AskResult:
    """Answer a question from a topic's corpus, grounded-only with citations.

    Args:
        topic: Topic whose corpus grounds the answer.
        question: The question to answer.
        queries: Optional extra lexical query variants (up to 5) fused via RRF.
    """
    from distill.pipeline.ask import ask_corpus

    if not topic.strip() or len(topic) > 128:
        return AskResult(outcome="error", reason="error", error="Topic is empty or too long.")
    if not question.strip() or len(question) > MAX_ASK_QUESTION_CHARS:
        return AskResult(
            outcome="error",
            reason="error",
            error=f"Question must contain 1 to {MAX_ASK_QUESTION_CHARS} characters.",
        )
    if queries is not None and any(len(q) > MAX_SEARCH_QUERY_CHARS for q in queries):
        return AskResult(
            outcome="error",
            reason="error",
            error=f"Each query variant must be at most {MAX_SEARCH_QUERY_CHARS} characters.",
        )
    config = load_config()
    if not model_available("qa"):
        return AskResult(
            outcome="error",
            reason="error",
            retryable=True,
            error="No model configured (set a cloud key or DISTILL_PROVIDER).",
        )
    if topic != "all" and not config.topic_dir(topic).exists():
        return AskResult(outcome="error", reason="error", error=f"Topic '{topic}' not found.")

    tracker = capped_tracker()
    if queries:
        result = ask_corpus(
            question, topic=topic, config=config, save=False, tracker=tracker, queries=queries
        )
    else:
        result = ask_corpus(question, topic=topic, config=config, save=False, tracker=tracker)
    if len(result.answer_text) > MAX_ASK_ANSWER_CHARS:
        return AskResult(
            outcome="error",
            reason="error",
            error="Answer exceeded the MCP response limit.",
        )
    if result.no_coverage:
        return AskResult(
            outcome="empty",
            reason="no_coverage",
            message=f"Topic '{topic}' has no matching artifacts for this question.",
        )
    if result.answer_refused_reason:
        return AskResult(
            outcome="refused",
            reason="refused",
            error=result.answer_refused_reason,
            data=AskData(
                answer=result.answer_text,
                sources=list(result.sources),
                answer_path="",
                queries_used=list(result.queries_used),
                citation_sections=dict(result.citation_sections),
                cost=cost_summary(tracker),
            ),
        )
    return AskResult(
        outcome="ok",
        reason="ok",
        data=AskData(
            answer=result.answer_text,
            sources=list(result.sources),
            answer_path=(
                agent_visible_path(config.library_dir, result.answer_path)
                if result.answer_path
                else ""
            ),
            queries_used=list(result.queries_used),
            citation_sections=dict(result.citation_sections),
            cost=cost_summary(tracker),
        ),
    )
