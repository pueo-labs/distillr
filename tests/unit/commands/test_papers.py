"""Hermetic boundary tests for the ``paper`` and ``papers`` commands."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from distill import cli
from distill.commands import papers as papers_cmd
from distill.config import DistillConfig
from distill.ingestors.papers.arxiv import PaperRecord
from distill.pipeline import paper_shortlist as shortlist_io
from distill.pipeline.costs import BudgetExceededError, CostTracker, TokenUsage
from distill.pipeline.ranking import RankedPaper
from distill.pipeline.summary import RunSummary

runner = CliRunner()


def _paper(
    paper_id: str = "2607.00001v1",
    *,
    title: str = "Verified Research Systems",
    authors: list[str] | None = None,
) -> PaperRecord:
    return PaperRecord(
        paper_id=paper_id,
        title=title,
        abstract="A substantive paper about verifiable research systems.",
        authors=["Ada Researcher"] if authors is None else authors,
        categories=["cs.AI"],
        published_at="2026-07-01T00:00:00Z",
        abs_url=f"https://arxiv.org/abs/{paper_id}",
    )


def _ranked(record: PaperRecord) -> RankedPaper:
    return RankedPaper(
        paper=record,
        final_score=0.9,
        relevance_score=0.9,
        depth_score=0.8,
        novelty_score=0.7,
        credibility_score=0.9,
        rationale="Directly relevant",
    )


@pytest.fixture
def paper_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DistillConfig:
    """Isolate all default external seams before invoking either command."""
    config = DistillConfig(
        xai_api_key=SecretStr("test-key"),
        distill_output_dir=tmp_path.resolve() / "library",
    )
    expected_config = config

    def allow_budget(received_config, command, projected):
        assert received_config is config
        assert command in {"paper", "papers"}
        assert projected >= 0

    def apply_verify(mode):
        assert mode == ""

    def expand_query(query, *, config: DistillConfig, tracker, expand):
        assert config is expected_config
        return [query]

    monkeypatch.setattr(papers_cmd, "get_config", lambda: config)
    monkeypatch.setattr(papers_cmd, "_require_model", lambda: None)
    monkeypatch.setattr(papers_cmd, "_apply_verify_override", apply_verify)
    monkeypatch.setattr(
        papers_cmd,
        "enforce_projected_workflow_budget",
        allow_budget,
    )
    monkeypatch.setattr(
        papers_cmd,
        "_expand_paper_queries",
        expand_query,
    )
    monkeypatch.setattr(papers_cmd, "model_available", lambda workload: True)
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_papers",
        lambda topic, config, tracker=None: "",
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_corpus",
        lambda topic, config, tracker=None: "",
    )
    monkeypatch.setattr(
        papers_cmd,
        "_run_concepts_after_ingest",
        lambda topic, tracker=None: None,
    )
    return config


def _invoke_papers(*extra: str):
    return runner.invoke(
        cli.app,
        [
            "papers",
            "verified research",
            "--topic",
            "research",
            "--limit",
            "2",
            "--no-expand",
            *extra,
        ],
    )


@pytest.mark.parametrize("command", ["paper", "papers"])
def test_strict_paper_publication_refusal_is_nonzero_and_does_not_synthesize(
    paper_config, monkeypatch, command
):
    record = _paper()
    paper_config.distill_verify = "strict"
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: record)
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda *a, **k: [record])
    monkeypatch.setattr(papers_cmd, "rerank_papers", lambda *a, **k: [_ranked(record)])
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda *a, **k: ("The score reached 99.9 MRR.", "The score was 72.6 MRR."),
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_papers",
        lambda *a, **k: pytest.fail("Refused paper must not trigger synthesis"),
    )
    args = [command, record.paper_id if command == "paper" else "query", "--topic", "strict"]
    if command == "papers":
        args += ["--no-expand", "--no-rerank"]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 1, result.output
    assert "verify strict: refused" in result.output
    assert list(paper_config.topic_dir("strict").rglob("*_Paper.md"))
    assert not list(paper_config.topic_dir("strict").rglob("*_Insights.md"))


def test_paper_batch_workers_bound_analysis_and_serialize_writes(
    paper_config,
    monkeypatch,
):
    records = [
        _paper("2607.00001v1", title="First"),
        _paper("2607.00002v1", title="Second"),
        _paper("2607.00003v1", title="Third"),
    ]
    barrier = threading.Barrier(3)
    lock = threading.Lock()
    coordinator_thread = threading.get_ident()
    writer_threads: list[int] = []
    active = 0
    peak = 0

    def analyze(record, config, *, tracker, intent):
        nonlocal active, peak
        assert config is paper_config
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait(timeout=5)
        # Deliberately finish out of input order. Summary output must still be
        # stable even though independent analysis completes concurrently.
        time.sleep({"First": 0.03, "Second": 0.02, "Third": 0.01}[record.title])
        with lock:
            active -= 1
        return f"# {record.title} insights", f"# {record.title} paper"

    def write(topic, record, config, insights, document):
        assert topic == "research"
        assert insights.endswith("insights")
        assert document.endswith("paper")
        writer_threads.append(threading.get_ident())
        paper_dir = config.paper_dir(topic, record.title, record.paper_id)
        paper_dir.mkdir(parents=True, exist_ok=True)
        return paper_dir

    def find(paper_dir, kind, *, identity=None):
        assert identity is None
        path = paper_dir / f"{kind}.md"
        path.write_text(kind, encoding="utf-8")
        return path

    monkeypatch.setattr(papers_cmd, "analyze_paper", analyze)
    monkeypatch.setattr(papers_cmd, "_write_paper_artifacts", write)
    monkeypatch.setattr(papers_cmd, "find_artifact", find)
    summary = RunSummary(command="papers")

    papers_cmd._analyze_paper_batch(
        records,
        topic="research",
        config=paper_config,
        tracker=papers_cmd.budgeted_cost_tracker(paper_config, "papers"),
        router_config=papers_cmd.RouterConfig(),
        workers=3,
        summary=summary,
    )

    expected_outputs: list[Path] = []
    for record in records:
        paper_dir = paper_config.paper_dir("research", record.title, record.paper_id)
        expected_outputs.extend(
            [(paper_dir / "paper.md").resolve(), (paper_dir / "insights.md").resolve()]
        )
    assert peak == 3
    assert writer_threads == [coordinator_thread, coordinator_thread, coordinator_thread]
    assert summary.output_files == expected_outputs
    assert summary.issues == []


def test_paper_batch_worker_failure_is_isolated_and_ordered(paper_config, monkeypatch):
    records = [
        _paper("2607.00001v1", title="Good One"),
        _paper("2607.00002v1", title="Broken"),
        _paper("2607.00003v1", title="Good Two"),
    ]
    written: list[str] = []

    def analyze(record, config, *, tracker, intent):
        if record.title == "Broken":
            raise ValueError("fixture failure")
        return "# Insights", "# Paper"

    def write(topic, record, config, insights, document):
        written.append(record.title)
        paper_dir = config.paper_dir(topic, record.title, record.paper_id)
        paper_dir.mkdir(parents=True, exist_ok=True)
        return paper_dir

    def find(paper_dir, kind, *, identity=None):
        path = paper_dir / f"{kind}.md"
        path.write_text(kind, encoding="utf-8")
        return path

    monkeypatch.setattr(papers_cmd, "analyze_paper", analyze)
    monkeypatch.setattr(papers_cmd, "_write_paper_artifacts", write)
    monkeypatch.setattr(papers_cmd, "find_artifact", find)
    summary = RunSummary(command="papers")

    papers_cmd._analyze_paper_batch(
        records,
        topic="research",
        config=paper_config,
        tracker=papers_cmd.budgeted_cost_tracker(paper_config, "papers"),
        router_config=papers_cmd.RouterConfig(),
        workers=2,
        summary=summary,
    )

    assert sorted(written) == ["Good One", "Good Two"]
    assert len(summary.issues) == 1
    assert summary.issues[0].stage == "paper-analysis"
    assert summary.issues[0].context == "Broken"
    assert dict(summary.issues[0].details)["paper_id"] == "2607.00002v1"


def test_papers_workers_are_strictly_bounded_by_the_cli(paper_config):
    result = _invoke_papers("--workers", "4")

    assert result.exit_code == 2
    assert "less than or equal to 3" in result.output or "not in the range 1<=x<=3" in result.output


def test_completed_paper_turns_missing_results_and_write_failures_into_item_errors(
    paper_config,
    monkeypatch,
):
    record = _paper("2607.00001v1", title="Defensive Result")
    missing = papers_cmd.BoundedTaskResult[PaperRecord, tuple[str, str]](
        index=0,
        item=record,
    )

    path, error = papers_cmd._write_completed_paper(
        missing,
        topic="research",
        config=paper_config,
    )

    assert path is None
    assert isinstance(error, RuntimeError)

    def fail_write(*_args, **_kwargs):
        raise OSError("fixture write failure")

    monkeypatch.setattr(papers_cmd, "_write_paper_artifacts", fail_write)
    completed = papers_cmd.BoundedTaskResult(
        index=0,
        item=record,
        value=("# Insights", "# Paper"),
    )

    path, error = papers_cmd._write_completed_paper(
        completed,
        topic="research",
        config=paper_config,
    )

    assert path is None
    assert isinstance(error, OSError)
    assert str(error) == "fixture write failure"

    def stop_write(*_args, **_kwargs):
        raise BudgetExceededError(spent=1.01, budget=1.0)

    monkeypatch.setattr(papers_cmd, "_write_paper_artifacts", stop_write)
    with pytest.raises(BudgetExceededError):
        papers_cmd._write_completed_paper(
            completed,
            topic="research",
            config=paper_config,
        )


def test_paper_tail_call_count_matches_papers_only_and_mixed_corpus(paper_config):
    assert papers_cmd._paper_tail_calls("research", paper_config) == 1

    topic_dir = paper_config.topic_dir("research")
    topic_dir.mkdir(parents=True, exist_ok=True)
    (topic_dir / "paper_synthesis.md").write_text("papers", encoding="utf-8")
    assert papers_cmd._paper_tail_calls("research", paper_config) == 1

    channel_dir = paper_config.channel_dir("research", "Lab")
    channel_dir.mkdir(parents=True, exist_ok=True)
    (channel_dir / "synthesis.md").write_text("channel", encoding="utf-8")
    assert papers_cmd._paper_tail_calls("research", paper_config) == 2


def test_paper_fetch_failure_refuses_before_analysis(paper_config, monkeypatch):
    analysis_calls: list[PaperRecord] = []
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: None)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda record, config, *, tracker, intent: analysis_calls.append(record),
    )

    result = runner.invoke(cli.app, ["paper", "missing", "--topic", "research"])

    assert result.exit_code == 1
    assert analysis_calls == []
    assert "Could not fetch paper metadata" in result.output


def test_completed_paper_artifacts_skip_unreadable_or_non_object_metadata(
    paper_config: DistillConfig,
) -> None:
    papers_dir = paper_config.papers_dir("research")
    broken = papers_dir / "broken"
    listed = papers_dir / "listed"
    broken.mkdir(parents=True)
    listed.mkdir(parents=True)
    (broken / "metadata.json").write_text("{not-json", encoding="utf-8")
    (listed / "metadata.json").write_text("[]\n", encoding="utf-8")
    assert papers_cmd._completed_paper_artifacts(paper_config, "research", "2607.00001v1") is None


def test_exact_completed_paper_version_replay_is_a_write_free_noop(
    paper_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _paper()
    paper_dir = paper_config.paper_dir("research", record.title, record.paper_id)
    paper_dir.mkdir(parents=True, exist_ok=True)
    (paper_dir / "metadata.json").write_text(
        json.dumps(record.metadata()),
        encoding="utf-8",
    )
    paper_path = paper_dir / "paper.md"
    insights_path = paper_dir / "insights.md"
    paper_path.write_text("Existing paper receipt", encoding="utf-8")
    insights_path.write_text(
        f"---\npaper_id: {record.paper_id}\n---\n\nExisting insight",
        encoding="utf-8",
    )
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (paper_path, insights_path)
    }
    analyze = MagicMock()
    require_model = MagicMock()
    enforce_budget = MagicMock()
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: record)
    monkeypatch.setattr(papers_cmd, "analyze_paper", analyze)
    monkeypatch.setattr(papers_cmd, "_require_model", require_model)
    monkeypatch.setattr(papers_cmd, "enforce_projected_workflow_budget", enforce_budget)

    result = runner.invoke(cli.app, ["paper", record.paper_id, "--topic", "research"])

    assert result.exit_code == 0, result.output
    assert "Already complete for this exact arXiv version" in result.output
    assert "--force" in result.output
    analyze.assert_not_called()
    require_model.assert_not_called()
    enforce_budget.assert_not_called()
    assert {
        path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (paper_path, insights_path)
    } == before
    assert not (paper_config.library_dir / ".distill" / "cost_log.jsonl").exists()

    analyze.return_value = ("Refreshed insight", "Existing paper receipt")
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, record, config, insights, document: paper_dir,
    )
    monkeypatch.setattr(papers_cmd, "display_summary", lambda *args, **kwargs: None)
    forced = runner.invoke(
        cli.app,
        ["paper", record.paper_id, "--topic", "research", "--force"],
    )

    assert forced.exit_code == 0, forced.output
    analyze.assert_called_once()
    require_model.assert_called_once()
    enforce_budget.assert_called_once()


def test_new_arxiv_version_is_not_hidden_by_completed_older_version(
    paper_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    older = _paper("2607.00001v1")
    current = _paper("2607.00001v2")
    old_dir = paper_config.paper_dir("research", older.title, older.paper_id)
    old_dir.mkdir(parents=True, exist_ok=True)
    (old_dir / "metadata.json").write_text(
        json.dumps(older.metadata()),
        encoding="utf-8",
    )
    (old_dir / "paper.md").write_text("v1 receipt", encoding="utf-8")
    (old_dir / "insights.md").write_text("v1 insight", encoding="utf-8")
    output_dir = tmp_path / "v2-artifacts"
    output_dir.mkdir()
    analyze = MagicMock(return_value=("v2 insight", "v2 receipt"))
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: current)
    monkeypatch.setattr(papers_cmd, "analyze_paper", analyze)
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, record, config, insights, document: output_dir,
    )
    monkeypatch.setattr(papers_cmd, "display_summary", lambda *args, **kwargs: None)

    result = runner.invoke(cli.app, ["paper", current.paper_id, "--topic", "research"])

    assert result.exit_code == 0, result.output
    analyze.assert_called_once()


def test_paper_without_authors_or_optional_syntheses_completes(paper_config, monkeypatch, tmp_path):
    record = _paper(authors=[])
    paper_dir = tmp_path / "paper-artifacts"
    paper_dir.mkdir()
    artifacts: list[tuple[str, str | None]] = []
    summaries = []
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: record)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda received, config, *, tracker, intent: ("# Insights", "# Paper"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, received, config, insights, document: paper_dir,
    )

    def find(path, kind, *, identity=None):
        artifacts.append((kind, identity))
        return path / f"{kind}.md"

    monkeypatch.setattr(papers_cmd, "find_artifact", find)
    monkeypatch.setattr(
        papers_cmd,
        "display_summary",
        lambda summary, **kwargs: summaries.append(summary),
    )

    result = runner.invoke(cli.app, ["paper", record.paper_id, "--topic", "research"])

    assert result.exit_code == 0, result.output
    assert record.title in result.output
    assert "Ada Researcher" not in result.output
    assert artifacts == [("paper", None), ("insights", None)]
    assert len(summaries) == 1
    assert summaries[0].estimated_cost == 0.0


@pytest.mark.parametrize(
    ("paper_synthesis", "corpus_synthesis", "expected_optional"),
    [
        ("", "", []),
        ("paper synthesis", "", [("paper_synthesis", "research")]),
        ("", "corpus synthesis", [("corpus_synthesis", "research")]),
        (
            "paper synthesis",
            "corpus synthesis",
            [
                ("paper_synthesis", "research"),
                ("corpus_synthesis", "research"),
            ],
        ),
    ],
)
def test_paper_records_optional_synthesis_outputs(
    paper_config,
    monkeypatch,
    tmp_path,
    paper_synthesis,
    corpus_synthesis,
    expected_optional,
):
    record = _paper()
    paper_dir = tmp_path / "paper-artifacts"
    paper_dir.mkdir()
    artifacts: list[tuple[str, str | None]] = []
    monkeypatch.setattr(papers_cmd, "fetch_arxiv_paper", lambda target: record)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda received, config, *, tracker, intent: ("# Insights", "# Paper"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, received, config, insights, document: paper_dir,
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_papers",
        lambda topic, config, tracker=None: paper_synthesis,
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_corpus",
        lambda topic, config, tracker=None: corpus_synthesis,
    )

    def find(path, kind, *, identity=None):
        artifacts.append((kind, identity))
        return path / f"{kind}.md"

    monkeypatch.setattr(papers_cmd, "find_artifact", find)

    result = runner.invoke(cli.app, ["paper", record.paper_id, "--topic", "research"])

    assert result.exit_code == 0, result.output
    assert artifacts == [("paper", None), ("insights", None), *expected_optional]


def test_papers_rejects_invalid_sort_before_configuration(monkeypatch):
    config_calls: list[str] = []
    monkeypatch.setattr(papers_cmd, "get_config", lambda: config_calls.append("config"))

    result = runner.invoke(cli.app, ["papers", "query", "--sort", "oldest"])

    assert result.exit_code == 1
    assert config_calls == []
    assert "--sort must be 'relevance' or 'date'" in result.output


def test_papers_rejects_invalid_rigor_before_configuration(monkeypatch):
    config_calls: list[str] = []
    monkeypatch.setattr(papers_cmd, "get_config", lambda: config_calls.append("config"))

    result = runner.invoke(cli.app, ["papers", "query", "--rigor", "absolute"])

    assert result.exit_code == 1
    assert config_calls == []
    assert "Unknown --rigor 'absolute'" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_papers_query_fallback_persists_lens_and_warns_on_model_fallback(paper_config, monkeypatch):
    record = _paper()
    observed: dict[str, object] = {}

    def expand_query(query, *, config, tracker, expand):
        observed["expand"] = expand
        return []

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", expand_query)

    def search(query, *, limit, sort):
        observed.update(search_query=query, search_limit=limit, search_sort=sort)
        return [record]

    def persist(config, topic, query, lens):
        observed.update(topic=topic, lens=lens)

    def rerank(query, candidates, config, *, tracker, top_n, use_llm):
        observed.update(top_n=top_n, use_llm=use_llm)
        return [_ranked(record)]

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search)
    monkeypatch.setattr(papers_cmd, "_persist_lens", persist)
    monkeypatch.setattr(papers_cmd, "rerank_papers", rerank)
    monkeypatch.setattr(papers_cmd, "model_available", lambda workload: False)
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    result = _invoke_papers("--preview", "--lens", "research")

    assert result.exit_code == 0, result.output
    assert observed == {
        "search_query": "verified research",
        "search_limit": 10,
        "search_sort": "relevance",
        "expand": False,
        "top_n": 2,
        "use_llm": False,
    }
    assert "deterministic ranking fallback" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_papers_multi_query_uses_bounded_multi_search(paper_config, monkeypatch):
    record = _paper()
    observed: dict[str, object] = {}

    def expand_query(query, *, config, tracker, expand):
        observed["expand"] = expand
        return ["query one", "query two"]

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", expand_query)

    def search(queries, *, limit_per_query, sort):
        observed.update(
            queries=queries,
            limit_per_query=limit_per_query,
            sort=sort,
        )
        return [record]

    def rerank(query, candidates, config, *, tracker, top_n, use_llm):
        observed.update(top_n=top_n, use_llm=use_llm)
        return [_ranked(record)]

    monkeypatch.setattr(papers_cmd, "search_arxiv_multi", search)
    monkeypatch.setattr(papers_cmd, "rerank_papers", rerank)
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    result = runner.invoke(
        cli.app,
        [
            "papers",
            "verified research",
            "--topic",
            "research",
            "--limit",
            "2",
            "--preview",
            "--no-rerank",
        ],
    )

    assert result.exit_code == 0, result.output
    assert observed == {
        "queries": ["query one", "query two"],
        "expand": True,
        "limit_per_query": 10,
        "sort": "relevance",
        "top_n": 2,
        "use_llm": False,
    }


def test_papers_all_expanded_queries_fail_on_network(paper_config, monkeypatch):
    from distill.ingestors.net import NetworkError
    from distill.ingestors.papers import arxiv

    def fail_search(*args, **kwargs):
        raise NetworkError("DNS resolution failed for https://export.arxiv.org")

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", lambda *a, **kw: ["one", "two"])
    monkeypatch.setattr(arxiv, "search_arxiv_papers", fail_search)

    result = _invoke_papers("--no-rerank")
    assert result.exit_code == 4, result.output
    assert "No arXiv search completed" in result.output
    assert "DNS resolution failed" in result.output


@pytest.mark.parametrize("network_failure", [False, True])
def test_papers_search_exception_reports_issue(paper_config, monkeypatch, network_failure):
    from distill.ingestors.net import NetworkError

    def fail_search(query, *, limit, sort):
        error_type = NetworkError if network_failure else RuntimeError
        raise error_type("arXiv unavailable")

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", fail_search)

    result = _invoke_papers("--no-rerank")

    assert result.exit_code == (4 if network_failure else 1)
    assert "arXiv search failed: arXiv unavailable" in result.output
    assert "paper-search" in result.output


def test_papers_empty_search_refuses(paper_config, monkeypatch):
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [],
    )

    result = _invoke_papers("--no-rerank")

    assert result.exit_code == 1
    assert "No papers found for query" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_papers_converged_corpus_is_a_clean_no_op(paper_config, monkeypatch):
    from distill.library import ingested as ingested_module
    from distill.pipeline import discovery as discovery_module

    record = _paper()
    rerank_calls: list[str] = []
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [record],
    )
    monkeypatch.setattr(
        ingested_module,
        "ingested_source_ids",
        lambda topic_dir: {record.paper_id},
    )
    monkeypatch.setattr(
        discovery_module,
        "filter_ingested_candidates",
        lambda papers, videos, *, ingested: ([], [], 1),
    )

    def unexpected_rerank(query, candidates, config, *, tracker, top_n, use_llm):
        rerank_calls.append(query)
        return []

    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        unexpected_rerank,
    )

    result = _invoke_papers("--preview", "--no-rerank")

    assert result.exit_code == 0, result.output
    assert rerank_calls == []
    assert "Excluded 1 paper(s) already in 'research'" in result.output
    assert "Every returned paper is already" in result.output
    assert "Corpus is current" not in result.output


def test_papers_isolates_item_failure_and_runs_requested_concepts(
    paper_config, monkeypatch, tmp_path
):
    failed = _paper("2607.00001v1", title="Broken Analysis")
    succeeded = _paper("2607.00002v1", title="Successful Analysis")
    analyzed: list[str] = []
    issues: list[dict[str, object]] = []
    concepts: list[str] = []
    artifacts: list[tuple[str, str | None]] = []
    paper_dir = tmp_path / "paper-output"
    paper_dir.mkdir()

    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [failed, succeeded],
    )
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [
            _ranked(failed),
            _ranked(succeeded),
        ],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    def analyze(record, config, *, tracker, intent):
        analyzed.append(record.paper_id)
        if record is failed:
            raise RuntimeError("analysis failed")
        return "# Insights", "# Paper"

    def record_issue(summary, *, stage, exc, context, details):
        issues.append(
            {
                "stage": stage,
                "error": str(exc),
                "context": context,
                "details": details,
            }
        )

    monkeypatch.setattr(papers_cmd, "analyze_paper", analyze)
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, record, config, insights, document: paper_dir,
    )

    def find(path, kind, *, identity=None):
        artifacts.append((kind, identity))
        return path / f"{kind}.md"

    monkeypatch.setattr(papers_cmd, "find_artifact", find)
    monkeypatch.setattr(papers_cmd.cli_shared, "record_exception_issue", record_issue)
    monkeypatch.setattr(
        papers_cmd,
        "_run_concepts_after_ingest",
        lambda topic, *, tracker: concepts.append(topic),
    )

    result = _invoke_papers("--no-rerank", "--concepts")

    assert result.exit_code == 0, result.output
    assert analyzed == [failed.paper_id, succeeded.paper_id]
    assert issues == [
        {
            "stage": "paper-analysis",
            "error": "analysis failed",
            "context": failed.title,
            "details": {"topic": "research", "paper_id": failed.paper_id},
        }
    ]
    assert concepts == ["research"]
    assert artifacts == [("paper", None), ("insights", None)]
    assert "failed 1" in result.output
    assert "completed 1/2" in result.output


@pytest.mark.parametrize(
    ("paper_synthesis", "corpus_synthesis", "expected_optional"),
    [
        ("", "", []),
        ("paper synthesis", "", [("paper_synthesis", "research")]),
        ("", "corpus synthesis", [("corpus_synthesis", "research")]),
        (
            "paper synthesis",
            "corpus synthesis",
            [
                ("paper_synthesis", "research"),
                ("corpus_synthesis", "research"),
            ],
        ),
    ],
)
def test_papers_records_optional_syntheses_without_running_concepts(
    paper_config,
    monkeypatch,
    tmp_path,
    paper_synthesis,
    corpus_synthesis,
    expected_optional,
):
    record = _paper()
    paper_dir = tmp_path / "paper-output"
    paper_dir.mkdir()
    artifacts: list[tuple[str, str | None]] = []
    concepts: list[str] = []
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [record],
    )
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda received, config, *, tracker, intent: ("# Insights", "# Paper"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, received, config, insights, document: paper_dir,
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_papers",
        lambda topic, config, tracker=None: paper_synthesis,
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_corpus",
        lambda topic, config, tracker=None: corpus_synthesis,
    )
    monkeypatch.setattr(
        papers_cmd,
        "_run_concepts_after_ingest",
        lambda topic, *, tracker: concepts.append(topic),
    )

    def find(path, kind, *, identity=None):
        artifacts.append((kind, identity))
        return path / f"{kind}.md"

    monkeypatch.setattr(papers_cmd, "find_artifact", find)

    result = _invoke_papers("--no-rerank")

    assert result.exit_code == 0, result.output
    assert artifacts == [("paper", None), ("insights", None), *expected_optional]
    assert concepts == []


def test_papers_budget_crossing_is_a_hard_stop(paper_config, monkeypatch):
    first = _paper("2607.00001v1", title="Budget Crossing")
    second = _paper("2607.00002v1", title="Must Not Run")
    issue_calls: list[str] = []
    analyzed: list[str] = []
    writes: list[str] = []
    syntheses: list[str] = []
    concepts: list[str] = []
    paper_dir = paper_config.library_dir / "budget-output"
    paper_dir.mkdir(parents=True)
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [first, second],
    )
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [
            _ranked(first),
            _ranked(second),
        ],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    def exceed_budget(record, config, *, tracker, intent):
        analyzed.append(record.paper_id)
        if record is first:
            raise BudgetExceededError(spent=1.01, budget=1.0)
        return "# Insights", "# Paper"

    monkeypatch.setattr(papers_cmd, "analyze_paper", exceed_budget)

    def write_artifacts(topic, record, config, insights, document):
        writes.append(record.paper_id)
        return paper_dir

    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        write_artifacts,
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_papers",
        lambda topic, config, tracker=None: syntheses.append("paper"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "synthesize_corpus",
        lambda topic, config, tracker=None: syntheses.append("corpus"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_run_concepts_after_ingest",
        lambda topic, *, tracker: concepts.append(topic),
    )

    def record_issue(summary, *, stage, exc, context, details):
        issue_calls.append(stage)

    monkeypatch.setattr(papers_cmd.cli_shared, "record_exception_issue", record_issue)

    result = _invoke_papers("--no-rerank", "--concepts")

    assert isinstance(result.exception, BudgetExceededError)
    assert analyzed == [first.paper_id]
    assert writes == []
    assert syntheses == []
    assert concepts == []
    assert issue_calls == []


class _Router:
    def __init__(self, provider: str, model: str) -> None:
        self._provider = provider
        self._model = model

    def resolve(self, _workload: str = "") -> tuple[str, str]:
        return self._provider, self._model


def _write_paper_bench(library: Path) -> None:
    bench = library / ".distill" / "bench"
    bench.mkdir(parents=True, exist_ok=True)
    (bench / "results.jsonl").write_text(
        '{"outcome":"success","model":"qwen3.8:27b","provider":"ollama",'
        '"prefill_tokens_per_second":12.6,"decode_tokens_per_second":3.1,'
        '"load_plus_queue_seconds":20.0}\n',
        encoding="utf-8",
    )


def test_papers_run_projection_prints_local_time_budget(paper_config, capsys) -> None:
    _write_paper_bench(paper_config.library_dir)
    papers_cmd._papers_run_projection(
        2,
        synthesis_calls=1,
        projected_cost=0.0,
        config=paper_config,
        router_config=_Router("ollama", "qwen3.8:27b"),
    )
    output = capsys.readouterr().out
    assert "$0.00" in output
    assert "wall clock is the budget" in output
    assert "qwen3.8:27b" in output
    assert "This projection covers analysis only" in output
    assert "--from-shortlist" in output


def test_papers_run_projection_warns_on_metered_cloud(paper_config, capsys) -> None:
    papers_cmd._papers_run_projection(
        2,
        synthesis_calls=1,
        projected_cost=1.2,
        config=paper_config,
        router_config=_Router("xai", "grok-4.6"),
    )
    output = capsys.readouterr().out
    assert "Projected spend $1.20 on a metered cloud API" in output
    assert "not local $0" in output


def test_planned_paper_seconds_are_zero_on_cloud_and_positive_when_benched(
    paper_config,
) -> None:
    assert papers_cmd._planned_paper_seconds(_Router("xai", "grok-4.6"), paper_config) == 0.0
    assert papers_cmd._planned_paper_seconds(_Router("ollama", "qwen3.8:27b"), paper_config) == 0.0
    _write_paper_bench(paper_config.library_dir)
    assert papers_cmd._planned_paper_seconds(_Router("ollama", "qwen3.8:27b"), paper_config) > 0


def test_papers_usage_requires_a_query_or_one_shortlist_flag() -> None:
    missing = runner.invoke(cli.app, ["papers"])
    both = runner.invoke(
        cli.app,
        ["papers", "query", "--from-shortlist", "abc123abc123", "--run-last-preview"],
    )
    preview = runner.invoke(
        cli.app,
        ["papers", "query", "--preview", "--run-last-preview"],
    )

    assert missing.exit_code == 2
    assert "Pass a query, --from-shortlist, or --run-last-preview." in missing.output
    assert both.exit_code == 2
    assert "only one of --from-shortlist or --run-last-preview" in both.output
    assert preview.exit_code == 2
    assert "--preview cannot be combined" in preview.output


def test_unpreviewed_search_still_requests_llm_rerank(paper_config, monkeypatch) -> None:
    record = _paper()
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda query, *, limit, sort: [record],
    )

    def rerank(query, candidates, config, *, tracker, top_n, use_llm):
        seen["use_llm"] = use_llm
        return [_ranked(record)]

    monkeypatch.setattr(papers_cmd, "rerank_papers", rerank)
    monkeypatch.setattr(papers_cmd, "model_available", lambda workload: False)
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda received, config, *, tracker, intent: ("# Insights", "# Paper"),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, received, config, insights, document: paper_config.library_dir,
    )
    monkeypatch.setattr(
        papers_cmd,
        "find_artifact",
        lambda path, kind, *, identity=None: path / f"{kind}.md",
    )

    result = _invoke_papers("--no-expand")

    assert result.exit_code == 0, result.output
    assert seen["use_llm"] is True
    assert "deterministic ranking fallback" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_preview_falls_back_when_the_route_is_blocked(paper_config, monkeypatch) -> None:
    from distill.llm.cost_policy import CostPolicyError

    record = _paper()
    calls: list[bool] = []

    def expand(query, *, config, tracker, expand):
        raise CostPolicyError("metered")

    def rerank(query, candidates, config, *, tracker, top_n, use_llm):
        calls.append(use_llm)
        if use_llm:
            raise CostPolicyError("metered")
        return [_ranked(record)]

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", expand)
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda query, *, limit, sort: [record])
    monkeypatch.setattr(papers_cmd, "rerank_papers", rerank)
    monkeypatch.setattr(papers_cmd, "model_available", lambda workload: True)
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    blocked = _invoke_papers()
    assert isinstance(blocked.exception, CostPolicyError)

    preview = _invoke_papers("--preview", "--limit", "1")
    assert preview.exit_code == 0, preview.output
    assert "Query expansion skipped under no-metered" in preview.output
    assert calls == [True, False]
    assert "deterministic ranking fallback" in preview.output
    assert "--from-shortlist" in preview.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_preview_shortlist_replays_the_same_papers_without_search(
    paper_config, monkeypatch
) -> None:
    first = _paper("2607.00001v1", title="First Paper")
    second = _paper("2607.00002v1", title="Second Paper")
    searches: list[str] = []
    reranks: list[str] = []
    analyzed: list[str] = []

    def search(query, *, limit, sort):
        searches.append(query)
        return [second, first]

    def rerank(query, candidates, config, *, tracker, top_n, use_llm):
        reranks.append(query)
        return [
            _ranked(first),
            _ranked(second),
        ]

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search)
    monkeypatch.setattr(papers_cmd, "rerank_papers", rerank)
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    monkeypatch.setattr(
        papers_cmd,
        "analyze_paper",
        lambda received, config, *, tracker, intent: (
            analyzed.append(received.paper_id) or ("# I", "# P")
        ),
    )
    monkeypatch.setattr(
        papers_cmd,
        "_write_paper_artifacts",
        lambda topic, received, config, insights, document: paper_config.library_dir,
    )
    monkeypatch.setattr(
        papers_cmd,
        "find_artifact",
        lambda path, kind, *, identity=None: path / f"{kind}.md",
    )

    preview = runner.invoke(
        cli.app,
        [
            "papers",
            "temporal knowledge graph",
            "--topic",
            "tkg",
            "--limit",
            "1",
            "--no-expand",
            "--preview",
        ],
    )
    assert preview.exit_code == 0, preview.output
    assert "Planned arXiv searches: 1" in preview.output
    assert searches == ["temporal knowledge graph"]
    assert reranks == ["temporal knowledge graph"]
    directory = paper_config.topic_dir("tkg") / ".distill" / "shortlists"
    shortlist_id = next(path.stem for path in directory.glob("*.json"))
    assert len(shortlist_id) == 64
    assert f"--from-shortlist {shortlist_id}" in preview.output

    searches.clear()
    reranks.clear()
    replay = runner.invoke(
        cli.app,
        ["papers", "--from-shortlist", shortlist_id, "--topic", "tkg", "--limit", "1"],
    )
    assert replay.exit_code == 0, replay.output
    assert searches == []
    assert reranks == []
    assert analyzed == [first.paper_id]
    assert "No arXiv search and no rerank" in replay.output
    assert "saved preview" in replay.output or "Shortlist:" in replay.output

    empty = runner.invoke(
        cli.app,
        ["papers", "--from-shortlist", shortlist_id, "--topic", "tkg", "--limit", "0"],
    )
    assert empty.exit_code == 1
    assert "empty at this limit" in empty.output

    mismatch = runner.invoke(cli.app, ["papers", "--from-shortlist", "abc123abc123"])
    assert mismatch.exit_code == 1
    assert "Pass --topic" in mismatch.output

    last = runner.invoke(
        cli.app, ["papers", "--run-last-preview", "--topic", "tkg", "--limit", "1"]
    )
    assert last.exit_code == 0, last.output
    assert analyzed == [first.paper_id, first.paper_id]


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_small_limit_keeps_two_expanded_queries(paper_config, monkeypatch) -> None:
    record = _paper()
    observed: dict[str, object] = {}

    def expand(query, *, config, tracker, expand):
        return [f"q{index}" for index in range(6)]

    def search(queries, *, limit_per_query, sort):
        observed["queries"] = list(queries)
        return [record]

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", expand)
    monkeypatch.setattr(papers_cmd, "search_arxiv_multi", search)
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)

    result = runner.invoke(
        cli.app,
        ["papers", "temporal", "--topic", "tkg", "--limit", "1", "--preview", "--no-rerank"],
    )

    assert result.exit_code == 0, result.output
    assert observed["queries"] == ["q0", "q1"]
    assert "Planned arXiv searches: 2" in result.output
    assert "3 second minimum" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_saved_shortlist_can_be_refused_as_stale(paper_config, monkeypatch) -> None:
    record = _paper()
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda query, *, limit, sort: [record])
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    preview = runner.invoke(
        cli.app,
        ["papers", "temporal", "--topic", "tkg", "--limit", "1", "--no-expand", "--preview"],
    )
    assert preview.exit_code == 0, preview.output
    directory = paper_config.topic_dir("tkg") / ".distill" / "shortlists"
    path = next(directory.glob("*.json"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["created_at"] = "2020-01-01T00:00:00Z"
    path.write_text(json.dumps(payload), encoding="utf-8")

    stale = runner.invoke(cli.app, ["papers", "--run-last-preview", "--topic", "tkg"])
    assert stale.exit_code == 1
    assert "DISTILL_SHORTLIST_MAX_AGE_HOURS" in stale.output


@pytest.mark.parametrize("captured", ["2607.00001v1", "2607.00001v3"])
@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_saved_preview_rechecks_library_without_substituting_latest(
    paper_config, monkeypatch, captured
):
    from distill.pipeline.paper_shortlist import save_paper_shortlist

    reviewed = _paper("2607.00001v2")
    save_paper_shortlist(
        paper_config,
        topic="tkg",
        query="temporal",
        expansion_queries=["temporal"],
        model="local",
        ranked=[_ranked(reviewed)],
    )
    observed = []
    monkeypatch.setattr(
        "distill.library.ingested.ingested_source_ids", lambda topic: frozenset({captured})
    )
    monkeypatch.setattr(
        papers_cmd, "_run_paper_ingest", lambda **kwargs: observed.extend(kwargs["ranked"])
    )
    monkeypatch.setattr(
        papers_cmd,
        "search_arxiv_papers",
        lambda *a, **k: pytest.fail("Replay must not search for a newer revision"),
    )
    result = runner.invoke(cli.app, ["papers", "--run-last-preview", "--topic", "tkg"])
    assert result.exit_code == 1, result.output
    assert observed == []
    if captured.endswith("v1"):
        assert "2607.00001v2" in result.output
        assert "Revision publication requires" in result.output
    else:
        assert "Saved shortlist is empty" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_no_metered_preview_json_and_replay_policy(paper_config, monkeypatch):
    record = _paper("2607.00001v1", title="Reviewed Paper")
    monkeypatch.setenv("DISTILL_PROVIDER", "xai")
    monkeypatch.setenv("DISTILL_MODEL", "grok-4.6")
    monkeypatch.setenv("XAI_API_KEY", "test-only-key")
    monkeypatch.setenv("DISTILL_COST_MODE", "auto")
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda query, *, limit, sort: [record])
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    observed = []
    monkeypatch.setattr(
        papers_cmd, "_run_paper_ingest", lambda **kwargs: observed.extend(kwargs["ranked"])
    )
    result = runner.invoke(
        cli.app,
        [
            "--cost-mode",
            "no-metered",
            "--json",
            "papers",
            "quality",
            "--topic",
            "quality",
            "--limit",
            "1",
            "--no-expand",
            "--no-rerank",
            "--preview",
        ],
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "ok"
    data = envelope["data"]
    assert data["cost_mode"] == "no-metered"
    assert data["preview_actual"]["cost_usd"] == 0.0
    assert data["preview_actual"]["direct_recorded_cost_usd"] == 0.0
    assert data["preview_actual"]["external_cost_status"] == "not_used"
    assert data["preview_actual"]["model_calls"] == 0
    assert data["preview_actual"]["ledger_status"] == "persisted"
    ledger = paper_config.library_dir / ".distill" / "cost_log.jsonl"
    row = json.loads(ledger.read_text().splitlines()[-1])
    assert row["command"] == "papers_preview"
    assert row["metadata"]["shortlist_id"] == data["shortlist_id"]
    assert row["actual_cost"] == 0
    assert data["preview_actual"]["input_tokens"] == data["preview_actual"]["output_tokens"] == 0
    assert data["ingestion_projection"]["state"] == "held"
    assert data["ingestion_projection"]["cost_usd"] is None
    assert not data["ingestion_projection"]["live_readiness_verified"]
    assert data["selection"][0]["paper_id"] == record.paper_id
    assert data["replay_argv"][:3] == ["distill", "--cost-mode", "no-metered"]
    assert data["latest_replay_argv"][:3] == ["distill", "--cost-mode", "no-metered"]
    assert len(data["shortlist_id"]) == 64
    assert observed == []
    replay = [
        "papers",
        "--from-shortlist",
        data["shortlist_id"],
        "--topic",
        "quality",
        "--limit",
        "1",
    ]
    monkeypatch.setenv("DISTILL_COST_MODE", "paid-ok")
    bare = runner.invoke(cli.app, ["--json", *replay])
    assert bare.exit_code != 0
    assert "Saved shortlist requires no-metered" in json.loads(bare.stdout)["error"]
    explicit = runner.invoke(cli.app, ["--cost-mode", "no-metered", *replay])
    assert explicit.exit_code != 0
    assert observed == []
    paid = runner.invoke(cli.app, ["--cost-mode", "paid-ok", *replay])
    assert paid.exit_code == 0, paid.output
    assert [item.paper.paper_id for item in observed] == [record.paper_id]


def test_no_metered_projection_checks_each_possible_route(monkeypatch):
    from distill.llm.router import RouterConfig
    from distill.pipeline.costs import estimate_paper_workflow_cost

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    local = RouterConfig(
        provider="ollama",
        model="fixture:1",
        cost_mode="no-metered",
        site_provider="ollama",
        analysis_provider="ollama",
        synthesis_provider="ollama",
        concepts_provider="ollama",
        fallback_provider="",
        fallback_model="",
    )
    allowed, routes = papers_cmd._paper_route_preflight(local, concepts_flag=True)
    assert allowed
    assert {row["workload"] for row in routes} == {"site", "analysis", "synthesis", "concepts"}
    assert all(row["state"] == "configuration_passed" for row in routes)
    assert estimate_paper_workflow_cost(1, synthesis_calls=1, router_config=local) == 0
    mixed = local.model_copy(update={"site_provider": "xai"})
    allowed, routes = papers_cmd._paper_route_preflight(mixed, concepts_flag=False)
    assert not allowed
    assert next(row["state"] for row in routes if row["workload"] == "site") == "policy_blocked"


@pytest.mark.parametrize("kind", ["host-managed", "unknown"])
def test_preview_cost_receipt_never_calls_missing_external_price_zero(kind):
    tracker = CostTracker()
    tracker.entries.append(
        TokenUsage(prompt_tokens=7, completion_tokens=4, model="fixture", provider_type=kind)
    )
    receipt = papers_cmd._preview_cost_receipt(tracker)
    assert receipt["cost_usd"] is None
    assert receipt["direct_recorded_cost_usd"] == 0
    assert receipt["external_cost_status"] == "unavailable"
    assert receipt["coverage"] == "direct_ledger_only"
    assert receipt["model_calls"] == 1
    assert receipt["input_tokens"] == 7 and receipt["output_tokens"] == 4
    assert receipt["host_managed_calls"] == int(kind == "host-managed")
    assert receipt["unknown_external_cost_calls"] == int(kind == "unknown")


def test_preview_cost_receipt_records_verified_local_ledger_zero():
    tracker = CostTracker()
    tracker.entries.append(
        TokenUsage(prompt_tokens=7, completion_tokens=4, model="fixture", provider_type="local")
    )
    receipt = papers_cmd._preview_cost_receipt(tracker)
    assert receipt["cost_usd"] == receipt["direct_recorded_cost_usd"] == 0.0
    assert receipt["external_cost_status"] == "no_gap_recorded"
    assert receipt["model_calls"] == 1


def test_preview_without_safe_storage_refuses_before_search(paper_config, monkeypatch):
    monkeypatch.setattr(shortlist_io, "_SAFE_PUBLISH", False)
    monkeypatch.setattr(shortlist_io, "_SAFE_WINDOWS", False)
    monkeypatch.setattr(
        papers_cmd, "search_arxiv_papers", lambda *a, **k: pytest.fail("must not search")
    )
    result = _invoke_papers("--preview")
    assert result.exit_code != 0
    assert "Safe shortlist descriptor/no-replace I/O is unavailable" in result.output


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_preview_with_unsafe_ancestor_refuses_before_search(paper_config, monkeypatch, tmp_path):
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    topic = paper_config.topic_dir("research")
    topic.mkdir(parents=True, exist_ok=True)
    (topic / ".distill").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(
        papers_cmd, "search_arxiv_papers", lambda *a, **k: pytest.fail("must not search")
    )
    result = _invoke_papers("--preview")
    assert result.exit_code != 0
    assert "ancestor must be a real directory" in result.output
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_preview_refuses_library_replacement_during_search(paper_config, monkeypatch):
    library = paper_config.library_dir
    library.mkdir(parents=True, exist_ok=True)
    record = _paper("2607.00001v1", title="Reviewed Paper")

    def search_then_replace(query, *, limit, sort):
        library.rename(library.with_name("prior-library"))
        library.mkdir()
        return [record]

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search_then_replace)
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "papers",
            "quality",
            "--topic",
            "quality",
            "--limit",
            "1",
            "--no-expand",
            "--no-rerank",
            "--preview",
        ],
    )
    assert result.exit_code != 0
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "error"
    assert "root changed after preview preflight" in envelope["error"]
    assert envelope["data"]["preview_actual"]["cost_usd"] == 0.0
    assert envelope["data"]["preview_actual"]["ledger_status"] == "held"
    assert not (library / ".distill" / "cost_log.jsonl").exists()
    assert not (library / ".distill" / "last-paper-shortlist.json").exists()
    assert not (library / "topics" / "quality" / ".distill" / "shortlists").exists()


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
@pytest.mark.parametrize("search_outcome", ["exception", "empty"])
def test_failed_preview_never_redirects_summary_or_cost_log_after_root_swap(
    paper_config, monkeypatch, search_outcome
):
    library = paper_config.library_dir
    library.mkdir(parents=True, exist_ok=True)

    def fake_expand(query, *, config, tracker, expand):
        tracker.record(TokenUsage(model="fixture", provider_type="cloud", billed_cost_usd=0.04))
        return [query]

    def search_then_replace(query, *, limit, sort):
        library.rename(library.with_name("prior-library"))
        library.mkdir()
        if search_outcome == "exception":
            raise RuntimeError("fixture failure")
        return []

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", fake_expand)
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search_then_replace)
    monkeypatch.setattr(
        papers_cmd, "display_summary", lambda *a, **k: pytest.fail("preview path writer")
    )
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "--cost-mode",
            "paid-ok",
            "papers",
            "quality",
            "--topic",
            "quality",
            "--limit",
            "1",
            "--preview",
        ],
    )
    assert result.exit_code != 0
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "error"
    assert envelope["data"]["preview_actual"]["direct_recorded_cost_usd"] == 0.04
    assert envelope["data"]["preview_actual"]["ledger_status"] == "held"
    assert list(library.iterdir()) == []


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
def test_saved_preview_never_redirects_summary_or_cost_log_after_root_swap(
    paper_config, monkeypatch
):
    library = paper_config.library_dir
    library.mkdir(parents=True, exist_ok=True)
    record = _paper("2607.00001v1", title="Reviewed Paper")
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda query, *, limit, sort: [record])
    monkeypatch.setattr(
        papers_cmd,
        "rerank_papers",
        lambda query, candidates, config, *, tracker, top_n, use_llm: [_ranked(record)],
    )
    monkeypatch.setattr(papers_cmd, "_display_ranked_papers", lambda ranked, *, title: None)
    monkeypatch.setattr(
        papers_cmd, "display_summary", lambda *a, **k: pytest.fail("preview path writer")
    )

    def replace_after_save(router_config, *, concepts_flag):
        library.rename(library.with_name("prior-library"))
        library.mkdir()
        return False, []

    monkeypatch.setattr(papers_cmd, "_paper_route_preflight", replace_after_save)
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "papers",
            "quality",
            "--topic",
            "quality",
            "--limit",
            "1",
            "--no-expand",
            "--no-rerank",
            "--preview",
        ],
    )
    assert result.exit_code != 0
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "error"
    assert envelope["data"]["preview_actual"]["ledger_status"] == "held"
    assert "replay_argv" not in envelope["data"]
    assert list(library.iterdir()) == []
    prior = library.with_name("prior-library") / "topics" / "quality" / ".distill" / "shortlists"
    assert (prior / (envelope["data"]["shortlist_id"] + ".json")).is_file()


@pytest.mark.parametrize("width", [24, 120])
def test_human_replay_command_is_one_copyable_line(paper_config, monkeypatch, capsys, width):
    import shlex

    monkeypatch.setattr(papers_cmd.console, "_width", width)
    monkeypatch.setattr(papers_cmd.console, "stderr", False)
    monkeypatch.setattr(papers_cmd.console, "quiet", False)
    argv = [
        "distill",
        "--cost-mode",
        "no-metered",
        "papers",
        "--from-shortlist",
        "a" * 64,
        "--topic",
        "tkg",
    ]
    papers_cmd._print_replay_command(argv)
    assert capsys.readouterr().out.splitlines() == [shlex.join(argv)]


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
@pytest.mark.parametrize("width", [24, 120])
def test_empty_replay_refusal_is_clear_at_narrow_or_wide_terminal(paper_config, monkeypatch, width):
    monkeypatch.setattr(papers_cmd.console, "_width", width)
    saved = shortlist_io.save_paper_shortlist(
        paper_config,
        topic="tkg",
        query="q",
        expansion_queries=[],
        model="local",
        ranked=[_ranked(_paper("2607.00001v1"))],
        cost_mode="auto",
    )
    result = runner.invoke(
        cli.app,
        [
            "--cost-mode",
            "auto",
            "papers",
            "--from-shortlist",
            saved.id,
            "--topic",
            "tkg",
            "--limit",
            "0",
        ],
    )
    assert result.exit_code == 1
    assert "Saved shortlist is empty at this limit" in result.output.splitlines()


@pytest.mark.skipif(not shortlist_io._SAFE_PUBLISH, reason="Safe shortlist storage unavailable")
@pytest.mark.parametrize("stage", ["expand", "rank"])
@pytest.mark.parametrize("replace_root", [False, True])
def test_preview_actual_budget_crossing_uses_admitted_ledger_once(
    paper_config,
    monkeypatch,
    stage,
    replace_root,
):
    library = paper_config.library_dir
    library.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(DistillConfig, "workflow_budget_usd", lambda self, command: 0.01)
    record = _paper()
    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", lambda *a, **k: [record])
    monkeypatch.setattr(
        papers_cmd, "display_summary", lambda *a, **k: pytest.fail("preview path writer")
    )

    def exceed(tracker):
        if replace_root:
            library.rename(library.with_name("prior-library"))
            library.mkdir()
        tracker.record(TokenUsage(model="fixture", provider_type="cloud", billed_cost_usd=0.04))
        pytest.fail("post-record budget guard did not stop")

    def expand(query, *, config, tracker, expand):
        if stage == "expand":
            exceed(tracker)
        return [query]

    def rank(query, candidates, config, *, tracker, top_n, use_llm):
        assert stage == "rank"
        exceed(tracker)

    monkeypatch.setattr(papers_cmd, "_expand_paper_queries", expand)
    monkeypatch.setattr(papers_cmd, "rerank_papers", rank)
    result = runner.invoke(
        cli.app,
        [
            "--json",
            "--cost-mode",
            "paid-ok",
            "papers",
            "quality",
            "--topic",
            "quality",
            "--limit",
            "1",
            "--preview",
        ],
    )
    assert result.exit_code == 6
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "error"
    actual = envelope["data"]["preview_actual"]
    assert actual["direct_recorded_cost_usd"] == 0.04
    assert actual["ledger_status"] == ("held" if replace_root else "persisted")
    assert envelope["data"]["shortlist_id"] is None
    assert "replay_argv" not in envelope["data"]
    if replace_root:
        assert list(library.iterdir()) == []
        assert not (library.with_name("prior-library") / ".distill" / "cost_log.jsonl").exists()
    else:
        ledger = library / ".distill" / "cost_log.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines()]
        assert len(rows) == 1
        assert rows[0]["command"] == "papers_preview"
        assert rows[0]["actual_cost"] == 0.04
        assert rows[0]["metadata"]["terminal"] == "budget_exceeded"


def test_preview_generic_ops_do_not_create_root_before_or_during_search(paper_config, monkeypatch):
    from distill.commands import root
    from distill.llm._call_telemetry import emit_telemetry
    from distill.llm.router import RouterConfig
    from distill.llm.run_context import generic_ops_suppressed, run_scope

    monkeypatch.setattr(root, "get_config", lambda: paper_config)
    ops_dir = paper_config.library_dir / ".distill"
    monkeypatch.setenv("DISTILL_OPS_DIR", str(ops_dir))
    monkeypatch.setenv("DISTILL_RERANK_PROVIDER", "xai")

    def search(*args, **kwargs):
        assert generic_ops_suppressed()
        assert not paper_config.library_dir.exists()
        config = RouterConfig()
        assert config.ops_dir == str(ops_dir)
        emit_telemetry(
            ops_dir=config.ops_dir,
            model="fixture",
            workload_tag="rerank",
            input_tokens=1,
            output_tokens=1,
            elapsed_seconds=0.01,
            outcome="success",
            error_type="",
            call_type="fixture",
            run_id="fixture",
            provider_type="local",
            provider_name="fixture",
            tokens_per_second=1.0,
            usage_source="fixture",
        )
        assert not paper_config.library_dir.exists()
        return []

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search)
    with run_scope(invocation_type="cli", command="papers", ops_dir=ops_dir):
        result = _invoke_papers("--preview", "--no-rerank")
    assert result.exit_code != 0, result.output  # intentionally no candidates
    assert not generic_ops_suppressed()
    assert not paper_config.library_dir.exists()


def test_nonpreview_papers_retains_ordinary_root_logging(paper_config, monkeypatch):
    from distill.commands import root
    from distill.llm.run_context import generic_ops_suppressed

    monkeypatch.setattr(root, "get_config", lambda: paper_config)

    def search(*args, **kwargs):
        assert not generic_ops_suppressed()
        assert (paper_config.library_dir / ".distill" / "distill.log").is_file()
        return []

    monkeypatch.setattr(papers_cmd, "search_arxiv_papers", search)
    result = _invoke_papers("--no-rerank")
    assert result.exit_code != 0
    assert (paper_config.library_dir / ".distill" / "distill.log").is_file()


def test_agent_preview_holds_before_search_or_provider_calls(paper_config, monkeypatch):
    from distill.commands import root

    monkeypatch.setattr(root, "get_config", lambda: paper_config)
    monkeypatch.setenv("DISTILL_RERANK_PROVIDER", "agent")
    monkeypatch.setattr(
        papers_cmd, "search_arxiv_papers", lambda *a, **k: pytest.fail("must not search")
    )
    monkeypatch.setattr(
        papers_cmd, "_expand_paper_queries", lambda *a, **k: pytest.fail("must not expand")
    )
    result = _invoke_papers("--preview")
    assert result.exit_code != 0
    assert "Filesystem-backed agent preview is held" in result.output
    assert not paper_config.library_dir.exists()


@pytest.mark.skipif(not shortlist_io._SAFE_WINDOWS, reason="Native Windows owner fixture")
def test_wrong_owner_preview_refuses_before_scan_or_root_logging(paper_config, monkeypatch):
    from distill.commands import root
    from distill.llm.run_context import run_scope

    monkeypatch.setattr(root, "get_config", lambda: paper_config)
    paper_config.library_dir.mkdir()
    # The host's ordinary default owner may be the current user's SID. Require
    # a real mismatched owner before claiming this specific negative is tested.
    try:
        shortlist_io.preflight_shortlist_storage(paper_config, "research")
    except shortlist_io.PaperShortlistError as exc:
        if "owner differs from current user" not in str(exc):
            pytest.skip(f"Default-owner negative unavailable: {exc}")
    else:
        pytest.skip("Ordinary generated directory has an admitted owner")
    monkeypatch.setattr(
        papers_cmd, "search_arxiv_papers", lambda *a, **k: pytest.fail("must not search")
    )
    monkeypatch.setattr(
        papers_cmd, "_expand_paper_queries", lambda *a, **k: pytest.fail("must not expand")
    )
    before = list(paper_config.library_dir.rglob("*"))
    with run_scope(
        invocation_type="cli", command="papers", ops_dir=paper_config.library_dir / ".distill"
    ):
        result = _invoke_papers("--preview")
    assert result.exit_code != 0
    assert "owner differs from current user" in result.output
    assert "new, nonexistent library directory" in " ".join(result.output.split())
    assert list(paper_config.library_dir.rglob("*")) == before == []
