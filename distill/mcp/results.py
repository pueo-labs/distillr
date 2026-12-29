# pyright: strict
"""Shared typed result envelopes and core schemas for Distill MCP tools.

Every MCP tool returns a concrete subclass of ``MCPToolEnvelope`` so the SDK
derives a per-tool Draft 2020-12 ``outputSchema``, emits matching
``structuredContent``, and preserves serialized JSON in ``content[0].text`` for
legacy clients. ``DistillMCPServer.call_tool`` sets ``is_error=True`` whenever
``outcome`` is in ``ERROR_OUTCOMES``.
"""

from __future__ import annotations

from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

Outcome = Literal["ok", "empty", "refused", "degraded", "error"]
ERROR_OUTCOMES: frozenset[str] = frozenset({"refused", "error"})

# Kept minimal so tools/list remains compact, especially under lean profile.
TResult = TypeVar("TResult", bound="MCPToolEnvelope")
TWriteResult = TypeVar("TWriteResult", bound="MCPWriteToolEnvelope")


class CostSummary(BaseModel):
    total_cost: float
    total_input_tokens: int
    total_output_tokens: int
    calls: int


class RefusalInfo(BaseModel):
    action: str
    phase: str | None = None
    run_id: str = ""
    telemetry_path: str | None = None
    cost_policy_refused: bool = False
    limit: dict[str, object] | None = None
    details: dict[str, object] | None = None


class MCPToolEnvelope(BaseModel):
    outcome: Outcome
    reason: str
    retryable: bool = False
    requires_approval: bool = False
    error: str | None = None
    message: str | None = None


class MCPWriteToolEnvelope(MCPToolEnvelope):
    refusal: dict[str, object] | None = None


# ── Lean / core 8 tool schemas ──────────────────────────────────────


class AskData(BaseModel):
    answer: str = ""
    sources: list[str] = Field(default_factory=list)
    answer_path: str = ""
    queries_used: list[str] = Field(default_factory=list[str])
    citation_sections: dict[str, str] = Field(
        default_factory=dict[str, str],
        description="Bounded selected retrieval sections by source handle; not per-claim proof.",
    )
    citation_sections_withheld_count: int = Field(
        default=0,
        ge=0,
        description="Supplied labels omitted for source scope, delivery proof, or size.",
    )
    cost: CostSummary | None = None


class AskResult(MCPWriteToolEnvelope):
    data: AskData | None = None


class DoctorCheckItem(BaseModel):
    check: str
    status: str
    detail: str | None = None
    path: str | None = None
    field: str | None = None
    model: str | None = None
    retirement_date: str | None = None
    replacement: str | None = None


class DoctorData(BaseModel):
    checks: list[DoctorCheckItem] = Field(default_factory=list[DoctorCheckItem])


class DoctorResult(MCPToolEnvelope):
    data: DoctorData | None = None


class InsightSearchHit(BaseModel):
    path: str
    preview: str
    score: float
    artifact_type: str
    origin: str
    content_sha256: str


class FindInsightsData(BaseModel):
    results: list[InsightSearchHit] = Field(default_factory=list[InsightSearchHit])
    count: int = 0
    topic: str = ""
    content_sha256_meaning: str = ""


class FindInsightsResult(MCPToolEnvelope):
    data: FindInsightsData | None = None


class FindInsightsSummaryData(BaseModel):
    summary: str = ""
    sources: list[str] = Field(default_factory=list)
    cached: bool = False
    model: str = ""
    cost: CostSummary | None = None


class FindInsightsSummaryResult(MCPWriteToolEnvelope):
    data: FindInsightsSummaryData | None = None


class TopicSummaryEvidence(BaseModel):
    status: str
    newest: str = ""
    selected: str = ""
    reason: str | None = None


class TopicSummaryData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    topic: str
    summary: str
    from_artifact: str = Field(default="", alias="from")
    insights: int = 0
    evidence: TopicSummaryEvidence | None = None


class ListTopicSummaryResult(MCPToolEnvelope):
    data: TopicSummaryData | None = None


class TopicRow(BaseModel):
    topic: str
    path: str
    sources: dict[str, int] = Field(default_factory=dict)
    has_synthesis: bool = False
    summary: str = ""


class ListTopicsData(BaseModel):
    topics: list[TopicRow] = Field(default_factory=list[TopicRow])
    count: int = 0


class ListTopicsResult(MCPToolEnvelope):
    data: ListTopicsData | None = None


class DeliveredRange(BaseModel):
    range: str
    section: str | None = None
    truncated: bool = False
    whole_artifact_sha256: str
    meaning: str


class ReadInsightData(BaseModel):
    path: str = ""
    content: str | None = None
    section: str | None = None
    section_found: bool | None = None
    truncated: bool = False
    expected_content_sha256: str | None = None
    content_sha256: str | None = None
    evidence: dict[str, object] | None = None
    delivered: DeliveredRange | None = None
    appended_xref_sections: list[str] = Field(default_factory=list)


class ReadInsightResult(MCPToolEnvelope):
    data: ReadInsightData | None = None


class ResearchGapsData(BaseModel):
    topic: str = ""
    channels: int = 0
    videos: int = 0
    sites: int = 0
    pages: int = 0
    papers: int = 0
    x_posts: int = 0
    active_source_types: list[str] = Field(default_factory=list)
    latest_video_date: str | None = None
    recency_status: str = ""
    missing_artifacts: list[str] = Field(default_factory=list)
    missing_insights: list[str] = Field(default_factory=list)
    missing_transcripts: list[str] = Field(default_factory=list)
    thin_insights: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)


class ResearchGapsResult(MCPToolEnvelope):
    data: ResearchGapsData | None = None
