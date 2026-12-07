# pyright: strict
"""Deterministic entailment calibration dataset and opt-in threshold harness.

Builds a labeled set of supported and unsupported prose claims directly from
a shipped topic corpus (default: ``examples/library/topics/claim-verification``):

- ``supported``: real prose claims extracted from an insight, paired against
  that insight's own body as the source receipt.
- ``wrong_paper``: the same prose claims paired against an unrelated paper
  insight from the topic.
- ``perturbed``: deterministic numeric or named-entity perturbations of real
  claims paired against the original insight.

Scoring calls ``evaluate_entailment`` directly so the recorded precision and
recall curve measures the real max-over-top-K-windows pipeline behavior.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from distill.eval.verify_chance_support import load_topic_insights
from distill.pipeline.verify_entailment import (
    EntailmentChecker,
    evaluate_entailment,
    extract_entailment_claims,
    load_default_checker,
)

__all__ = [
    "DEFAULT_CALIBRATION_THRESHOLDS",
    "CalibrationCase",
    "CalibrationReceipt",
    "ThresholdMetrics",
    "build_calibration_cases",
    "run_entailment_calibration",
]

DEFAULT_CALIBRATION_THRESHOLDS: tuple[float, ...] = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)

_ENTITY_SWAPS: tuple[tuple[str, str], ...] = (
    ("QuanTemp", "Auto-GDA"),
    ("Auto-GDA", "SUCEA"),
    ("SUCEA", "QuanTemp"),
    ("DeBERTa", "ResNet-50"),
    ("GPT-4o", "BERT-tiny"),
    ("PolitiFact", "MNIST"),
    ("FEVER", "CIFAR-10"),
)

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?")


@dataclass(frozen=True, slots=True)
class CalibrationCase:
    """One labeled entailment calibration instance."""

    case_id: str
    family: Literal["supported", "wrong_paper", "perturbed"]
    expected_supported: bool
    claim_text: str
    sources: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ThresholdMetrics:
    """Precision, recall, and error rates at one entailment threshold."""

    threshold: float
    tp: int
    fp: int
    tn: int
    fn: int
    wrong_paper_false_pass: int
    wrong_paper_total: int
    perturbed_false_pass: int
    perturbed_total: int

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return (self.tp / denom) if denom else 0.0

    @property
    def recall(self) -> float:
        denom = self.tp + self.fn
        return (self.tp / denom) if denom else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return (2.0 * p * r / (p + r)) if (p + r) else 0.0

    @property
    def false_pass_rate(self) -> float:
        neg = self.fp + self.tn
        return (self.fp / neg) if neg else 0.0

    @property
    def false_flag_rate(self) -> float:
        pos = self.tp + self.fn
        return (self.fn / pos) if pos else 0.0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "threshold": self.threshold,
            "tp": self.tp,
            "fp": self.fp,
            "tn": self.tn,
            "fn": self.fn,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "false_pass_rate": round(self.false_pass_rate, 4),
            "false_flag_rate": round(self.false_flag_rate, 4),
            "wrong_paper_false_pass": self.wrong_paper_false_pass,
            "wrong_paper_total": self.wrong_paper_total,
            "perturbed_false_pass": self.perturbed_false_pass,
            "perturbed_total": self.perturbed_total,
        }


@dataclass(frozen=True, slots=True)
class CalibrationReceipt:
    """Full threshold-sweep calibration receipt over a labeled fixture set."""

    model: str
    case_count: int
    supported_count: int
    wrong_paper_count: int
    perturbed_count: int
    thresholds: tuple[ThresholdMetrics, ...]
    best_f1_threshold: float

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "model": self.model,
            "case_count": self.case_count,
            "supported_count": self.supported_count,
            "wrong_paper_count": self.wrong_paper_count,
            "perturbed_count": self.perturbed_count,
            "best_f1_threshold": self.best_f1_threshold,
            "thresholds": [row.to_dict() for row in self.thresholds],
        }


def _perturb_claim(claim_text: str) -> str | None:
    """Deterministically perturb an entity or number so the claim contradicts its receipt."""
    for old, new in _ENTITY_SWAPS:
        if old in claim_text and new not in claim_text:
            return claim_text.replace(old, new, 1)
    match = _NUMBER_RE.search(claim_text)
    if match is None:
        return None
    token = match.group(0)
    suffix = "%" if token.endswith("%") else ""
    bare = token.removesuffix("%")
    if "." in bare:
        val = float(bare)
        replacement = f"{val + 37.5:.2f}{suffix}"
    else:
        val_int = int(bare)
        replacement = f"{val_int + 413}{suffix}"
    return claim_text[: match.start()] + replacement + claim_text[match.end() :]


def build_calibration_cases(
    insights: Sequence[tuple[str, str]],
    *,
    max_claims_per_insight: int = 5,
) -> list[CalibrationCase]:
    """Build deterministic supported, wrong-paper, and perturbed entailment cases."""
    cases: list[CalibrationCase] = []
    if not insights:
        return cases
    for idx, (source_id, body) in enumerate(insights):
        claims = extract_entailment_claims(body)[:max_claims_per_insight]
        wrong_id, wrong_body = insights[(idx + 1) % len(insights)]
        for claim_idx, claim in enumerate(claims):
            stem = f"{idx}-{claim_idx}"
            cases.append(
                CalibrationCase(
                    case_id=f"supported-{stem}",
                    family="supported",
                    expected_supported=True,
                    claim_text=claim.text,
                    sources=((source_id, body),),
                )
            )
            if len(insights) > 1:
                cases.append(
                    CalibrationCase(
                        case_id=f"wrong-paper-{stem}",
                        family="wrong_paper",
                        expected_supported=False,
                        claim_text=claim.text,
                        sources=((wrong_id, wrong_body),),
                    )
                )
            perturbed = _perturb_claim(claim.text)
            if perturbed is not None:
                cases.append(
                    CalibrationCase(
                        case_id=f"perturbed-{stem}",
                        family="perturbed",
                        expected_supported=False,
                        claim_text=perturbed,
                        sources=((source_id, body),),
                    )
                )
    return cases


def _score_case(case: CalibrationCase, checker: EntailmentChecker) -> float:
    """Run ``evaluate_entailment`` with threshold 1.1 to capture the exact max-window score."""
    report = evaluate_entailment(
        f"- {case.claim_text}\n",
        "",
        checker,
        threshold=1.1,
        sources=case.sources,
    )
    if not report.flagged:
        return 0.0
    return float(report.flagged[0]["score"])


def _metrics_at_threshold(
    threshold: float,
    scored_cases: Sequence[tuple[CalibrationCase, float]],
) -> ThresholdMetrics:
    tp = fp = tn = fn = 0
    wp_fp = wp_total = pt_fp = pt_total = 0
    for case, score in scored_cases:
        predicted_supported = score >= threshold
        if case.expected_supported:
            if predicted_supported:
                tp += 1
            else:
                fn += 1
        else:
            if predicted_supported:
                fp += 1
            else:
                tn += 1
            if case.family == "wrong_paper":
                wp_total += 1
                if predicted_supported:
                    wp_fp += 1
            elif case.family == "perturbed":
                pt_total += 1
                if predicted_supported:
                    pt_fp += 1
    return ThresholdMetrics(
        threshold=threshold,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        wrong_paper_false_pass=wp_fp,
        wrong_paper_total=wp_total,
        perturbed_false_pass=pt_fp,
        perturbed_total=pt_total,
    )


def run_entailment_calibration(
    checker: EntailmentChecker,
    cases: Sequence[CalibrationCase],
    *,
    thresholds: Sequence[float] = DEFAULT_CALIBRATION_THRESHOLDS,
) -> CalibrationReceipt:
    """Score labeled cases through ``evaluate_entailment`` and sweep thresholds."""
    scored = [(case, _score_case(case, checker)) for case in cases]
    rows = tuple(_metrics_at_threshold(th, scored) for th in thresholds)
    best_row = max(rows, key=lambda row: (row.f1, -row.false_pass_rate)) if rows else None
    return CalibrationReceipt(
        model=checker.model_name,
        case_count=len(cases),
        supported_count=sum(1 for c in cases if c.family == "supported"),
        wrong_paper_count=sum(1 for c in cases if c.family == "wrong_paper"),
        perturbed_count=sum(1 for c in cases if c.family == "perturbed"),
        thresholds=rows,
        best_f1_threshold=best_row.threshold if best_row is not None else 0.5,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Opt-in CLI runner for measuring entailment thresholds with the local checker."""
    parser = argparse.ArgumentParser(
        description="Run entailment threshold calibration over a shipped topic corpus."
    )
    parser.add_argument(
        "--topic-dir",
        type=Path,
        default=Path("examples/library/topics/claim-verification"),
        help="Path to the topic directory containing *_Insights.md files.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the JSON calibration receipt.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    checker = load_default_checker()
    if checker is None:
        raise SystemExit(
            "Entailment checker unavailable. Install optional dependencies with "
            "`pip install distillr[entailment]`."
        )
    insights = load_topic_insights(args.topic_dir)
    cases = build_calibration_cases(insights)
    receipt = run_entailment_calibration(checker, cases)
    rendered = json.dumps(receipt.to_dict(), indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
