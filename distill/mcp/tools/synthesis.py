# pyright: strict
"""MCP tools -- synthesis: run or regenerate synthesis for a topic."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context
from pydantic import StrictBool

from distill.llm.availability import model_available
from distill.llm.cost_policy import CostPolicyError
from distill.mcp._tool_schemas import SynthesisScopeItem, SynthesizeData, SynthesizeResult
from distill.mcp.server import (
    agent_safe_error,
    capped_tracker,
    cost_summary,
    library,
    load_config,
    mcp,
    write_tool,
    write_tool_annotations,
)
from distill.pipeline.costs import BudgetExceededError

__all__: list[str] = []


@mcp.tool(
    title="Synthesize",
    annotations=write_tool_annotations(destructive=True, idempotent=False, open_world=False),
)
@write_tool("synthesize", result_model=SynthesizeResult)
async def synthesize(  # noqa: C901 - preserves ordered progress and scope rows.
    topic: str,
    force: StrictBool = False,
    style: str = "",
    two_pass: bool = False,
    ctx: Context[Any, Any] | None = None,
) -> SynthesizeResult:
    """Run or regenerate synthesis for a topic across all sources.

    Args:
        topic: Topic to synthesize
        force: Force regeneration even if fresh
        style: Optional register for the topic/corpus synthesis, one of
            exec, pop, landscape, disagreements-only (empty = standard).
        two_pass: When true, the corpus synthesis extracts atomic claims into a
            per-topic claims.jsonl and synthesizes over the claim set (clusters,
            contradictions, per-claim citations). Opt-in; default single-pass.
    """
    if force is not True:
        return SynthesizeResult(
            outcome="refused",
            reason="authorization_required",
            requires_approval=True,
            error=(
                "Synthesis regeneration requires explicit authorization. Retry with force=true."
            ),
            message=(
                "Synthesis regeneration requires explicit authorization. Retry with force=true."
            ),
            data=SynthesizeData(action="regenerate_synthesis", required={"force": True}),
        )

    config = load_config()
    if not model_available():
        return SynthesizeResult(
            outcome="error",
            reason="error",
            retryable=True,
            error="No model configured (set a cloud key or DISTILL_PROVIDER).",
        )

    from distill.pipeline.synthesis.corpus import synthesize_corpus
    from distill.pipeline.synthesis.topic import synthesize_channel, synthesize_topic
    from distill.prompts.synthesis import STYLE_NAMES

    if style and style not in STYLE_NAMES:
        return SynthesizeResult(
            outcome="error",
            reason="error",
            error=f"Unknown style '{style}'. Use one of: {list(STYLE_NAMES)}.",
        )

    lib = library(config)
    tracker = capped_tracker()
    channels = lib.get_channels(topic)
    results: list[SynthesisScopeItem] = []
    total_steps = len(channels) + 2  # channels + topic + corpus

    for i, ch in enumerate(channels):
        if ctx:
            await ctx.report_progress(progress=i, total=total_steps)
        try:
            synthesize_channel(topic, ch.name, config, tracker=tracker)
            results.append(SynthesisScopeItem(channel=ch.name, status="ok"))
        except (BudgetExceededError, CostPolicyError):
            raise  # the per-call spend cap is a hard stop; write_tool answers
        except Exception as e:
            results.append(
                SynthesisScopeItem(channel=ch.name, status="error", error=agent_safe_error(e))
            )

    # Topic synthesis
    if ctx:
        await ctx.report_progress(progress=len(channels), total=total_steps)
    try:
        synthesize_topic(topic, config, tracker=tracker, style=style)
        results.append(SynthesisScopeItem(scope="topic", status="ok"))
    except (BudgetExceededError, CostPolicyError):
        raise
    except Exception as e:
        results.append(SynthesisScopeItem(scope="topic", status="error", error=agent_safe_error(e)))

    # Corpus synthesis
    if ctx:
        await ctx.report_progress(progress=len(channels) + 1, total=total_steps)
    try:
        corpus = synthesize_corpus(topic, config, tracker=tracker, style=style, two_pass=two_pass)
        if corpus:
            results.append(SynthesisScopeItem(scope="corpus", status="ok", two_pass=two_pass))
        else:
            results.append(
                SynthesisScopeItem(scope="corpus", status="skipped", reason="no mixed sources")
            )
    except (BudgetExceededError, CostPolicyError):
        raise
    except Exception as e:
        results.append(
            SynthesisScopeItem(scope="corpus", status="error", error=agent_safe_error(e))
        )

    if ctx:
        await ctx.report_progress(progress=total_steps, total=total_steps)

    return SynthesizeResult(
        outcome="ok",
        reason="complete",
        data=SynthesizeData(results=results, cost=cost_summary(tracker)),
    )
