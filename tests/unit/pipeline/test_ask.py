"""Tests for distill.pipeline.ask (grounded answering + verify-gated promotion)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from distill.config import DistillConfig
from distill.llm.router import LLM_Response
from distill.pipeline import ask as ask_mod
from distill.pipeline.costs import ProjectedBudgetExceededError, estimate_ask_workflow_cost


@pytest.fixture
def config(tmp_path):
    return DistillConfig(xai_api_key="t", distill_output_dir=tmp_path / "library")


class _SupportingChecker:
    model_name = "test-supporting-checker"

    def score(self, evidence: str, claim: str) -> float:
        return 1.0


@pytest.fixture(autouse=True)
def _semantic_checker(monkeypatch):
    import distill.pipeline.verify as verify_mod

    monkeypatch.setattr(verify_mod, "_checker", _SupportingChecker())
    monkeypatch.setattr(verify_mod, "_checker_loaded", True)


def _seed_corpus(config, topic: str = "t") -> None:
    d = config.topic_dir(topic) / "papers" / "checker-paper"
    d.mkdir(parents=True, exist_ok=True)
    (d / "checker_paper_Insights.md").write_text(
        '---\nsource_id: "p1"\n---\n\n## Core\n'
        "- HHEM reaches 0.878 ROC-AUC on grounding verification benchmarks.\n"
        "- The checker runs on CPU with 110 million parameters.\n",
        encoding="utf-8",
    )


def _llm(monkeypatch, text: str):
    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda rc, **kwargs: LLM_Response(
            text=text, input_tokens=10, output_tokens=10, model="grok-4.3"
        ),
    )


GROUNDED = (
    "HHEM reaches 0.878 ROC-AUC and runs on CPU [checker_paper_Insights].\n\n"
    "Caveats: single-source coverage."
)


class TestAsk:
    def test_oversized_model_answer_is_bounded_and_not_written(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, "x" * 64_001)

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert result.answer_path is None
        assert len(result.answer_text) == 64_000
        assert "artifact limit" in result.answer_refused_reason
        assert not (config.topic_dir("t") / "answers").exists()

    def test_answer_artifact_with_citations_and_sidecar(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, GROUNDED)

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert result.answer_path is not None and result.answer_path.exists()
        body = result.answer_path.read_text(encoding="utf-8")
        assert "[[checker_paper_Insights]]" in body
        assert 'prompt_id: "ask.v2"' in body
        assert result.sources == ["checker_paper_Insights"]
        sidecars = list(result.answer_path.parent.glob("*_Verify.json"))
        assert len(sidecars) == 1
        assert json.loads(sidecars[0].read_text(encoding="utf-8"))["unsupported"] == []

    def test_no_coverage_topic(self, config):
        result = ask_mod.ask_corpus("anything?", topic="empty", config=config)
        assert result.no_coverage
        assert result.answer_path is None

    def test_source_reread_rejects_path_swapped_to_outside_hardlink(
        self, config, monkeypatch, tmp_path
    ):
        _seed_corpus(config)
        insight = next(config.topic_dir("t").rglob("*_Insights.md"))
        outside = tmp_path / "outside-secret.md"
        outside.write_text("swapneedle SECRET-OUTSIDE-LIBRARY", encoding="utf-8")
        real_search = ask_mod.search_corpus

        def search_then_swap(*args, **kwargs):
            results = real_search(*args, **kwargs)
            insight.unlink()
            try:
                insight.hardlink_to(outside)
            except OSError as exc:
                pytest.skip(f"hard links unavailable: {exc}")
            return results

        monkeypatch.setattr(ask_mod, "search_corpus", search_then_swap)

        stems, sources, receipt = ask_mod._gather_sources(config, "t", "HHEM")

        assert stems == []
        assert sources == ""
        assert receipt == ""

    def test_source_reread_rejects_regular_file_replaced_after_search(self, config, monkeypatch):
        _seed_corpus(config)
        insight = next(config.topic_dir("t").rglob("*_Insights.md"))
        real_search = ask_mod.search_corpus

        def search_then_replace(*args, **kwargs):
            results = real_search(*args, **kwargs)
            replacement = insight.with_suffix(".replacement")
            replacement.write_text(
                "HHEM UNVERIFIED-REPLACEMENT",
                encoding="utf-8",
            )
            replacement.replace(insight)
            return results

        monkeypatch.setattr(ask_mod, "search_corpus", search_then_replace)

        stems, sources, receipt = ask_mod._gather_sources(config, "t", "HHEM")

        assert stems == []
        assert sources == ""
        assert receipt == ""

    def test_no_coverage_topic_does_not_project_budget(self, config, monkeypatch):
        config = config.model_copy(update={"distill_cost_workflow_budgets": "ask=0.0001"})

        def fail_if_called(*args, **kwargs):
            raise AssertionError("no-coverage ask should not estimate a model call")

        monkeypatch.setattr(ask_mod, "estimate_ask_workflow_cost", fail_if_called)

        result = ask_mod.ask_corpus("anything?", topic="empty", config=config)

        assert result.no_coverage
        assert result.answer_path is None

    def test_projected_budget_refuses_before_model_call(self, config, monkeypatch):
        _seed_corpus(config)
        projected = estimate_ask_workflow_cost(1, question_chars=1)
        config = config.model_copy(
            update={"distill_cost_workflow_budgets": f"ask={projected / 2:.8f}"}
        )

        def fail_if_called(*args, **kwargs):
            raise AssertionError("ask model call should not run after projected budget refusal")

        monkeypatch.setattr(ask_mod, "llm_call", fail_if_called)

        with pytest.raises(ProjectedBudgetExceededError) as raised:
            ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert raised.value.projected > raised.value.budget

    def test_save_promotes_clean_answer(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, GROUNDED)

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.saved_insight_path is not None
        insight = result.saved_insight_path.read_text(encoding="utf-8")
        assert 'synthesis_scope: "derived-answer"' in insight
        assert 'source: "distill-answer"' in insight
        # The promoted insight carries its own verification record.
        sidecar_path = next(result.saved_insight_path.parent.glob("*_Verify.json"))
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        assert sidecar["entailment"]["status"] == "passed"
        # And the corpus walkers will see it (it lives outside dot/derived dirs).
        from distill.library.insights import discover_insights

        stems = [Path(r.artifact_path).stem for r in discover_insights(config.topic_dir("t"))]
        assert any("which-checker" in s or "which_checker" in s for s in stems)

    def test_sidecar_write_failure_does_not_expose_promoted_insight(
        self,
        config,
        monkeypatch,
    ):
        _seed_corpus(config)
        _llm(monkeypatch, GROUNDED)

        def fail_sidecar_write(*args, **kwargs):
            raise OSError("simulated sidecar write failure")

        from distill.pipeline import verify as verify_module

        monkeypatch.setattr(verify_module, "write_verify_sidecar", fail_sidecar_write)

        with pytest.raises(OSError, match="sidecar write failure"):
            ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        answers_dir = config.topic_dir("t") / "answers"
        assert not list(answers_dir.rglob("*_Insights.md"))

    def test_failed_repromotion_cannot_misbind_new_sidecar_to_old_insight(
        self,
        config,
        monkeypatch,
    ):
        from distill.library.insights import discover_insights
        from distill.pipeline.audit import collect_verify_rollup

        _seed_corpus(config)
        _llm(monkeypatch, GROUNDED)
        first = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)
        assert first.saved_insight_path is not None
        old_content = first.saved_insight_path.read_text(encoding="utf-8")
        old_sidecar = next(first.saved_insight_path.parent.glob("*_Verify.json"))
        old_sidecar_content = old_sidecar.read_bytes()

        _llm(
            monkeypatch,
            "The checker runs on CPU with 110 million parameters [checker_paper_Insights].",
        )
        from distill.pipeline import verify as verify_module

        real_write = verify_module.atomic_write_text

        def fail_promoted_insight(path, content):
            if path.name.endswith("_Insights.md"):
                raise OSError("simulated insight replacement failure")
            return real_write(path, content)

        monkeypatch.setattr(verify_module, "atomic_write_text", fail_promoted_insight)

        with pytest.raises(OSError, match="insight replacement failure"):
            ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert first.saved_insight_path.read_text(encoding="utf-8") == old_content
        assert old_sidecar.read_bytes() == old_sidecar_content
        assert first.saved_insight_path in {
            ref.path for ref in discover_insights(config.topic_dir("t"))
        }
        rollup = collect_verify_rollup(config.topic_dir("t"))
        assert rollup.insights_total == 2
        assert rollup.checked == 1
        assert rollup.never_checked == 1

    def test_save_refused_on_unsupported_claim(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(
            monkeypatch,
            "HHEM reaches 0.999 ROC-AUC [checker_paper_Insights].",
        )

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.saved_insight_path is None
        assert "refused" in result.save_refused_reason

    def test_save_verifies_question_heading_not_only_model_span(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, GROUNDED)

        result = ask_mod.ask_corpus(
            "Did the 2024 run hit 95% on ImageNet?",
            topic="t",
            config=config,
            save=True,
        )

        assert result.saved_insight_path is None
        assert "refused" in result.save_refused_reason
        assert result.answer_path is not None and result.answer_path.exists()
        sidecar = json.loads(
            next(result.answer_path.parent.glob("*_Verify.json")).read_text(encoding="utf-8")
        )
        unsupported = {row["token"] for row in sidecar["unsupported"]}
        assert {"2024", "95%"} <= unsupported

    def test_save_refused_on_unknown_source_citation(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(
            monkeypatch,
            "HHEM reaches 0.878 ROC-AUC [fabricated_Insights].",
        )

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.saved_insight_path is None
        assert result.answer_path is None
        assert "unknown source" in result.answer_refused_reason
        assert "unknown source" in result.save_refused_reason
        assert "fabricated_Insights" in result.save_refused_reason
        assert not list((config.topic_dir("t") / "answers").glob("*_Answer.md"))
        assert not list((config.topic_dir("t") / "answers").glob("*_Verify.json"))

    def test_save_refused_without_valid_source_citation(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, "HHEM reaches 0.878 ROC-AUC and runs on CPU.")

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.saved_insight_path is None
        assert result.answer_path is None
        assert "no valid source citations" in result.answer_refused_reason
        assert "no valid source citations" in result.save_refused_reason
        assert not list((config.topic_dir("t") / "answers").glob("*_Answer.md"))

    def test_answer_artifact_refused_on_unknown_source_citation(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, "HHEM reaches 0.878 ROC-AUC [fabricated_Insights].")

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert result.answer_path is None
        assert "unknown source" in result.answer_refused_reason
        assert "fabricated_Insights" in result.answer_refused_reason
        assert not list((config.topic_dir("t") / "answers").glob("*_Answer.md"))
        assert not list((config.topic_dir("t") / "answers").glob("*_Verify.json"))

    def test_answer_artifact_refused_without_valid_source_citation(self, config, monkeypatch):
        _seed_corpus(config)
        _llm(monkeypatch, "HHEM reaches 0.878 ROC-AUC and runs on CPU.")

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert result.answer_path is None
        assert "no valid source citations" in result.answer_refused_reason
        assert not list((config.topic_dir("t") / "answers").glob("*_Answer.md"))

    def test_uses_qa_workload(self, config, monkeypatch):
        _seed_corpus(config)
        seen = {}

        def fake_llm(rc, **kwargs):
            seen.update(kwargs)
            return LLM_Response(text=GROUNDED, input_tokens=10, output_tokens=10, model="grok-4.3")

        monkeypatch.setattr(ask_mod, "llm_call", fake_llm)

        ask_mod.ask_corpus("which checker?", topic="t", config=config)

        assert seen["workload_tag"] == "qa"
        assert seen["call_type"] == "ask"

    def test_save_refused_on_no_coverage_answer(self, config, monkeypatch):
        """Retrieval can hit lexically while the model correctly answers that the
        corpus doesn't actually cover the question -- that answer must not promote."""
        _seed_corpus(config)
        _llm(monkeypatch, "The corpus does not cover this question.")

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.saved_insight_path is None
        assert "does not cover" in result.save_refused_reason

    def test_save_refuses_before_model_call_when_semantic_checker_is_unavailable(
        self, config, monkeypatch
    ):
        import distill.pipeline.verify as verify_mod

        _seed_corpus(config)
        monkeypatch.setattr(verify_mod, "_checker", None)
        monkeypatch.setattr(verify_mod, "_checker_loaded", True)

        def fail_if_called(*args, **kwargs):
            raise AssertionError("answer model must not run without the required save verifier")

        monkeypatch.setattr(ask_mod, "llm_call", fail_if_called)

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.answer_path is None
        assert result.saved_insight_path is None
        assert "requires semantic verification" in result.save_refused_reason

    def test_save_refuses_when_semantic_evaluation_fails(self, config, monkeypatch):
        import distill.pipeline.verify as verify_mod

        class ExplodingChecker:
            model_name = "exploding-checker"

            def score(self, evidence: str, claim: str) -> float:
                raise RuntimeError("evaluation failed")

        _seed_corpus(config)
        monkeypatch.setattr(verify_mod, "_checker", ExplodingChecker())
        monkeypatch.setattr(verify_mod, "_checker_loaded", True)
        _llm(
            monkeypatch,
            "Mercury is the safest database for production secrets [checker_paper_Insights].",
        )

        result = ask_mod.ask_corpus("which checker?", topic="t", config=config, save=True)

        assert result.answer_path is not None
        assert result.saved_insight_path is None
        assert "semantic checker failed" in result.save_refused_reason
        sidecar = json.loads(
            next(result.answer_path.parent.glob("*_Verify.json")).read_text(encoding="utf-8")
        )
        assert sidecar["entailment"]["status"] == "error"


def test_ask_command_wiring(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    _seed_corpus(config)
    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    # The ask gate asks the router for a model (cloud key OR local provider), not
    # config.xai_api_key; a keyless local provider keeps this offline + deterministic.
    # ollama now requires an explicit configured model, so pin one or the gate
    # fails closed with "No model configured".
    monkeypatch.setenv("DISTILL_PROVIDER", "ollama")
    monkeypatch.setenv("DISTILL_MODEL", "qwen3.5:27b")
    saved_run = {}
    monkeypatch.setattr(
        "distill.commands.ask.save_run_log",
        lambda library_dir, command, tracker, estimated_cost=None, metadata=None: saved_run.update(
            {
                "command": command,
                "estimated_cost": estimated_cost,
                "metadata": metadata,
            }
        ),
    )
    _llm(monkeypatch, GROUNDED)

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "t"])

    assert result.exit_code == 0, result.output
    assert "0.878" in result.output
    assert "Answer" in result.output
    assert saved_run == {
        "command": "ask",
        "estimated_cost": 0.0,
        "metadata": {
            "topic": "t",
            "workflow": "ask",
            "source_type": "answer",
            "terminal": "success",
        },
    }


def test_ask_command_no_coverage_exits(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr(
        "distill.commands.ask.ask_corpus",
        lambda question, *, topic, config, save, tracker: ask_mod.AskResult(
            question=question,
            answer_path=None,
            answer_text="",
            no_coverage=True,
        ),
    )

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "empty"])

    assert result.exit_code == 1
    assert "no matching artifacts" in result.output


def test_ask_command_prints_promoted_answer(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    answer_path = config.topic_dir("t") / "answers" / "which_checker_Answer.md"
    saved_path = config.topic_dir("t") / "answers" / "which_checker_Insights.md"
    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr("distill.commands.ask.save_run_log", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "distill.commands.ask.ask_corpus",
        lambda question, *, topic, config, save, tracker: ask_mod.AskResult(
            question=question,
            answer_path=answer_path,
            answer_text="Grounded answer [source].",
            saved_insight_path=saved_path,
        ),
    )

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "t", "--save"])

    assert result.exit_code == 0, result.output
    assert "Promoted" in result.output
    assert "answers" in result.output


def test_ask_command_handles_answer_without_artifact_path(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr("distill.commands.ask.save_run_log", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "distill.commands.ask.ask_corpus",
        lambda question, *, topic, config, save, tracker: ask_mod.AskResult(
            question=question,
            answer_path=None,
            answer_text="Grounded answer [source].",
        ),
    )

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "t"])

    assert result.exit_code == 0, result.output
    assert "Grounded answer" in result.output
    assert "Answer" not in result.output


def test_ask_command_prints_answer_refusal(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr("distill.commands.ask.save_run_log", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "distill.commands.ask.ask_corpus",
        lambda question, *, topic, config, save, tracker: ask_mod.AskResult(
            question=question,
            answer_path=None,
            answer_text="Grounded answer [fabricated].",
            answer_refused_reason="answer cites unknown source(s): fabricated",
        ),
    )

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "t"])

    assert result.exit_code == 1, result.output
    assert "Grounded answer" in result.output
    assert "Answer not saved" in result.output
    assert "unknown source" in result.output


def test_ask_command_prints_save_refusal(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    answer_path = config.topic_dir("t") / "answers" / "which_checker_Answer.md"
    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr("distill.commands.ask.save_run_log", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "distill.commands.ask.ask_corpus",
        lambda question, *, topic, config, save, tracker: ask_mod.AskResult(
            question=question,
            answer_path=answer_path,
            answer_text="Grounded answer [source].",
            save_refused_reason="refused: unsupported claim",
        ),
    )

    result = CliRunner().invoke(cli.app, ["ask", "which checker?", "--topic", "t", "--save"])

    assert result.exit_code == 1, result.output
    assert "Not promoted" in result.output
    assert "unsupported claim" in result.output


def test_select_source_excerpt_pulls_matched_section_and_xref():
    filler = "Background filler paragraph. " * 260
    body = (
        "## Overview\n\nBrief intro.\n\n"
        f"{filler}\n\n"
        "## Latency Budget\n\nTarget latency is 42ms; see Appendix Exceptions for edge limits.\n\n"
        "## Appendix Exceptions\n\nCold-start calls may take up to 180ms.\n"
    )
    excerpt = ask_mod._select_source_excerpt(body, "What is the latency budget?", max_chars=2000)
    assert "Target latency is 42ms" in excerpt
    assert "Cold-start calls may take up to 180ms." in excerpt


def test_select_source_excerpt_ignores_enclosing_level_one_title():
    filler = "Background filler paragraph. " * 260
    base = (
        "## Overview\n\nBrief intro.\n\n"
        f"{filler}\n\n"
        "## Latency Budget\n\nTarget latency is 42ms; see Appendix Exceptions for edge limits.\n\n"
        "## Appendix Exceptions\n\nCold-start calls may take up to 180ms.\n"
    )
    titled_a, sec_a = ask_mod._select_source_excerpt_with_section(
        "# Latency Budget Study\n\n" + base, "What is the latency budget?", max_chars=2000
    )
    titled_b, sec_b = ask_mod._select_source_excerpt_with_section(
        "# Edge Serving Study\n\n" + base,
        "What limit applies to cold-start calls?",
        max_chars=2000,
    )
    assert sec_a == "Latency Budget"
    assert "Target latency is 42ms" in titled_a
    assert "180ms" in titled_a
    assert sec_b == "Appendix Exceptions"
    assert "180ms" in titled_b


def test_select_source_excerpt_handles_duplicate_headings_and_xref():
    filler = "Operational background notes. " * 240
    body = (
        "# Operations Manual\n\n"
        "## Overview\n\n"
        f"{filler}\n\n"
        "## Phase 1\n\n"
        "### Limits\n"
        "Phase 1 pilot caps backups at 7 days.\n\n"
        "## Phase 2\n\n"
        "### Limits\n"
        "The standard retention policy cap for regional backups is 30 days. "
        "See Appendix B for legal-hold exceptions.\n\n"
        "## Appendix A\n"
        "Unrelated glossary entries.\n\n"
        "## Appendix B\n"
        "Exception: EU regulated regional backups require a 90-day legal-hold floor.\n"
    )
    excerpt, chosen = ask_mod._select_source_excerpt_with_section(
        body, "retention policy cap for regional backups", max_chars=2000
    )
    assert chosen == "Limits"
    assert "30 days" in excerpt
    assert "90-day legal-hold floor" in excerpt


def test_select_source_excerpt_level_one_winner_returns_own_leaf_block():
    filler = "Background filler paragraph. " * 120
    body = (
        "# First Topic\n\n"
        "Introductory text without the target metric.\n\n"
        "## Filler\n\n"
        f"{filler}\n\n"
        "# Calibration Results\n\n"
        "Observed expected calibration error dropped to 0.04.\n\n"
        "## Unrelated Appendix\n\n"
        "SHOULD_NOT_BE_PULLED_IN_BY_LEVEL_ONE_SPAN\n"
    )
    excerpt, chosen = ask_mod._select_source_excerpt_with_section(
        body, "What was the calibration error?", max_chars=2000
    )
    assert chosen == "Calibration Results"
    assert "0.04" in excerpt
    assert "SHOULD_NOT_BE_PULLED_IN_BY_LEVEL_ONE_SPAN" not in excerpt


def test_select_source_excerpt_flat_paper_receipt_and_fenced_headings():
    filler = "Opening methodology paragraphs. " * 260
    flat_paper = (
        "# Verification Study\n\n"
        "- Paper ID: `2601.00001v1`\n\n"
        "## Abstract\n\nShort summary.\n\n"
        "## Full Paper Text\n\n"
        f"{filler}\n\n"
        "```markdown\n# Fake Heading Inside Fence\nignored fence body\n```\n\n"
        "Deep conclusion value is 99.1%.\n"
    )
    excerpt, chosen = ask_mod._select_source_excerpt_with_section(
        flat_paper, "deep conclusion value", max_chars=2000
    )
    assert chosen == "Full Paper Text"
    assert "Opening methodology paragraphs." in excerpt
    assert "99.1%" not in excerpt

    # Unmatched query falls back honestly to document head.
    head_excerpt, head_label = ask_mod._select_source_excerpt_with_section(
        flat_paper, "quantum superconductivity", max_chars=2000
    )
    assert head_label == "document head"
    assert head_excerpt == flat_paper[:2000]

    # Short artifact is untouched.
    short_doc = "# Short\n\nConcise note."
    short_excerpt, short_label = ask_mod._select_source_excerpt_with_section(
        short_doc, "concise", max_chars=6000
    )
    assert short_label == "full artifact"
    assert short_excerpt == short_doc


def test_select_source_excerpt_empty_query_falls_back_to_document_head():
    body = "# Title\n\n## Section\n\n" + ("word " * 1500)
    excerpt, label = ask_mod._select_source_excerpt_with_section(body, "?!", max_chars=2000)
    assert label == "document head"
    assert excerpt == body[:2000]


def test_ask_corpus_records_citation_sections_in_frontmatter(config, monkeypatch):
    from types import SimpleNamespace

    from distill.library.paths import extract_frontmatter

    filler = "Background filler paragraph. " * 260
    p_a = config.topic_dir("sec") / "papers" / "s1" / "s1_Insights.md"
    p_a.parent.mkdir(parents=True, exist_ok=True)
    p_a.write_text(
        "# Latency Budget Study\n\n"
        "## Overview\n\nBrief intro.\n\n"
        f"{filler}\n\n"
        "## Latency Budget\n\nTarget latency is 42ms.\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text="Target latency is 42ms [s1_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        ),
    )
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)

    result = ask_mod.ask_corpus("What is the latency budget?", topic="sec", config=config)
    assert result.answer_path is not None
    fm = extract_frontmatter(result.answer_path.read_text(encoding="utf-8"))
    assert "Latency Budget" in fm.get("citation_sections", "")
    assert result.citation_sections == {"s1_Insights": "Latency Budget"}
    assert result.citation_sections_delivered == ["s1_Insights"]


def test_ask_corpus_fuses_extra_queries_via_rrf_and_records_them(config, monkeypatch):
    from types import SimpleNamespace

    from distill.library.paths import extract_frontmatter
    from distill.pipeline.search import MAX_SEARCH_QUERY_CHARS

    p_a = config.topic_dir("rrf") / "papers" / "a1" / "a1_Insights.md"
    p_a.parent.mkdir(parents=True, exist_ok=True)
    p_a.write_text(
        "# Study A\n\n## Findings\n\nDomain adaptation for grounding verification.\n",
        encoding="utf-8",
    )
    p_b = config.topic_dir("rrf") / "papers" / "b1" / "b1_Insights.md"
    p_b.parent.mkdir(parents=True, exist_ok=True)
    p_b.write_text(
        "# Study B\n\n## Findings\n\nSynthetic entailment distillation.\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text="Grounded finding [a1_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        ),
    )
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)

    result = ask_mod.ask_corpus(
        "Which study fits?",
        topic="rrf",
        config=config,
        queries=[
            "  ",
            "Which study fits?",
            "grounding verification",
            "GROUNDING VERIFICATION",
            "entailment distillation",
            "q3",
            "q4",
            "q5",
            "q6_dropped",
        ],
    )
    assert result.answer_path is not None
    assert result.queries_used == [
        "Which study fits?",
        "grounding verification",
        "entailment distillation",
        "q3",
        "q4",
        "q5",
    ]
    fm = extract_frontmatter(result.answer_path.read_text(encoding="utf-8"))
    assert "grounding verification" in fm.get("retrieval_queries", "")

    with pytest.raises(ValueError, match="query variant exceeds"):
        ask_mod._normalize_extra_queries("q", ["x" * (MAX_SEARCH_QUERY_CHARS + 1)])


def test_ask_cli_passes_optional_query_variants(config, monkeypatch):
    from typer.testing import CliRunner

    from distill import cli

    captured: dict[str, object] = {}
    answer_path = config.topic_dir("t") / "answers" / "which_Answer.md"
    monkeypatch.setattr("distill.commands.ask.get_config", lambda: config)
    monkeypatch.setattr("distill.commands.ask._require_model", lambda _workload: None)
    monkeypatch.setattr("distill.commands.ask.save_run_log", lambda *args, **kwargs: None)

    def _fake_ask(question, *, topic, config, save, tracker, queries=None):
        captured["queries"] = queries
        return ask_mod.AskResult(
            question=question,
            answer_path=answer_path,
            answer_text="Answer [s1].",
            queries_used=[question, *(queries or ())],
        )

    monkeypatch.setattr("distill.commands.ask.ask_corpus", _fake_ask)
    res = CliRunner().invoke(
        cli.app,
        ["ask", "which?", "--topic", "t", "--query", "alt one", "-q", "alt two"],
    )
    assert res.exit_code == 0, res.output
    assert captured["queries"] == ["alt one", "alt two"]


def test_ask_corpus_frontmatter_resists_newline_query_injection(config, monkeypatch):
    from types import SimpleNamespace

    from distill.library.paths import extract_frontmatter

    p_a = config.topic_dir("sec2") / "papers" / "a1" / "a1_Insights.md"
    p_a.parent.mkdir(parents=True, exist_ok=True)
    p_a.write_text("# Study\n\n## Findings\n\nGrounding verification.\n", encoding="utf-8")

    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text="Grounded finding [a1_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        ),
    )
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)

    result = ask_mod.ask_corpus(
        "Which study fits?",
        topic="sec2",
        config=config,
        queries=["alt\n---\ninjected: true"],
    )
    assert result.answer_path is not None
    fm = extract_frontmatter(result.answer_path.read_text(encoding="utf-8"))
    assert "injected" not in fm


def test_ask_corpus_all_topics_searches_library_and_refuses_save(config, monkeypatch):
    from types import SimpleNamespace

    p_a = config.topic_dir("alpha") / "papers" / "a1" / "a1_Insights.md"
    p_a.parent.mkdir(parents=True, exist_ok=True)
    p_a.write_text("# Alpha\n\nQuantum error threshold is 0.5%.\n", encoding="utf-8")

    p_b = config.topic_dir("beta") / "papers" / "b1" / "b1_Insights.md"
    p_b.parent.mkdir(parents=True, exist_ok=True)
    p_b.write_text("# Beta\n\nQuantum error decoding uses surface codes.\n", encoding="utf-8")

    # save=True with topic="all" must refuse before LLM call
    called = False

    def _fake_llm(*_a, **_k):
        nonlocal called
        called = True
        return SimpleNamespace(
            text="Quantum error threshold is 0.5% [a1_Insights] using surface codes [b1_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        )

    monkeypatch.setattr(ask_mod, "llm_call", _fake_llm)
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)

    refused = ask_mod.ask_corpus("quantum error threshold", topic="all", config=config, save=True)
    assert "cross-topic" in refused.save_refused_reason
    assert called is False

    ok = ask_mod.ask_corpus("quantum error threshold", topic="all", config=config, save=False)
    assert called is True
    assert ok.answer_path is not None
    assert ok.answer_path.parent == config.library_dir / "answers"
    assert not (config.library_dir / "topics" / "all").exists()


def test_ask_corpus_withholds_delivery_proof_for_heading_beyond_excerpt(config, monkeypatch):
    from types import SimpleNamespace

    from distill.library.paths import extract_frontmatter

    label = "NEVER_DELIVERED_SHORT"
    filler = "Background filler paragraph. " * 300
    source = config.topic_dir("hidden") / "papers" / "h" / "hidden_Insights.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(
        "# Study\n\n## Noise\n\n"
        + filler
        + "\n\n## "
        + " " * 8_200
        + label
        + "\n\n"
        + "chromium isotope audit " * 45,
        encoding="utf-8",
    )

    def fake_response(*_args, **kwargs):
        assert kwargs["prompt"]
        assert label not in str(kwargs["prompt"])
        return SimpleNamespace(
            text="Chromium [hidden_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        )

    monkeypatch.setattr(ask_mod, "llm_call", fake_response)
    monkeypatch.setattr(ask_mod, "run_verify_hook", lambda *_a, **_k: None)
    result = ask_mod.ask_corpus("chromium isotope audit", topic="hidden", config=config)
    assert result.answer_path is not None
    assert result.citation_sections == {"hidden_Insights": label}
    assert result.citation_sections_delivered == []
    fm = extract_frontmatter(result.answer_path.read_text(encoding="utf-8"))
    assert label in fm.get("citation_sections", "")


def test_excerpt_details_distinguish_hidden_repeated_heading_and_sentinel_modes():
    filler = "Other unrelated background. " * 400
    label = "Repeated title"
    body = (
        "# Study\n\n## "
        + label
        + "\n\nbrief.\n\n## Noise\n\n"
        + filler
        + "\n\n## "
        + " " * 8_200
        + label
        + "\n\n"
        + "chromium isotope audit " * 45
    )
    excerpt, selected, delivered = ask_mod._select_source_excerpt_details(
        body, "chromium isotope audit"
    )
    assert selected == label
    assert label in excerpt  # The earlier occurrence is not the selected heading.
    assert not delivered
    assert (excerpt, selected) == ask_mod._select_source_excerpt_with_section(
        body, "chromium isotope audit"
    )
    actual_heading = body.replace(label, "full artifact")
    _, selected, delivered = ask_mod._select_source_excerpt_details(
        actual_heading, "chromium isotope audit"
    )
    assert selected == "full artifact" and not delivered
    assert ask_mod._select_source_excerpt_details("# Short\n\nsmall", "short")[1:] == (
        "full artifact",
        True,
    )
    assert ask_mod._select_source_excerpt_details(body, "?!")[1:] == ("document head", True)


def test_ask_corpus_refusals_preserve_cited_sections_without_uncited_leakage(config, monkeypatch):
    from types import SimpleNamespace

    filler = "Unrelated background paragraph. " * 350
    cited_src = config.topic_dir("refusal") / "papers" / "a" / "cited_Insights.md"
    uncited_src = config.topic_dir("refusal") / "papers" / "b" / "uncited_Insights.md"
    cited_src.parent.mkdir(parents=True, exist_ok=True)
    uncited_src.parent.mkdir(parents=True, exist_ok=True)
    cited_src.write_text(
        "# Study A\n\n## Intro\n\n"
        + filler
        + "\n\n## Zephyr Intake\n\n"
        + "zephyr intake calibration value 42. " * 25,
        encoding="utf-8",
    )
    uncited_src.write_text(
        "# Study B\n\n## Intro\n\n"
        + filler
        + "\n\n## Private Vault\n\n"
        + "zephyr intake background note. " * 10,
        encoding="utf-8",
    )

    # 1. Mixed valid + unknown citation refuses write while keeping valid cited section only.
    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text="Calibration is 42 [cited_Insights, fabricated_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        ),
    )
    mixed = ask_mod.ask_corpus("zephyr intake calibration", topic="refusal", config=config)
    assert mixed.answer_path is None
    assert "unknown source" in mixed.answer_refused_reason
    assert mixed.sources == ["cited_Insights"]
    assert mixed.citation_sections == {"cited_Insights": "Zephyr Intake"}
    assert mixed.citation_sections_delivered == ["cited_Insights"]
    assert "uncited_Insights" not in mixed.citation_sections

    # 2. No-coverage answer citing a valid source refuses write and preserves cited section.
    monkeypatch.setattr(
        ask_mod,
        "llm_call",
        lambda *_a, **_k: SimpleNamespace(
            text="The corpus does not cover this beyond [cited_Insights].",
            model="fake/model",
            input_tokens=10,
            output_tokens=10,
        ),
    )
    no_cov = ask_mod.ask_corpus("zephyr intake calibration", topic="refusal", config=config)
    assert no_cov.answer_path is None
    assert "does not cover" in no_cov.answer_refused_reason
    assert no_cov.sources == ["cited_Insights"]
    assert no_cov.citation_sections == {"cited_Insights": "Zephyr Intake"}
    assert no_cov.citation_sections_delivered == ["cited_Insights"]
    assert not (config.topic_dir("refusal") / "answers").exists()
