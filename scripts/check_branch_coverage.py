"""Enforce a minimum branch-only coverage percentage from a coverage.py JSON report.

pytest-cov's ``--cov-fail-under`` gates the combined statement + branch total.
This script enforces the separate 1.0 branch-only coverage floor without
weakening or replacing the combined gate.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast


def parse_branch_totals(report_path: Path) -> tuple[int, int, float, float]:
    """Return ``(covered_branches, num_branches, branch_pct, combined_pct)``."""
    raw: object = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Coverage report {report_path} is not a JSON object")
    data = cast("dict[str, object]", raw)
    totals_obj = data.get("totals")
    if not isinstance(totals_obj, dict):
        raise ValueError(f"Coverage report {report_path} is missing 'totals'")
    totals = cast("dict[str, object]", totals_obj)
    covered = totals.get("covered_branches")
    total = totals.get("num_branches")
    combined = totals.get("percent_covered")
    if (
        isinstance(covered, bool)
        or not isinstance(covered, int)
        or isinstance(total, bool)
        or not isinstance(total, int)
        or total <= 0
        or covered < 0
        or covered > total
        or isinstance(combined, bool)
        or not isinstance(combined, int | float)
    ):
        raise ValueError(f"Coverage report {report_path} has invalid branch totals")
    branch_pct = (covered / total) * 100.0
    return covered, total, branch_pct, float(combined)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify branch-only coverage meets the configured floor."
    )
    parser.add_argument(
        "report",
        type=Path,
        help="Path to coverage.py JSON report (from --cov-report=json:...).",
    )
    parser.add_argument(
        "--min-branch-pct",
        type=float,
        default=95.0,
        help="Minimum required branch-only coverage percentage (default: 95.0).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    covered, total, branch_pct, combined_pct = parse_branch_totals(args.report)
    summary = (
        f"Branch-only coverage: {covered}/{total} ({branch_pct:.2f}%) "
        f"[floor: {args.min_branch_pct:.2f}%; combined: {combined_pct:.2f}%]"
    )
    sys.stdout.write(summary + "\n")
    if branch_pct + 1e-9 < args.min_branch_pct:
        sys.stderr.write(
            f"FAIL: branch-only coverage {branch_pct:.2f}% is below floor "
            f"{args.min_branch_pct:.2f}%\n"
        )
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
