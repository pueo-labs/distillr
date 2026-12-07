# pyright: strict
"""Tests for the deterministic entailment calibration dataset and runner (#106)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from distill.eval import entailment_calibration as mod
from distill.eval.entailment_calibration import (
    build_calibration_cases,
    main,
    run_entailment_calibration,
)
from distill.eval.verify_chance_support import load_topic_insights

_EXAMPLE_TOPIC = (
    Path(__file__).resolve().parents[3] / "examples" / "library" / "topics" / "claim-verification"
)


class _ExactMatchChecker:
    """Deterministic checker: high score when every claim token is supported in evidence."""

    model_name = "exact-substring-fake"

    def score(self, evidence: str, claim: str) -> float:
        normalized_claim = " ".join(claim.split())
        cleaned_evidence = " ".join(evidence.replace("**", "").replace("`", "").split())
        if normalized_claim in cleaned_evidence:
            return 0.9
        claim_words = set(normalized_claim.lower().split())
        ev_words = set(cleaned_evidence.lower().split())
        if claim_words and claim_words.issubset(ev_words):
            return 0.85
        overlap = len(claim_words & ev_words) / max(len(claim_words), 1)
        return round(min(0.65, overlap * 0.6), 4)


def test_build_calibration_cases_from_shipped_example_topic() -> None:
    insights = load_topic_insights(_EXAMPLE_TOPIC)
    cases = build_calibration_cases(insights, max_claims_per_insight=3)

    families = {c.family for c in cases}
    assert families == {"supported", "wrong_paper", "perturbed"}
    assert sum(1 for c in cases if c.expected_supported) == 18
    assert sum(1 for c in cases if c.family == "wrong_paper") == 18
    assert sum(1 for c in cases if c.family == "perturbed") >= 6
    assert build_calibration_cases([]) == []


def test_run_entailment_calibration_records_precision_recall_and_error_rates() -> None:
    insights = load_topic_insights(_EXAMPLE_TOPIC)
    cases = build_calibration_cases(insights, max_claims_per_insight=2)
    receipt = run_entailment_calibration(_ExactMatchChecker(), cases)
    payload = receipt.to_dict()

    assert receipt.model == "exact-substring-fake"
    assert receipt.case_count == len(cases)
    assert len(receipt.thresholds) == len(mod.DEFAULT_CALIBRATION_THRESHOLDS)
    # At threshold 0.8, exact supported claims (0.9) pass while perturbed/wrong_paper (<=0.65) fail.
    at_08 = next(row for row in receipt.thresholds if row.threshold == 0.8)
    assert at_08.precision == 1.0
    assert at_08.recall >= 0.9
    assert at_08.f1 >= 0.9
    assert at_08.false_pass_rate == 0.0
    assert at_08.false_flag_rate <= 0.1
    assert payload["schema_version"] == 1
    assert 0.5 <= receipt.best_f1_threshold <= 0.9


def test_calibration_cli_writes_receipt_and_handles_missing_checker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mod, "load_default_checker", lambda: None)
    with pytest.raises(SystemExit, match="Entailment checker unavailable"):
        main(["--topic-dir", str(_EXAMPLE_TOPIC)])

    out_path = tmp_path / "sub" / "entailment-calibration.json"
    monkeypatch.setattr(mod, "load_default_checker", lambda: _ExactMatchChecker())
    rc = main(["--topic-dir", str(_EXAMPLE_TOPIC), "--output", str(out_path)])
    assert rc == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["model"] == "exact-substring-fake"
    assert saved["case_count"] > 0
    assert len(saved["thresholds"]) == 9
