"""Tests for CLI ``distill ask`` query and leaf-section receipt lines."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from distill.cli import app
from distill.config import DistillConfig
from distill.pipeline.ask import AskResult


def test_ask_cmd_prints_queries_and_sections_receipts(tmp_path: Path):
    lib = tmp_path / "library"
    ans_path = lib / "topics" / "t" / "answers" / "q_ask_Answer.md"
    ans_path.parent.mkdir(parents=True)
    ans_path.write_text("# Q\n\nBody.\n", encoding="utf-8")
    cfg = DistillConfig(xai_api_key="test", distill_output_dir=lib)
    fake_result = AskResult(
        question="Q?",
        answer_path=ans_path,
        answer_text="Answer body.",
        sources=["p1_Paper", "s1_Synthesis"],
        queries_used=["Q?", "alt lexical variant"],
        citation_sections={"p1_Paper": "6 Methods", "s1_Synthesis": "full artifact"},
    )
    runner = CliRunner()
    with (
        patch("distill.commands.ask.get_config", return_value=cfg),
        patch("distill.commands.ask._require_model"),
        patch("distill.commands.ask.ask_corpus", return_value=fake_result),
        patch("distill.commands.ask.save_run_log"),
    ):
        res = runner.invoke(app, ["ask", "Q?", "--topic", "t", "--query", "alt lexical variant"])

    assert res.exit_code == 0, res.output
    assert "2 fused via RRF" in res.output
    assert "p1_Paper: 6 Methods" in res.output
    assert "full artifact" not in res.output
