# pyright: strict
"""Typed result schemas for the remaining 19 Distill MCP tools."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from distill.mcp.results import CostSummary, MCPToolEnvelope, MCPWriteToolEnvelope

# ── Concepts (4) ────────────────────────────────────────────────────


class ConceptSearchItem(BaseModel):
    path: str
    name: str
    kind: str
    source_count: int
    helpful_count: int
    harmful_count: int
    helpful_lower: int
    harmful_lower: int
    neutral_count: int
    confirmed_disagreement: bool
    contested: bool


class FindConceptsData(BaseModel):
    results: list[ConceptSearchItem] = Field(default_factory=list[ConceptSearchItem])
    count: int = 0
    topic: str = ""


class FindConceptsResult(MCPToolEnvelope):
    data: FindConceptsData | None = None


class ReadConceptData(BaseModel):
    path: str = ""
    content: str = ""


class ReadConceptResult(MCPToolEnvelope):
    data: ReadConceptData | None = None


class ConceptHistoryStep(BaseModel):
    timestamp: str
    replaced_by: str | None = None
    change: str | None = None


class ConceptHistoryData(BaseModel):
    topic: str = ""
    slug: str = ""
    has_live_note: bool = False
    snapshot_count: int = 0
    history: list[ConceptHistoryStep] = Field(default_factory=list[ConceptHistoryStep])


class ConceptHistoryResult(MCPToolEnvelope):
    data: ConceptHistoryData | None = None


class ConceptRepolarizedItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_id: str
    from_polarity: str = Field(alias="from")
    to: str


class ConceptFieldChangeItem(BaseModel):
    field: str
    old: object = None
    new: object = None


class ConceptDiffData(BaseModel):
    topic: str = ""
    slug: str = ""
    old: str = ""
    new: str = ""
    sources_added: list[str] = Field(default_factory=list)
    sources_removed: list[str] = Field(default_factory=list)
    sources_repolarized: list[ConceptRepolarizedItem] = Field(
        default_factory=list[ConceptRepolarizedItem]
    )
    field_changes: list[ConceptFieldChangeItem] = Field(
        default_factory=list[ConceptFieldChangeItem]
    )
    body_diff: str = ""


class ConceptDiffResult(MCPToolEnvelope):
    data: ConceptDiffData | None = None


# ── Costs (1) ───────────────────────────────────────────────────────


class CostsData(BaseModel):
    runs: list[dict[str, object]] = Field(default_factory=list[dict[str, object]])
    total_cost: float | None = None
    runs_shown: int = 0
    total_scope: str = "returned_valid_runs"
    external_cost_status: str = "complete"
    cost_history: dict[str, object] = Field(default_factory=dict)


class CostsResult(MCPToolEnvelope):
    data: CostsData | None = None


# ── Discovery (3) ───────────────────────────────────────────────────


class LearnVideoItem(BaseModel):
    title: str
    status: str


class LearnTopicData(BaseModel):
    topic: str = ""
    videos: list[LearnVideoItem] = Field(default_factory=list[LearnVideoItem])
    cost: CostSummary | None = None


class LearnTopicResult(MCPWriteToolEnvelope):
    data: LearnTopicData | None = None


class SearchVideoItem(BaseModel):
    title: str
    channel: str
    date: str
    url: str
    duration: int
    view_count: int
    score: float
    rationale: str
    ranked_by: str


class SearchVideosData(BaseModel):
    results: list[SearchVideoItem] = Field(default_factory=list[SearchVideoItem])
    ranked_by: str = "none"
    notice: str | None = None
    cost: CostSummary | None = None


class SearchVideosResult(MCPWriteToolEnvelope):
    data: SearchVideosData | None = None


class DiscoverVideoItem(BaseModel):
    title: str
    channel: str
    url: str
    score: float


class DiscoverPaperItem(BaseModel):
    title: str
    authors: list[str] = Field(default_factory=list)
    url: str


class DiscoverCostEstimate(BaseModel):
    expected: float
    low: float
    high: float
    calibrated: bool


class DiscoverData(BaseModel):
    topic: str = ""
    videos: list[DiscoverVideoItem] = Field(default_factory=list[DiscoverVideoItem])
    papers: list[DiscoverPaperItem] = Field(default_factory=list[DiscoverPaperItem])
    video_error: str | None = None
    paper_error: str | None = None
    cost_estimate: DiscoverCostEstimate | None = None
    cost: CostSummary | None = None


class DiscoverResult(MCPWriteToolEnvelope):
    data: DiscoverData | None = None


# ── OKF (2) ─────────────────────────────────────────────────────────


class OkfValidationPayload(BaseModel):
    root: str
    files_checked: int
    ok: bool
    errors: list[dict[str, object]] = Field(default_factory=list[dict[str, object]])
    warnings: list[dict[str, object]] = Field(default_factory=list[dict[str, object]])


class OkfExportData(BaseModel):
    topic: str = ""
    output_dir: str = ""
    files_written: int = 0
    validation: OkfValidationPayload | None = None
    index_path: str = ""
    log_path: str = ""
    llms_txt_path: str = ""
    preview: str = ""


class OkfExportResult(MCPWriteToolEnvelope):
    data: OkfExportData | None = None


class OkfValidateData(BaseModel):
    validation: OkfValidationPayload | None = None


class OkfValidateResult(MCPToolEnvelope):
    data: OkfValidateData | None = None


# ── Papers (1) ──────────────────────────────────────────────────────


class PaperItem(BaseModel):
    title: str
    status: str
    error: str | None = None


class PapersData(BaseModel):
    papers: list[PaperItem] = Field(default_factory=list[PaperItem])
    count: int = 0
    cost: CostSummary | None = None


class PapersResult(MCPWriteToolEnvelope):
    data: PapersData | None = None


# ── Reports & Synthesis (3) ─────────────────────────────────────────


class GenerateReportData(BaseModel):
    words: int = 0
    characters: int = 0
    profile: str = ""
    report: str = ""
    run_id: str = ""
    run_state: str = ""
    cost: CostSummary | None = None


class GenerateReportResult(MCPWriteToolEnvelope):
    data: GenerateReportData | None = None


class SynthesisScopeItem(BaseModel):
    channel: str | None = None
    scope: str | None = None
    corpus: str | None = None
    topic: str | None = None
    status: str
    reason: str | None = None
    error: str | None = None
    two_pass: bool | None = None


class ResynthesizeTopicData(BaseModel):
    results: list[SynthesisScopeItem] = Field(default_factory=list[SynthesisScopeItem])
    cost: CostSummary | None = None


class ResynthesizeTopicResult(MCPWriteToolEnvelope):
    data: ResynthesizeTopicData | None = None


class SynthesizeData(BaseModel):
    action: str | None = None
    required: dict[str, object] | None = None
    results: list[SynthesisScopeItem] = Field(default_factory=list[SynthesisScopeItem])
    cost: CostSummary | None = None


class SynthesizeResult(MCPWriteToolEnvelope):
    data: SynthesizeData | None = None


# ── Sites (1) ───────────────────────────────────────────────────────


class SiteBatchPageItem(BaseModel):
    url: str
    site: str | None = None
    pages: int | None = None
    status: str
    failed_pages: int | None = None
    analyzed_pages: int | None = None
    skipped_pages: int | None = None
    error: str | None = None


class SiteBatchData(BaseModel):
    plan: list[dict[str, object]] | dict[str, object] | None = None
    pages: list[SiteBatchPageItem] = Field(default_factory=list[SiteBatchPageItem])
    count: int = 0
    cost: CostSummary | None = None


class SiteBatchResult(MCPWriteToolEnvelope):
    data: SiteBatchData | None = None


# ── Topics (1) ──────────────────────────────────────────────────────


class ProcessVideoData(BaseModel):
    title: str = ""
    channel: str = ""
    success: bool = False
    insights_path: str | None = None
    cost: CostSummary | None = None


class ProcessVideoResult(MCPWriteToolEnvelope):
    data: ProcessVideoData | None = None


# ── Watch (3) ───────────────────────────────────────────────────────


class CatchUpVideoItem(BaseModel):
    title: str
    success: bool


class CatchUpChannelItem(BaseModel):
    channel: str
    status: str
    error: str | None = None
    checked: int | None = None
    days: int | None = None
    new_videos: int | None = None
    videos: list[CatchUpVideoItem] = Field(default_factory=list[CatchUpVideoItem])


class CatchUpData(BaseModel):
    results: list[CatchUpChannelItem] = Field(default_factory=list[CatchUpChannelItem])
    cost: CostSummary | None = None


class CatchUpResult(MCPWriteToolEnvelope):
    data: CatchUpData | None = None


class WatchAddData(BaseModel):
    name: str = ""
    topic: str = ""
    days: int = 0
    instructions: str = ""
    suggested_instructions: str | None = None
    warning: str | None = None


class WatchAddResult(MCPWriteToolEnvelope):
    data: WatchAddData | None = None


class WatchRemoveData(BaseModel):
    name: str = ""


class WatchRemoveResult(MCPWriteToolEnvelope):
    data: WatchRemoveData | None = None
