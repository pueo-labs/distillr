"""Offline unit tests for the #142 parallel-reader trial and evidence projection."""

from __future__ import annotations

from distill.eval.parallel_reader_fixtures import (
    OriginReportRef,
    build_cross_domain_fixture,
    build_dense_projection_fixture,
    build_narrow_control_fixture,
)
from distill.eval.parallel_reader_trial import (
    TrialCallResult,
    build_evidence_projection,
    compare_table_vs_graph_readability,
    evaluate_keep_focused_default,
    render_evidence_projection_markdown,
    render_evidence_projection_mermaid,
    run_parallel_reader_trial,
    score_trial_arm,
)


def _fake_caller(responses: dict[str, str]):
    def _call(role: str, prompt: str, max_tokens: int) -> TrialCallResult:
        text = responses[role]
        return TrialCallResult(
            text=text,
            input_tokens=len(prompt.split()),
            output_tokens=len(text.split()),
            wall_ms=10.0,
            model="fake-local",
            cost_usd=0.0,
        )

    return _call


class TestEvidenceProjectionInvariants:
    def test_copied_claim_does_not_inflate_independent_origins(self):
        fx = build_cross_domain_fixture()
        proj = build_evidence_projection(
            fx,
            observed_slice_ids=frozenset({"slice:a1:s2", "slice:b1:s1"}),
            claim_reports={
                "claim:leaf_reach": [
                    OriginReportRef(
                        "origin:study-alpha-2026",
                        "systems-note-a",
                        "s2",
                        "v2",
                        "support",
                        True,
                        "lane_a",
                    ),
                    OriginReportRef(
                        "origin:study-alpha-2026",
                        "policy-brief-b",
                        "s1",
                        "v2",
                        "support",
                        True,
                        "lane_b",
                    ),
                ]
            },
        )
        row = next(r for r in proj.rows if r.claim_id == "claim:leaf_reach")
        assert row.independent_origin_count == 1
        assert row.total_report_count == 2
        assert row.claim_id in proj.duplicate_origin_claims

    def test_missing_or_partial_coverage_never_renders_verified(self):
        fx = build_cross_domain_fixture()
        proj = build_evidence_projection(
            fx,
            observed_slice_ids=frozenset({"slice:a1:s2"}),
            claim_reports={
                "claim:scanned_pdf_exception": [
                    OriginReportRef(
                        "origin:field-trial-2026",
                        "field-trial-b",
                        "Main",
                        "v2.1",
                        "support",
                        False,
                        "lane_b",
                    )
                ]
            },
        )
        exc_row = next(r for r in proj.rows if r.claim_id == "claim:scanned_pdf_exception")
        assert exc_row.coverage_status == "partial_unobserved"
        assert exc_row.evidence_status == "partial"
        assert exc_row.evidence_status != "verified"

        missing_row = next(r for r in proj.rows if r.claim_id == "claim:html_headings")
        assert missing_row.coverage_status == "missing"
        assert missing_row.evidence_status == "missing"

    def test_markdown_and_mermaid_projections_and_dense_table_preference(self):
        dense = build_dense_projection_fixture()
        md = render_evidence_projection_markdown(dense)
        graph = render_evidence_projection_mermaid(dense)
        cmp = compare_table_vs_graph_readability(dense)

        assert "| Claim | Independent Origins |" in md
        assert "<details>" in md
        assert "flowchart LR" in graph
        assert cmp.preferred_view == "table"
        assert cmp.estimated_crossing_risk == "high"
        assert cmp.claim_count == 12
        assert cmp.origin_count == 8


class TestParallelReaderTrial:
    def test_cross_domain_parallel_recovers_missing_slice_and_keeps_origin_count(self):
        fx = build_cross_domain_fixture()
        caller = _fake_caller(
            {
                "focused": (
                    "study-alpha-2026 improved reach from 5/20 to 20/20 (1 origin). "
                    "Caching: bench-warm-2026 +41% warm, bench-cold-2026 -7% cold. "
                    "html-survey-2026: 9/10 HTML vs 0/10 PDF. "
                    "field-trial-2026: 45% faster audit. Missing Appendix A."
                ),
                "lane_a": "study-alpha-2026 5/20->20/20; bench-warm-2026 41% warm; html-survey-2026 9/10 vs 0/10",
                "lane_b": "study-alpha-2026 5/20->20/20 (derived); bench-cold-2026 7% cold; field-trial-2026 45%; see Appendix A",
                "verifier": (
                    "study-alpha-2026 (single origin) 5/20 to 20/20. "
                    "bench-warm-2026 +41% warm vs bench-cold-2026 -7% cold. "
                    "html-survey-2026 9/10 HTML vs 0/10 PDF. "
                    "field-trial-2026 45% faster audit; exception: 0% speedup on scanned PDFs."
                ),
            }
        )
        res = run_parallel_reader_trial(fx, caller)

        assert res.focused.claims_captured == 4
        assert res.focused.missed_exceptions == 1
        assert res.parallel_verifier.claims_captured == 5
        assert res.parallel_verifier.missed_exceptions == 0
        assert res.parallel_verifier.followup_requests_used == 1
        assert res.parallel_verifier.missing_slice_resolved is True
        assert res.parallel_verifier.duplicate_origin_inflations == 0
        assert res.keep_focused_default is False

    def test_narrow_control_keeps_focused_default_and_flags_inflation(self):
        fx = build_narrow_control_fixture()
        caller = _fake_caller(
            {
                "focused": "pricing-spec-2026 and pricing-tests-2026: 1.25x from 2027-01-12 at 4096; batch excluded.",
                "lane_a": "1.25x from 2027-01-12 at 4096 (pricing-spec-2026, pricing-tests-2026)",
                "lane_b": "batch excluded (derived from pricing-spec-2026)",
                "verifier": "pricing-spec-2026 1.25x from 2027-01-12 at 4096; batch excluded.",
            }
        )
        res = run_parallel_reader_trial(fx, caller)
        assert res.focused.claims_captured == res.parallel_verifier.claims_captured == 2
        assert res.keep_focused_default is True
        assert res.readability.estimated_crossing_risk == "low"
        assert res.readability.preferred_view == "table_with_optional_graph"

        inflated = score_trial_arm(
            build_cross_domain_fixture(),
            "parallel_verifier",
            "Two independent sources confirm study-alpha-2026.",
            observed_slice_ids=frozenset(),
            followup_requests_used=0,
            model_calls=3,
            input_tokens=10,
            output_tokens=10,
            wall_ms=10.0,
            cost_usd=0.0,
        )
        assert inflated.duplicate_origin_inflations == 1
        keep, reason = evaluate_keep_focused_default(res.focused, inflated)
        assert keep is True
        assert "inflated" in reason


def test_trial_report_cli_and_ollama_wrapper_branches(tmp_path, monkeypatch):
    from dataclasses import replace

    import pytest

    from distill.eval import parallel_reader_trial as trial_mod
    from distill.eval.parallel_reader_projection import default_claim_reports
    from distill.llm.router import LLM_Response

    # Cover default_claim_reports without missing appendix slice.
    fx = build_cross_domain_fixture()
    reports_without_appendix = default_claim_reports(fx, frozenset({"slice:a1:s2"}))
    assert "claim:scanned_pdf_exception" not in reports_without_appendix

    # Cover _detect_duplicate_inflation when fixture has no copied_claim_id.
    no_copy_fx = replace(fx, copied_claim_id="")
    scored_no_copy = score_trial_arm(
        no_copy_fx,
        "focused",
        "two independent sources confirm study-alpha-2026",
        observed_slice_ids=frozenset(),
        followup_requests_used=0,
        model_calls=1,
        input_tokens=1,
        output_tokens=1,
        wall_ms=1.0,
        cost_usd=0.0,
    )
    assert scored_no_copy.duplicate_origin_inflations == 0

    # Cover evaluate_keep_focused_default when parallel recovers an exception at equal claim count.
    f_score = replace(scored_no_copy, claims_captured=3, missed_exceptions=1)
    p_score = replace(scored_no_copy, claims_captured=3, missed_exceptions=0)
    keep, reason = evaluate_keep_focused_default(f_score, p_score)
    assert keep is False
    assert "exception" in reason

    # Cover _ollama_local_caller without network via monkeypatched distill.llm.call.
    import distill.llm as llm_mod

    monkeypatch.setattr(
        llm_mod,
        "call",
        lambda *_args, **_kwargs: LLM_Response(
            text="mocked local response", input_tokens=5, output_tokens=7, model="fake-ollama"
        ),
    )
    import os

    monkeypatch.setattr(os, "environ", dict(os.environ))
    caller = trial_mod._ollama_local_caller("fake-ollama")
    call_res = caller("focused", "prompt", 128)
    assert call_res.text == "mocked local response"
    assert call_res.input_tokens == 5
    assert call_res.output_tokens == 7
    assert call_res.cost_usd == 0.0

    # Cover main() error when --live-local is omitted.
    with pytest.raises(SystemExit):
        trial_mod.main([])

    # Cover main() writing JSON and Markdown reports using monkeypatched caller.
    monkeypatch.setattr(trial_mod, "_ollama_local_caller", lambda _model: caller)
    json_out = tmp_path / "out" / "trial.json"
    md_out = tmp_path / "out" / "trial.md"
    assert (
        trial_mod.main(
            [
                "--live-local",
                "--model",
                "fake-ollama",
                "--json-out",
                str(json_out),
                "--md-out",
                str(md_out),
            ]
        )
        == 0
    )
    assert json_out.is_file()
    assert "# Issue #142 Parallel Source Readers Trial Receipt" in md_out.read_text(
        encoding="utf-8"
    )
    assert "dense_12_claim_stress" in md_out.read_text(encoding="utf-8")
    # Also cover main() with no output file paths.
    assert trial_mod.main(["--live-local", "--model", "fake-ollama"]) == 0
