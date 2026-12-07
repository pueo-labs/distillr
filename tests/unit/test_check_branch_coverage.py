"""Unit tests for scripts/check_branch_coverage.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.check_branch_coverage import main, parse_branch_totals


def _write_report(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_parse_branch_totals_computes_exact_percentage(tmp_path: Path) -> None:
    report = _write_report(
        tmp_path / "cov.json",
        {
            "totals": {
                "covered_branches": 15506,
                "num_branches": 16282,
                "percent_covered": 97.19,
            }
        },
    )
    covered, total, branch_pct, combined_pct = parse_branch_totals(report)
    assert covered == 15506
    assert total == 16282
    assert branch_pct == pytest.approx(95.2340007, rel=1e-5)
    assert combined_pct == pytest.approx(97.19)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"totals": "bad"},
        {"totals": {"covered_branches": 10, "num_branches": 0, "percent_covered": 100.0}},
        {"totals": {"covered_branches": 11, "num_branches": 10, "percent_covered": 100.0}},
        {"totals": {"covered_branches": True, "num_branches": 10, "percent_covered": 100.0}},
        {"totals": {"covered_branches": 9, "num_branches": 10, "percent_covered": True}},
    ],
)
def test_parse_branch_totals_rejects_malformed_reports(tmp_path: Path, payload: object) -> None:
    report = _write_report(tmp_path / "bad.json", payload)
    with pytest.raises(ValueError):
        parse_branch_totals(report)


def test_main_passes_at_or_above_floor_and_fails_below(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    passing = _write_report(
        tmp_path / "pass.json",
        {"totals": {"covered_branches": 950, "num_branches": 1000, "percent_covered": 97.0}},
    )
    assert main([str(passing), "--min-branch-pct", "95.0"]) == 0
    out = capsys.readouterr()
    assert "950/1000 (95.00%)" in out.out
    assert out.err == ""

    failing = _write_report(
        tmp_path / "fail.json",
        {"totals": {"covered_branches": 949, "num_branches": 1000, "percent_covered": 96.8}},
    )
    assert main([str(failing), "--min-branch-pct", "95.0"]) == 1
    out = capsys.readouterr()
    assert "FAIL: branch-only coverage 94.90% is below floor 95.00%" in out.err
