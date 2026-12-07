"""Branch coverage tests for distill.commands.discover."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from distill import _cli_impl, cli
from distill.commands import discover as _discover
from distill.config import DistillConfig
from distill.ingestors.papers.arxiv import PaperRecord
from distill.library.intent import load_intent
from distill.pipeline.costs import BudgetExceededError
from distill.pipeline.discovery import RankedDiscoverItem
from distill.pipeline.goals import load_topic_goals
from distill.pipeline.preview_cache import preview_cache_dir, save_preview

runner = CliRunner()


@pytest.fixture
def mock_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DistillConfig:
    config = DistillConfig(xai_api_key="test-key", distill_output_dir=tmp_path / "library")
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setattr(_cli_impl, "get_config", lambda: config)
    monkeypatch.setattr(_discover, "get_config", lambda: config)
    return config


def _ranked_paper(
    paper_id: str = "2601.00010", score: float = 0.85
) -> tuple[PaperRecord, RankedDiscoverItem]:
    paper = PaperRecord(paper_id=paper_id, title="Paper Title", abstract="Abstract")
    item = RankedDiscoverItem(
        kind="paper",
        identifier=paper.paper_id,
        title=paper.title,
        subtitle="Author",
        date="2026-01-01",
        final_score=score,
        goal_fit=score,
        depth_score=score,
        complementarity_score=score,
        rationale="relevant",
        paper=paper,
    )
    return paper, item


def test_ramp_up_source_youtube_routes_to_learning_command(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_learning(target: str, **kwargs: Any) -> None:
        captured["target"] = target
        captured.update(kwargs)

    monkeypatch.setattr(_discover, "_run_learning_command", fake_learning)

    result = runner.invoke(
        cli.app,
        ["ramp-up", "agentic workflows", "--source", "youtube", "--topic", "agents"],
    )

    assert result.exit_code == 0, result.output
    assert captured["target"] == "agentic workflows"
    assert captured["topic"] == "agents"


def test_ramp_up_source_website_url_routes_to_site_cmd(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_site_cmd(**kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(_discover, "site_cmd", fake_site_cmd)

    result = runner.invoke(
        cli.app,
        ["ramp-up", "https://example.com/docs", "--source", "website", "--topic", "docs"],
    )

    assert result.exit_code == 0, result.output
    assert captured["url"] == "https://example.com/docs"
    assert captured["topic"] == "docs"


def test_ramp_up_source_website_file_routes_to_site_batch(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text("https://example.com/guide\n", encoding="utf-8")
    captured: dict[str, Any] = {}

    def fake_invoke(fn: Any, **kwargs: Any) -> None:
        captured["fn"] = fn
        captured.update(kwargs)

    monkeypatch.setattr(_discover, "_invoke_command", fake_invoke)

    result = runner.invoke(
        cli.app,
        ["ramp-up", str(seed_file), "--source", "website", "--topic", "web"],
    )

    assert result.exit_code == 0, result.output
    assert captured["fn"] is _discover.site_batch_cmd
    assert captured["path"] == seed_file


def test_ramp_up_rejects_unknown_source(mock_config: DistillConfig) -> None:
    result = runner.invoke(
        cli.app,
        ["ramp-up", "anything", "--source", "invalid"],
        env={"NO_COLOR": "1", "COLUMNS": "200"},
    )

    assert result.exit_code == 2
    plain = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).replace("\u2502", " ").split())
    assert "--source must be auto, youtube, website, or paper" in plain


def test_ramp_up_source_paper_arxiv_id_routes_to_paper_command(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from distill.commands import papers as _papers

    captured: dict[str, Any] = {}

    def fake_paper(*, target: str, topic: str) -> None:
        captured["target"] = target
        captured["topic"] = topic

    monkeypatch.setattr(_papers, "paper", fake_paper)

    result = runner.invoke(
        cli.app,
        ["ramp-up", "2401.12345", "--source", "paper", "--topic", "arxiv-topic"],
    )

    assert result.exit_code == 0, result.output
    assert captured == {"target": "2401.12345", "topic": "arxiv-topic"}


def test_site_cmd_records_corpus_synthesis_and_runs_report(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    report_calls: list[dict[str, Any]] = []
    corpus_path = tmp_path / "corpus.md"
    corpus_path.write_text("# Corpus\n", encoding="utf-8")

    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "estimate_site_batch_plan_cost", lambda *a, **k: 0.0)
    monkeypatch.setattr(_discover, "_process_site_seed", lambda *a, **k: None)
    monkeypatch.setattr(_discover, "synthesize_site_topic", lambda *a, **k: None)
    monkeypatch.setattr(_discover, "synthesize_corpus", lambda *a, **k: "synthesized")
    monkeypatch.setattr(_discover, "find_artifact", lambda *a, **k: corpus_path)
    monkeypatch.setattr(
        _discover,
        "_run_scope_report",
        lambda topic, config, tracker, **kwargs: report_calls.append({"topic": topic, **kwargs}),
    )

    result = runner.invoke(cli.app, ["site", "https://example.com", "--topic", "web", "--report"])

    assert result.exit_code == 0, result.output
    assert len(report_calls) == 1
    assert report_calls[0]["topic"] == "web"
    assert report_calls[0]["scope"] == "topic"


def test_site_cmd_reraises_budget_exceeded_during_synthesis(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "estimate_site_batch_plan_cost", lambda *a, **k: 0.0)
    monkeypatch.setattr(_discover, "_process_site_seed", lambda *a, **k: None)
    monkeypatch.setattr(
        _discover,
        "synthesize_site_topic",
        lambda *a, **k: (_ for _ in ()).throw(BudgetExceededError(1.25, 1.0)),
    )

    result = runner.invoke(cli.app, ["site", "https://example.com", "--topic", "web"])

    assert result.exit_code != 0
    assert isinstance(result.exception, BudgetExceededError)


def test_site_cmd_records_unexpected_synthesis_error_and_exits_one(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "estimate_site_batch_plan_cost", lambda *a, **k: 0.0)
    monkeypatch.setattr(_discover, "_process_site_seed", lambda *a, **k: None)
    monkeypatch.setattr(
        _discover,
        "synthesize_site_topic",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthesis exploded")),
    )

    result = runner.invoke(cli.app, ["site", "https://example.com", "--topic", "web"])

    assert result.exit_code == 1
    assert "synthesis exploded" in result.output


def test_site_batch_rejects_report_with_scrape_only(
    mock_config: DistillConfig,
    tmp_path: Path,
) -> None:
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text("https://example.com\n", encoding="utf-8")

    result = runner.invoke(cli.app, ["site-batch", str(seed_file), "--report", "--scrape-only"])

    assert result.exit_code == 2
    assert "--report cannot be used with --scrape-only" in result.output


def test_site_batch_scrape_only_skips_model_and_syntheses(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text("https://example.com\n", encoding="utf-8")
    require_model = MagicMock()
    syntheses = MagicMock()

    monkeypatch.setattr(_discover, "_require_model", require_model)
    monkeypatch.setattr(_discover, "process_site_batch_seed", lambda *a, **k: None)
    monkeypatch.setattr(_discover, "run_site_batch_syntheses", syntheses)

    result = runner.invoke(
        cli.app,
        ["site-batch", str(seed_file), "--topic", "web", "--scrape-only"],
    )

    assert result.exit_code == 0, result.output
    require_model.assert_not_called()
    syntheses.assert_not_called()


def test_site_batch_runs_concepts_and_report_when_enabled(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text("https://example.com\n", encoding="utf-8")
    concepts_calls: list[str] = []
    report_calls: list[str] = []

    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "estimate_site_batch_plan_cost", lambda *a, **k: 0.0)
    monkeypatch.setattr(_discover, "process_site_batch_seed", lambda *a, **k: None)
    monkeypatch.setattr(_discover, "run_site_batch_syntheses", lambda *a, **k: None)
    monkeypatch.setattr(
        _discover,
        "_run_concepts_after_ingest",
        lambda topic, **kwargs: concepts_calls.append(topic),
    )
    monkeypatch.setattr(
        _discover,
        "_run_scope_report",
        lambda topic, *args, **kwargs: report_calls.append(topic),
    )

    result = runner.invoke(
        cli.app,
        ["site-batch", str(seed_file), "--topic", "web", "--concepts", "--report"],
    )

    assert result.exit_code == 0, result.output
    assert concepts_calls == ["web"]
    assert report_calls == ["web"]


def test_discover_from_preview_with_empty_goal_skips_goal_line_and_intent(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, ranked = _ranked_paper()
    snap = save_preview(
        preview_cache_dir(mock_config.library_dir),
        goal="",
        model="",
        rigor="balanced",
        items=[ranked],
        estimate={"expected": 0.01, "low": 0.01, "high": 0.02, "calibrated": False},
        now_iso="2026-06-01T00:00:00",
    )
    ingested: dict[str, Any] = {}
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "_discover_ingest_set", lambda **kwargs: ingested.update(kwargs))

    result = runner.invoke(
        cli.app,
        ["discover", "--from-preview", snap.id, "--topic", "empty-goal", "--yes"],
    )

    assert result.exit_code == 0, result.output
    assert "Goal:" not in result.output
    assert load_intent(mock_config.topic_dir("empty-goal")) is None
    assert ingested["topic_name"] == "empty-goal"


def test_discover_from_gaps_synthesizes_goal_without_saving_topic_watch(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from distill.pipeline import gaps as _gaps

    paper, ranked = _ranked_paper()
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(
        _gaps,
        "topic_gap_summary",
        lambda config, topic: {
            "topic": topic,
            "gaps": ["No papers ingested yet", "Missing benchmark comparisons"],
        },
    )
    monkeypatch.setattr(
        _gaps,
        "gap_discovery_goal",
        lambda summary: "Find papers covering benchmark comparisons for the topic",
    )
    monkeypatch.setattr(_discover, "_discover_generate_queries", lambda *a, **k: (["q1"], []))
    monkeypatch.setattr(_discover, "search_arxiv_multi", lambda *a, **k: [paper])
    monkeypatch.setattr(_discover, "_discover_rerank", lambda *a, **k: [ranked])
    monkeypatch.setattr(_discover, "_discover_ingest_set", lambda **kwargs: None)

    result = runner.invoke(
        cli.app,
        ["discover", "--from-gaps", "--topic", "gap-topic", "--yes"],
    )

    assert result.exit_code == 0, result.output
    assert "Gap-driven discovery for 'gap-topic'" in result.output
    assert "No papers ingested yet" in result.output
    assert "Missing benchmark comparisons" in result.output
    intent = load_intent(mock_config.topic_dir("gap-topic"))
    assert intent is not None
    assert "benchmark comparisons" in intent.goal
    assert "gap-topic" not in load_topic_goals(mock_config.library_dir)


def test_discover_preview_unquotable_topic_warns_instead_of_emitting_replay_cmd(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper, ranked = _ranked_paper()
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "_discover_generate_queries", lambda *a, **k: (["q1"], []))
    monkeypatch.setattr(_discover, "search_arxiv_multi", lambda *a, **k: [paper])
    monkeypatch.setattr(_discover, "_discover_rerank", lambda *a, **k: [ranked])

    result = runner.invoke(
        cli.app,
        ["discover", "learn things", "--topic", "my@topic", "--preview"],
    )

    assert result.exit_code == 0, result.output
    assert "No paste-ready replay command was emitted" in result.output


def test_discover_preview_without_replay_command_prints_compact_line(
    mock_config: DistillConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper, ranked = _ranked_paper()
    monkeypatch.setattr(_discover, "_require_model", lambda: None)
    monkeypatch.setattr(_discover, "_discover_generate_queries", lambda *a, **k: (["q1"], []))
    monkeypatch.setattr(_discover, "search_arxiv_multi", lambda *a, **k: [paper])
    monkeypatch.setattr(_discover, "_discover_rerank", lambda *a, **k: [ranked])

    result = runner.invoke(
        cli.app,
        [
            "discover",
            "learn things",
            "--topic",
            "compact-topic",
            "--preview",
            "--no-emit-replay-command",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Previewed set saved as" in result.output
    assert "Ingest exactly this set with:" not in result.output
