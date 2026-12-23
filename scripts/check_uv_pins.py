"""Check that all repository ``uv`` version pins stay synchronized.

Usage:
    python scripts/check_uv_pins.py --check          # offline consistency check
    python scripts/check_uv_pins.py --check-latest   # also compare against PyPI latest
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (".github/workflows/ci.yml", re.compile(r'^\s*UV_VERSION:\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M)),
    (
        ".github/workflows/mutation.yml",
        re.compile(r'^\s*UV_VERSION:\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M),
    ),
    (
        ".github/workflows/performance-evidence.yml",
        re.compile(r'^\s*UV_VERSION:\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M),
    ),
    (
        ".github/workflows/publish.yml",
        re.compile(r'^\s*version:\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M),
    ),
    (
        ".github/workflows/user-experience-evidence.yml",
        re.compile(r'^\s*UV_VERSION:\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M),
    ),
    ("Dockerfile", re.compile(r"ghcr\.io/astral-sh/uv:([0-9]+\.[0-9]+\.[0-9]+)")),
    ("scripts/install.sh", re.compile(r'^UV_VERSION="([0-9]+\.[0-9]+\.[0-9]+)"', re.M)),
    ("scripts/install.ps1", re.compile(r'^\$UvVersion\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M)),
)
_UV_BUILD_UPPER_RE = re.compile(r'"uv_build>=([0-9.]+),<([0-9.]+)"')


def _parse_version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def collect_uv_pins(repo_root: Path = ROOT) -> dict[str, str]:
    """Return ``{relative_path: pinned_version}`` for every tracked ``uv`` pin."""
    pins: dict[str, str] = {}
    for rel_path, pattern in PIN_PATTERNS:
        content = (repo_root / rel_path).read_text(encoding="utf-8")
        match = pattern.search(content)
        if match is None:
            raise ValueError(f"Missing uv version pin in {rel_path}")
        pins[rel_path] = match.group(1)
    return pins


def check_pins_consistent(repo_root: Path = ROOT) -> tuple[str, list[str]]:
    """Verify every pin matches and ``pyproject.toml`` ``uv_build`` covers it."""
    pins = collect_uv_pins(repo_root)
    unique = sorted(set(pins.values()))
    errors: list[str] = []
    if len(unique) != 1:
        detail = ", ".join(f"{path}={ver}" for path, ver in sorted(pins.items()))
        errors.append(f"uv pins disagree: {detail}")
    pinned = unique[-1]

    pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    build_match = _UV_BUILD_UPPER_RE.search(pyproject)
    if build_match is None:
        errors.append("Missing uv_build version range in pyproject.toml")
    else:
        lower, upper = build_match.group(1), build_match.group(2)
        if not (_parse_version(lower) <= _parse_version(pinned) < _parse_version(upper)):
            errors.append(
                f"pyproject.toml uv_build range >={lower},<{upper} does not cover uv {pinned}"
            )
    return pinned, errors


def fetch_latest_uv_version() -> str:
    """Query PyPI JSON API for the current ``uv`` release (explicit opt-in only)."""
    with urllib.request.urlopen("https://pypi.org/pypi/uv/json", timeout=15) as resp:  # nosec B310
        data = json.loads(resp.read().decode("utf-8"))
    return str(data["info"]["version"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify uv pin consistency across the repo.")
    parser.add_argument("--check", action="store_true", help="Check offline pin consistency.")
    parser.add_argument(
        "--check-latest",
        action="store_true",
        help="Also query PyPI and fail if the pinned uv version is behind latest.",
    )
    args = parser.parse_args(argv)
    if not args.check and not args.check_latest:
        parser.error("pass --check or --check-latest")

    pinned, errors = check_pins_consistent()
    if args.check_latest:
        latest = fetch_latest_uv_version()
        if _parse_version(pinned) < _parse_version(latest):
            errors.append(f"pinned uv {pinned} is behind latest PyPI release {latest}")

    if errors:
        for err in errors:
            sys.stderr.write(f"ERROR: {err}\n")
        return 1
    sys.stdout.write(f"uv pins consistent at {pinned}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
