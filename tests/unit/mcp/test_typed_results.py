"""Schema and wire-contract validation across all 27 typed MCP tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import jsonschema
import pytest
from mcp import Client

from distill.config import DistillConfig
from distill.mcp.results import ERROR_OUTCOMES
from distill.mcp.server import LEAN_MCP_TOOLS, mcp
from distill.pipeline.ask import AskResult
from distill.pipeline.summary_query import QuerySummary

_EXPECTED_OUTCOMES = ["ok", "empty", "refused", "degraded", "error"]
_LEGACY_STRING_SCHEMA = {
    "properties": {"result": {"type": "string"}},
    "required": ["result"],
    "type": "object",
}


def _populate_fixture_corpus(tmp_path: Path) -> DistillConfig:
    config = DistillConfig(
        xai_api_key="test-key",
        gemini_api_key="test-key",
        distill_output_dir=tmp_path / "library",
    )
    topic_dir = config.topic_dir("ai")
    vid_dir = topic_dir / "channels" / "ch1" / "videos" / "v1"
    vid_dir.mkdir(parents=True, exist_ok=True)
    (vid_dir / "insights.md").write_text(
        "---\ntitle: Video\n---\n\n## Findings\n\nAgent memory improves recall.\n",
        encoding="utf-8",
    )
    (topic_dir / "ai_Topic_Synthesis.md").write_text(
        "---\ntitle: AI Synthesis\n---\n\n## Overview\n\nAgent memory summary paragraph.\n",
        encoding="utf-8",
    )
    concepts_dir = topic_dir / "concepts"
    concepts_dir.mkdir(parents=True, exist_ok=True)
    (concepts_dir / "agent_memory.md").write_text(
        "---\nslug: agent_memory\nname: Agent Memory\nkind: technique\n---\n\nBody text.\n",
        encoding="utf-8",
    )
    (concepts_dir / "concepts.jsonl").write_text(
        json.dumps(
            {
                "slug": "agent_memory",
                "name": "Agent Memory",
                "kind": "technique",
                "source_count": 2,
                "helpful_count": 1,
                "harmful_count": 0,
                "contested": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    history_dir = concepts_dir / ".history" / "agent_memory"
    history_dir.mkdir(parents=True, exist_ok=True)
    (history_dir / "2026-01-01T00-00-00Z.md").write_text(
        "---\nslug: agent_memory\nname: Agent Memory\nkind: technique\n---\n\nOlder text.\n",
        encoding="utf-8",
    )
    return config


async def _validate_call(
    client: Client,
    schemas: dict[str, dict[str, Any]],
    tool_name: str,
    arguments: dict[str, Any],
    *,
    expect_error: bool | None = None,
) -> dict[str, Any]:
    result = await client.call_tool(tool_name, arguments)
    assert result.content, f"{tool_name} returned empty content"
    text_block = result.content[0]
    text_payload = json.loads(text_block.text)  # type: ignore[union-attr]
    structured = result.structured_content
    assert isinstance(structured, dict), f"{tool_name} missing structured_content"

    validator = jsonschema.Draft202012Validator(schemas[tool_name])
    validator.validate(structured)
    validator.validate(text_payload)

    outcome = structured["outcome"]
    assert outcome in _EXPECTED_OUTCOMES, f"{tool_name} bad outcome: {outcome}"
    expected_is_error = outcome in ERROR_OUTCOMES
    assert result.is_error is expected_is_error, (
        f"{tool_name} is_error={result.is_error} for outcome={outcome}"
    )
    if expect_error is not None:
        assert result.is_error is expect_error, f"{tool_name} expected is_error={expect_error}"
    return structured


def test_all_27_tools_publish_typed_output_schemas() -> None:
    tools = asyncio.run(mcp.list_tools())
    assert len(tools) == 27
    for tool in tools:
        schema = tool.output_schema
        assert isinstance(schema, dict), f"{tool.name} missing outputSchema"
        assert schema != _LEGACY_STRING_SCHEMA, f"{tool.name} still uses legacy result string"
        props = schema["properties"]
        assert props["outcome"]["enum"] == _EXPECTED_OUTCOMES, tool.name
        assert "reason" in schema["required"], tool.name
        assert "outcome" in schema["required"], tool.name
        jsonschema.Draft202012Validator.check_schema(schema)


def test_lean_profile_exposes_exact_8_typed_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISTILL_MCP_PROFILE", "lean")
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == LEAN_MCP_TOOLS
    assert len(tools) == 8
    for tool in tools:
        assert tool.output_schema != _LEGACY_STRING_SCHEMA


def test_all_27_tools_validate_success_and_error_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _populate_fixture_corpus(tmp_path)
    monkeypatch.delenv("DISTILL_MCP_READ_ONLY", raising=False)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    monkeypatch.setattr("distill.mcp.tools.ask.model_available", lambda workload: True)
    monkeypatch.setattr("distill.mcp.tools.summaries.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.discover.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.papers.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.sites.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.synthesis.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.topics.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.watch.model_available", lambda: True)
    monkeypatch.setattr("distill.mcp.tools.reports.model_available", lambda: True)

    schemas = {t.name: t.output_schema for t in asyncio.run(mcp.list_tools()) if t.output_schema}
    assert len(schemas) == 27

    fake_video = SimpleNamespace(
        video_id="v1",
        title="Video 1",
        channel_name="ch1",
        channel_url="https://youtube.com/@ch1",
        upload_date="20260101",
        url="https://youtube.com/watch?v=v1",
        duration=120,
        view_count=5,
    )
    fake_ranked = SimpleNamespace(
        video=fake_video,
        final_score=0.9,
        rationale="relevant",
        selected_by="llm",
        rerank_failure_reason="",
    )

    async def _exercise() -> None:
        async with Client(mcp) as client:
            with (
                patch(
                    "distill.pipeline.ask.ask_corpus",
                    return_value=AskResult(
                        question="q",
                        answer_path=None,
                        answer_text="Answer [v1].",
                        sources=["v1"],
                    ),
                ),
                patch(
                    "distill.pipeline.summary_query.summarize_query",
                    return_value=QuerySummary(
                        summary="Brief [v1].",
                        sources=["v1"],
                        cached=False,
                        model="mock",
                    ),
                ),
                patch("distill.mcp.tools.discover._search_candidates", return_value=[]),
                patch("distill.mcp.tools.discover._rank_candidates", return_value=[fake_ranked]),
                patch("distill.ingestors.papers.arxiv.search_arxiv", return_value=[]),
                patch("distill.pipeline.analysis.paper.synthesize_papers", return_value=""),
                patch("distill.pipeline.synthesis.corpus.synthesize_corpus", return_value=""),
                patch("distill.pipeline.synthesis.topic.synthesize_channel", return_value=""),
                patch("distill.pipeline.synthesis.topic.synthesize_topic", return_value=""),
                patch("distill.mcp.tools.reports.run_report", return_value="Report text body"),
                patch("distill.ingestors.youtube.discovery.get_video_info", return_value=None),
                patch(
                    "distill.ingestors.youtube.discovery.resolve_channel_name",
                    return_value="Chan",
                ),
                patch("distill.ingestors.youtube.discovery.discover_videos", return_value=[]),
                patch(
                    "distill.mcp.tools.watch._suggest_watch_instructions",
                    return_value=("", ""),
                ),
            ):
                # 1. ask
                await _validate_call(
                    client, schemas, "ask", {"topic": "ai", "question": "q"}, expect_error=False
                )
                await _validate_call(
                    client,
                    schemas,
                    "ask",
                    {"topic": "missing", "question": "q"},
                    expect_error=True,
                )

                # 2. doctor
                await _validate_call(client, schemas, "doctor", {}, expect_error=False)

                # 3. find_insights
                await _validate_call(
                    client,
                    schemas,
                    "find_insights",
                    {"topic": "ai", "query": "memory"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "find_insights",
                    {"topic": "missing", "query": "memory"},
                    expect_error=True,
                )

                # 4. read_insight
                await _validate_call(
                    client,
                    schemas,
                    "read_insight",
                    {"path": "topics/ai/channels/ch1/videos/v1/insights.md"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "read_insight",
                    {"path": "topics/ai/missing.md"},
                    expect_error=True,
                )

                # 5. find_insights_summary
                await _validate_call(
                    client,
                    schemas,
                    "find_insights_summary",
                    {"topic": "ai", "query": "q"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "find_insights_summary",
                    {"topic": "missing", "query": "q"},
                    expect_error=True,
                )

                # 6. list_topics
                await _validate_call(client, schemas, "list_topics", {}, expect_error=False)

                # 7. list_topic_summary
                await _validate_call(
                    client, schemas, "list_topic_summary", {"topic": "ai"}, expect_error=False
                )
                await _validate_call(
                    client,
                    schemas,
                    "list_topic_summary",
                    {"topic": "missing"},
                    expect_error=True,
                )

                # 8. research_gaps
                await _validate_call(
                    client, schemas, "research_gaps", {"topic": "ai"}, expect_error=False
                )

                # 9-12. concepts
                await _validate_call(
                    client, schemas, "find_concepts", {"topic": "ai"}, expect_error=False
                )
                await _validate_call(
                    client, schemas, "find_concepts", {"topic": "missing"}, expect_error=True
                )
                await _validate_call(
                    client,
                    schemas,
                    "read_concept",
                    {"path": "topics/ai/concepts/agent_memory.md"},
                    expect_error=False,
                )
                await _validate_call(
                    client, schemas, "read_concept", {"path": "../bad.md"}, expect_error=True
                )
                await _validate_call(
                    client,
                    schemas,
                    "concept_history",
                    {"topic": "ai", "slug": "agent_memory"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "concept_history",
                    {"topic": "missing", "slug": "x"},
                    expect_error=True,
                )
                await _validate_call(
                    client,
                    schemas,
                    "concept_diff",
                    {"topic": "ai", "slug": "agent_memory"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "concept_diff",
                    {"topic": "missing", "slug": "x"},
                    expect_error=True,
                )

                # 13. costs
                await _validate_call(client, schemas, "costs", {}, expect_error=False)
                await _validate_call(client, schemas, "costs", {"days": 0}, expect_error=True)

                # 14-16. discovery
                await _validate_call(
                    client, schemas, "discover", {"goal": "agent memory"}, expect_error=False
                )
                await _validate_call(
                    client, schemas, "learn_topic", {"query": "agent memory"}, expect_error=False
                )
                await _validate_call(
                    client, schemas, "search_videos", {"query": "agent memory"}, expect_error=False
                )

                # 17-18. okf
                exported = await _validate_call(
                    client, schemas, "okf_export", {"topic": "ai"}, expect_error=False
                )
                await _validate_call(
                    client, schemas, "okf_export", {"topic": "missing"}, expect_error=True
                )
                await _validate_call(
                    client,
                    schemas,
                    "okf_validate",
                    {"path": exported["data"]["output_dir"]},
                    expect_error=False,
                )
                await _validate_call(
                    client, schemas, "okf_validate", {"path": "../../etc"}, expect_error=True
                )

                # 19. papers
                await _validate_call(
                    client,
                    schemas,
                    "papers",
                    {"topic": "ai", "query": "transformers"},
                    expect_error=False,
                )

                # 20. site_batch
                await _validate_call(
                    client,
                    schemas,
                    "site_batch",
                    {"topic": "ai", "urls": ["https://example.com"], "preview": True},
                    expect_error=False,
                )
                await _validate_call(
                    client, schemas, "site_batch", {"topic": "ai"}, expect_error=True
                )

                # 21. synthesize
                await _validate_call(
                    client,
                    schemas,
                    "synthesize",
                    {"topic": "ai", "force": False},
                    expect_error=True,
                )
                await _validate_call(
                    client,
                    schemas,
                    "synthesize",
                    {"topic": "ai", "force": True},
                    expect_error=False,
                )

                # 22-23. reports
                await _validate_call(
                    client,
                    schemas,
                    "generate_report",
                    {"topic": "ai", "profile": "corpus-report"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "generate_report",
                    {"topic": "ai", "profile": "invalid-profile"},
                    expect_error=True,
                )
                await _validate_call(
                    client, schemas, "resynthesize_topic", {"topic": "ai"}, expect_error=False
                )

                # 24. process_video_url
                await _validate_call(
                    client,
                    schemas,
                    "process_video_url",
                    {"url": "https://example.com/nope"},
                    expect_error=True,
                )

                # 25-27. watch
                await _validate_call(client, schemas, "catch_up", {}, expect_error=False)
                await _validate_call(
                    client,
                    schemas,
                    "watch_add",
                    {"url": "https://www.youtube.com/@ExampleChannel"},
                    expect_error=False,
                )
                await _validate_call(
                    client,
                    schemas,
                    "watch_add",
                    {"url": "https://example.com/not-youtube"},
                    expect_error=True,
                )
                await _validate_call(
                    client, schemas, "watch_remove", {"name": "Chan"}, expect_error=False
                )
                await _validate_call(
                    client, schemas, "watch_remove", {"name": "missing"}, expect_error=True
                )

            # Read-only refusal path validates against write tool schema and sets is_error=True.
            ro_config = config.model_copy(update={"distill_mcp_read_only": True})
            monkeypatch.setattr("distill.mcp.server._config", lambda: ro_config)
            for write_name, args in (
                ("ask", {"topic": "ai", "question": "q"}),
                ("discover", {"goal": "g"}),
                ("learn_topic", {"query": "q"}),
                ("papers", {"topic": "ai", "query": "q"}),
                ("process_video_url", {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}),
                ("generate_report", {"topic": "ai"}),
                ("resynthesize_topic", {"topic": "ai"}),
                ("catch_up", {}),
            ):
                refused = await _validate_call(client, schemas, write_name, args, expect_error=True)
                assert refused["outcome"] == "refused"
                assert refused["reason"] == "read_only"
                assert refused["requires_approval"] is True

    asyncio.run(_exercise())


def test_mcp_ask_accepts_and_echoes_optional_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _populate_fixture_corpus(tmp_path)
    monkeypatch.delenv("DISTILL_MCP_READ_ONLY", raising=False)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    monkeypatch.setattr("distill.mcp.tools.ask.model_available", lambda workload: True)
    schemas = {t.name: t.output_schema for t in asyncio.run(mcp.list_tools()) if t.output_schema}

    async def _exercise() -> None:
        async with Client(mcp) as client:
            with patch(
                "distill.pipeline.ask.ask_corpus",
                return_value=AskResult(
                    question="q",
                    answer_path=None,
                    answer_text="Answer [v1].",
                    sources=["v1"],
                    queries_used=["q", "alt one"],
                ),
            ) as mock_ask:
                ok = await _validate_call(
                    client,
                    schemas,
                    "ask",
                    {"topic": "ai", "question": "q", "queries": ["alt one"]},
                    expect_error=False,
                )
                assert ok["data"]["queries_used"] == ["q", "alt one"]
                assert mock_ask.call_args.kwargs["queries"] == ["alt one"]

            bad = await _validate_call(
                client,
                schemas,
                "ask",
                {"topic": "ai", "question": "q", "queries": ["x" * 4097]},
                expect_error=True,
            )
            assert bad["outcome"] == "error"

    asyncio.run(_exercise())


@pytest.mark.parametrize("profile", ["lean", "full"])
def test_mcp_ask_preserves_retrieval_section_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    from distill.mcp.results import AskData
    from distill.pipeline.citation_refs import artifact_citation_handles

    config = _populate_fixture_corpus(tmp_path)
    monkeypatch.setenv("DISTILL_MCP_PROFILE", profile)
    monkeypatch.delenv("DISTILL_MCP_READ_ONLY", raising=False)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    monkeypatch.setattr("distill.mcp.tools.ask.model_available", lambda workload: True)
    tools = asyncio.run(mcp.list_tools())
    schemas = {tool.name: tool.output_schema for tool in tools if tool.output_schema}
    schema = schemas["ask"]
    data_schema = AskData.model_json_schema()
    assert data_schema["properties"]["citation_sections"]["additionalProperties"] == {
        "type": "string"
    }
    assert "citation_sections" not in data_schema.get("required", [])
    legacy = AskData.model_validate({"answer": "legacy", "sources": ["s"]})
    assert legacy.citation_sections == {}
    assert legacy.citation_sections_withheld_count == 0
    assert "citation_sections_withheld_count" not in data_schema.get("required", [])

    handles = artifact_citation_handles(
        ["topics/ai/papers/a/study.md", "topics/ai/papers/b/study.md"]
    )
    a, b = handles.values()
    assert a != b
    mapping = {a: "METHODS: Δ-rate", b: "Results / Appendix A", "short": "full artifact"}
    cases = [
        (
            AskResult(
                question="q",
                answer_path=None,
                answer_text=f"Answer [{a}, {b}, short, missing].",
                sources=[a, b, "short", "missing"],
                citation_sections=mapping,
                citation_sections_delivered=[a, b, "short"],
            ),
            "ok",
            mapping,
            0,
        ),
        (
            AskResult(
                question="q",
                answer_path=None,
                answer_text=f"Answer [{a}, unknown].",
                sources=[a],
                citation_sections={a: mapping[a], "unknown": "OUT_OF_SCOPE_LABEL"},
                citation_sections_delivered=[a, "unknown"],
                answer_refused_reason="answer cites unknown source(s): unknown",
            ),
            "refused",
            {a: mapping[a]},
            1,
        ),
        (
            AskResult(
                question="q",
                answer_path=None,
                answer_text="Answer [unknown].",
                answer_refused_reason="answer cites unknown source(s): unknown",
            ),
            "refused",
            {},
            0,
        ),
        (
            AskResult(question="q", answer_path=None, answer_text="Legacy [s].", sources=["s"]),
            "ok",
            {},
            0,
        ),
        (
            AskResult(
                question="q",
                answer_path=None,
                answer_text="Grounded [s, wide].",
                sources=["s", "wide"],
                citation_sections={"s": "UNPROVEN_LABEL", "wide": "🧪" * 35_000},
                citation_sections_delivered=["wide"],
            ),
            "ok",
            {},
            2,
        ),
        (
            AskResult(question="q", answer_path=None, answer_text="", no_coverage=True),
            "empty",
            None,
            0,
        ),
    ]

    async def _exercise() -> None:
        async with Client(mcp) as client:
            for pipeline_result, outcome, expected, withheld in cases:
                with patch("distill.pipeline.ask.ask_corpus", return_value=pipeline_result):
                    result = await client.call_tool("ask", {"topic": "ai", "question": "q"})
                assert result.content
                structured = result.structured_content
                assert isinstance(structured, dict)
                serialized = json.loads(result.content[0].text)  # type: ignore[union-attr]
                validator = jsonschema.Draft202012Validator(schema)
                validator.validate(structured)
                validator.validate(serialized)
                assert structured["outcome"] == outcome
                assert result.is_error is (outcome in ERROR_OUTCOMES)
                if expected is None:
                    assert structured.get("data") is None
                    assert serialized.get("data") is None
                else:
                    assert structured["data"]["citation_sections"] == expected
                    assert serialized["data"]["citation_sections"] == expected
                    assert structured["data"]["citation_sections_withheld_count"] == withheld
                    assert serialized["data"]["citation_sections_withheld_count"] == withheld
                    assert structured["data"]["sources"] == pipeline_result.sources
                    assert structured["data"]["answer"] == pipeline_result.answer_text
                    assert "unknown" not in structured["data"]["citation_sections"]
                    assert "missing" not in structured["data"]["citation_sections"]
                    assert "OUT_OF_SCOPE_LABEL" not in json.dumps(structured)
                    assert "UNPROVEN_LABEL" not in json.dumps(structured)
            # SDK schema validation precedes the typed application envelope.
            # Exercise both boundaries without interpreting a tool error as JSON.
            with patch("distill.pipeline.ask.ask_corpus") as guarded:
                bad = await _validate_call(
                    client,
                    schemas,
                    "ask",
                    {"topic": "ai", "question": "   "},
                    expect_error=True,
                )
                assert bad["outcome"] == "error"
                assert bad.get("data") is None
                assert bad["error"] == "Question must contain 1 to 4096 characters."
                too_long = await client.call_tool("ask", {"topic": "ai", "question": "x" * 4097})
                assert too_long.is_error
                guarded.assert_not_called()
            ro_config = config.model_copy(update={"distill_mcp_read_only": True})
            monkeypatch.setattr("distill.mcp.server._config", lambda: ro_config)
            with patch("distill.pipeline.ask.ask_corpus") as guarded:
                refusal = await _validate_call(
                    client, schemas, "ask", {"topic": "ai", "question": "q"}, expect_error=True
                )
                guarded.assert_not_called()
            assert refusal["reason"] == "read_only"
            assert refusal["requires_approval"] is True
            assert refusal.get("data") is None

    asyncio.run(_exercise())


@pytest.mark.parametrize("profile", ["lean", "full"])
def test_mcp_and_cli_ask_real_corpus_citation_section_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    """Exercise the real ask pipeline end-to-end across CLI and lean/full MCP (#181)."""
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from distill.cli import app as cli_app
    from distill.library.paths import extract_frontmatter
    from distill.pipeline import ask as ask_mod
    from distill.pipeline.citation_refs import artifact_citation_handles

    config = DistillConfig(distill_output_dir=tmp_path / "library")
    topic_dir = config.topic_dir("parity")
    filler = "General archival context line for spacing. " * 320

    cedar_path = topic_dir / "papers" / "cedar" / "Shared_Insights.md"
    alder_path = topic_dir / "papers" / "alder" / "Shared_Insights.md"
    note_path = topic_dir / "papers" / "note" / "Note_Insights.md"
    log_path = topic_dir / "papers" / "log" / "Log_Insights.md"
    private_path = topic_dir / "papers" / "private" / "Private_Insights.md"
    for p in (cedar_path, alder_path, note_path, log_path, private_path):
        p.parent.mkdir(parents=True, exist_ok=True)

    cedar_path.write_text(
        "# Cedar Report\n\n## Intro\n\n"
        + filler
        + "\n\n## Zephyr Intake\n\n"
        + "zephyr turbine intake calibration reached 11 units. " * 25,
        encoding="utf-8",
    )
    alder_path.write_text(
        "# Alder Report\n\n## Intro\n\n"
        + filler
        + "\n\n## Zephyr Exit\n\n"
        + "zephyr turbine exit calibration reached 22 units. " * 25,
        encoding="utf-8",
    )
    note_path.write_text(
        "# Short Note\n\nBrief zephyr turbine calibration summary of 33 units.\n",
        encoding="utf-8",
    )
    log_path.write_text(
        "Telemetry log head entry for zephyr turbine calibration reached 44 units.\n\n"
        + filler
        + "\n",
        encoding="utf-8",
    )
    private_path.write_text(
        "# Uncited Record\n\n## Intro\n\n"
        + filler
        + "\n\n## Private Secret\n\n"
        + "zephyr turbine footnote 55 units. " * 10,
        encoding="utf-8",
    )

    rel_paths = [
        "topics/parity/papers/cedar/Shared_Insights.md",
        "topics/parity/papers/alder/Shared_Insights.md",
        "topics/parity/papers/note/Note_Insights.md",
        "topics/parity/papers/log/Log_Insights.md",
        "topics/parity/papers/private/Private_Insights.md",
    ]
    handles = artifact_citation_handles(rel_paths)
    cedar_h = handles[rel_paths[0]]
    alder_h = handles[rel_paths[1]]
    note_h = handles[rel_paths[2]]
    log_h = handles[rel_paths[3]]
    private_h = handles[rel_paths[4]]
    assert cedar_h != alder_h
    assert cedar_h.startswith("Shared_Insights_")
    assert alder_h.startswith("Shared_Insights_")

    expected_ok_sections = {
        cedar_h: "Zephyr Intake",
        alder_h: "Zephyr Exit",
        note_h: "full artifact",
        log_h: "document head",
    }

    monkeypatch.setenv("DISTILL_MCP_PROFILE", profile)
    monkeypatch.delenv("DISTILL_MCP_READ_ONLY", raising=False)
    monkeypatch.setattr("distill.mcp.server._config", lambda: config)
    monkeypatch.setattr("distill.mcp.tools.ask.model_available", lambda workload: True)
    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda workload: None)
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)

    ok_answer = (
        f"Intake is 11 [{cedar_h}], exit is 22 [{alder_h}], "
        f"note is 33 [{note_h}], and head is 44 [{log_h}]."
    )
    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text=ok_answer, model="fake/local", input_tokens=10, output_tokens=10
        ),
    )

    # 1. CLI execution on the real corpus.
    runner = CliRunner()
    cli_res = runner.invoke(
        cli_app,
        ["ask", "zephyr turbine calibration", "--topic", "parity"],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_flat = " ".join(cli_res.output.split())
    assert "Zephyr Intake" in cli_flat
    assert "Zephyr Exit" in cli_flat
    assert "document head" in cli_flat
    assert "full artifact" not in cli_flat
    assert "Private Secret" not in cli_flat

    # 2. Native MCP v2 execution (lean & full) on the same real corpus.
    tools = asyncio.run(mcp.list_tools())
    schemas = {tool.name: tool.output_schema for tool in tools if tool.output_schema}

    async def _exercise_real() -> None:
        async with Client(mcp) as client:
            ok = await _validate_call(
                client,
                schemas,
                "ask",
                {"topic": "parity", "question": "zephyr turbine calibration"},
                expect_error=False,
            )
            assert ok["outcome"] == "ok"
            assert ok["data"]["citation_sections"] == expected_ok_sections
            assert ok["data"]["citation_sections_withheld_count"] == 0
            assert private_h not in ok["data"]["citation_sections"]
            assert "Private Secret" not in json.dumps(ok)

            saved_answer = config.library_dir / ok["data"]["answer_path"]
            fm = extract_frontmatter(saved_answer.read_text(encoding="utf-8"))
            assert json.loads(fm["citation_sections"]) == expected_ok_sections

            # 3. Refused mixed valid + unknown citation: keeps valid cited section, no write.
            before_answers = set((topic_dir / "answers").glob("*.md"))
            monkeypatch.setattr(
                ask_mod,
                "llm_call",
                lambda *_a, **_k: SimpleNamespace(
                    text=f"Claim [{cedar_h}, unknown_handle].",
                    model="fake/local",
                    input_tokens=10,
                    output_tokens=10,
                ),
            )
            refused_mixed = await _validate_call(
                client,
                schemas,
                "ask",
                {"topic": "parity", "question": "zephyr turbine calibration mixed"},
                expect_error=True,
            )
            assert refused_mixed["outcome"] == "refused"
            assert refused_mixed["data"]["sources"] == [cedar_h]
            assert refused_mixed["data"]["citation_sections"] == {cedar_h: "Zephyr Intake"}
            assert refused_mixed["data"]["citation_sections_withheld_count"] == 0
            assert refused_mixed["data"]["answer_path"] == ""
            assert "unknown_handle" not in refused_mixed["data"]["citation_sections"]
            assert "Private Secret" not in json.dumps(refused_mixed)
            assert set((topic_dir / "answers").glob("*.md")) == before_answers

            # 4. Refused bare ambiguous duplicate handle: empty section map, no write.
            monkeypatch.setattr(
                ask_mod,
                "llm_call",
                lambda *_a, **_k: SimpleNamespace(
                    text="Ambiguous claim [Shared_Insights].",
                    model="fake/local",
                    input_tokens=10,
                    output_tokens=10,
                ),
            )
            refused_ambig = await _validate_call(
                client,
                schemas,
                "ask",
                {"topic": "parity", "question": "zephyr turbine calibration ambig"},
                expect_error=True,
            )
            assert refused_ambig["outcome"] == "refused"
            assert refused_ambig["data"]["sources"] == []
            assert refused_ambig["data"]["citation_sections"] == {}
            assert refused_ambig["data"]["citation_sections_withheld_count"] == 0
            assert set((topic_dir / "answers").glob("*.md")) == before_answers

    asyncio.run(_exercise_real())
