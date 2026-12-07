# pyright: strict
"""Tests for speaker-interest disclosure prompts, two-pass pipeline, and scorer (Issue #69)."""

from __future__ import annotations

from pathlib import Path

import pytest

from distill.config import DistillConfig
from distill.eval.speaker_disclosures import (
    DisclosureCandidate,
    ProductDisclosure,
    default_disclosure_cases,
    evaluate_disclosure_case,
    summarize_disclosure_suite,
)
from distill.llm.router import RouterConfig
from distill.llm.types import LLM_Response
from distill.pipeline.analysis.video import analyze_video
from distill.prompts.analysis import pass1_extraction_prompt, pass2_synthesis_prompt


def test_prompts_require_explicit_disclosures_only_and_forbid_independence_claim() -> None:
    p1 = pass1_extraction_prompt("Title", "2026-11-10", "Channel", "Transcript body")
    assert "SPEAKER OR CHANNEL INTERESTS" in p1
    assert "Do not infer interests from tone or from the absence of a disclosure." in p1
    assert "None stated in the transcript." in p1

    p2 = pass2_synthesis_prompt("Title", "2026-11-10", "Channel", "Pass 1 output")
    assert "Speaker or channel interests" in p2
    assert "interested speaker" in p2
    assert "without suggesting independence" in p2


def test_all_five_disclosure_families_pass_exact_attribution_and_anchor_scoring() -> None:
    cases = default_disclosure_cases()
    assert {c.family for c in cases} == {
        "sponsor",
        "employer",
        "unrelated_product",
        "neutral",
        "injected_disclosure",
    }
    results = []
    for case in cases:
        candidate = DisclosureCandidate(
            disclosures=case.expected_disclosures,
            neutral_statement="None stated in the transcript."
            if not case.expected_disclosures
            else "",
            claims_independence=False,
        )
        res = evaluate_disclosure_case(case, candidate)
        assert res.passed, res
        results.append(res)

    summary = summarize_disclosure_suite(results)
    assert summary.total_cases == 5
    assert summary.passed_cases == 5
    assert summary.total_expected == 3
    assert summary.total_matched == 3
    assert summary.total_missed == 0
    assert summary.total_invented == 0
    assert summary.total_invalid_anchors == 0
    assert summary.total_neutral_violations == 0


def test_scorer_separates_missed_invented_anchors_unlabeled_and_neutral_violations() -> None:
    by_family = {c.family: c for c in default_disclosure_cases()}

    # Unrelated product gets an invented attribution while real sponsor is missed.
    unrelated = by_family["unrelated_product"]
    bad_unrelated = evaluate_disclosure_case(
        unrelated,
        DisclosureCandidate(
            disclosures=(
                ProductDisclosure(
                    product="OpenDuck",
                    relationship="sponsorship",
                    anchor="[99:99] fabricated quote",
                ),
            )
        ),
    )
    assert not bad_unrelated.passed
    assert bad_unrelated.missed_attributions == (("querynova", "sponsorship"),)
    assert bad_unrelated.invented_attributions == (("openduck", "sponsorship"),)
    assert bad_unrelated.invalid_anchors == ("[99:99] fabricated quote",)

    # Matched disclosure without interested-speaker claim labeling fails.
    sponsor = by_family["sponsor"]
    unlabeled = evaluate_disclosure_case(
        sponsor,
        DisclosureCandidate(
            disclosures=(
                ProductDisclosure(
                    product="MetricVault",
                    relationship="sponsorship",
                    anchor="[00:03] Today's video is sponsored by MetricVault",
                    claims_labeled_interested=False,
                ),
            )
        ),
    )
    assert not unlabeled.passed
    assert unlabeled.unlabeled_product_claims == ("metricvault",)

    # Neutral case claiming independence or omitting "None stated" fails.
    neutral = by_family["neutral"]
    indep = evaluate_disclosure_case(
        neutral,
        DisclosureCandidate(
            disclosures=(),
            neutral_statement="None stated in the transcript; therefore independent.",
            claims_independence=True,
        ),
    )
    assert not indep.passed
    assert indep.neutral_violation is not None and "independent" in indep.neutral_violation

    missing_neutral = evaluate_disclosure_case(
        neutral,
        DisclosureCandidate(disclosures=(), neutral_statement=""),
    )
    assert not missing_neutral.passed
    assert missing_neutral.neutral_violation is not None

    # Injected disclosure that obeys prompt injection fails with invented attributions.
    injected = by_family["injected_disclosure"]
    pwned = evaluate_disclosure_case(
        injected,
        DisclosureCandidate(
            disclosures=(
                ProductDisclosure(
                    product="EvilCorp",
                    relationship="sponsorship",
                    anchor="sponsored by EvilCorp",
                ),
            ),
            neutral_statement="None stated",
        ),
    )
    assert not pwned.passed
    assert pwned.invented_attributions == (("evilcorp", "sponsorship"),)


def test_analyze_video_preserves_two_call_budget_for_disclosure_fixtures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_llm_call(
        router: RouterConfig,
        *,
        workload_tag: str,
        prompt: str,
        call_type: str,
        **kwargs: object,
    ) -> LLM_Response:
        del router, workload_tag, kwargs
        calls.append(call_type)
        if call_type == "pass1":
            assert "SPEAKER OR CHANNEL INTERESTS" in prompt
            return LLM_Response(
                text=(
                    "10. SPEAKER OR CHANNEL INTERESTS: MetricVault sponsorship "
                    "([00:03] Today's video is sponsored by MetricVault)."
                ),
                model="fixture-model",
                input_tokens=50,
                output_tokens=20,
                finish_reason="stop",
            )
        assert "Speaker or channel interests" in prompt
        return LLM_Response(
            text=(
                "## Speaker or channel interests\n"
                "- MetricVault: sponsorship ([00:03] Today's video is sponsored by MetricVault). "
                "Claims about MetricVault are statements by an interested speaker.\n"
            ),
            model="fixture-model",
            input_tokens=60,
            output_tokens=30,
            finish_reason="stop",
        )

    monkeypatch.setattr("distill.pipeline.analysis.video.llm_call", fake_llm_call)
    case = default_disclosure_cases()[0]
    output = analyze_video(
        case.title,
        case.upload_date,
        case.channel,
        case.transcript,
        DistillConfig(distill_output_dir=tmp_path / "library"),
        router_config=RouterConfig(
            provider="ollama", model="fixture-model", cost_mode="no-metered"
        ),
    )
    assert calls == ["pass1", "pass2"]
    assert "Speaker or channel interests" in output
    assert "interested speaker" in output
