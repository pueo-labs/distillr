"""Offline regression checks for synchronized repository toolchain pins."""

from __future__ import annotations

from scripts.check_uv_pins import check_pins_consistent, collect_uv_pins


def test_all_uv_pins_match_and_uv_build_covers_pinned_version() -> None:
    pins = collect_uv_pins()
    assert len(pins) == 8
    pinned, errors = check_pins_consistent()
    assert errors == []
    assert all(ver == pinned for ver in pins.values())
