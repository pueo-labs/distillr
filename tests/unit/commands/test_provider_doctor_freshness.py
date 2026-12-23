"""CLI tests for catalog freshness warnings in provider list and doctor (#78)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from distill import cli
from distill.commands._doctor_report import (
    _doctor_catalog_freshness_warnings,
    _render_catalog_freshness_section,
)
from distill.llm.provider_catalog import CatalogFreshness, CatalogNotice

runner = CliRunner()


def test_provider_list_surfaces_stale_catalog_and_upcoming_notices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('name = "distillr"\n', encoding="utf-8")

    stale = CatalogFreshness(
        provider="openrouter",
        verified_on="2026-10-06",
        age_days=77,
        stale=True,
        stale_after_days=30,
        source="https://openrouter.ai/models",
    )
    notice = CatalogNotice(
        kind="pricing_change",
        provider="gemini",
        model="gemini-4-*",
        effective_date="2027-01-12",
        days_until=21,
        message="Gemini 4 cache writes carry a 1.25x input multiplier.",
    )

    with (
        patch("distill.commands.provider.catalog_freshness_status", return_value=stale),
        patch("distill.commands.provider.stale_provider_catalogs", return_value=[stale]),
        patch("distill.commands.provider.upcoming_catalog_notices", return_value=[notice]),
    ):
        text_all = runner.invoke(cli.app, ["provider", "list"])
        assert text_all.exit_code == 0, text_all.output
        assert "Stale pricing catalogs (>30d): openrouter (77d)" in text_all.output

        json_all = runner.invoke(cli.app, ["--json", "provider", "list"])
        assert json_all.exit_code == 0, json_all.output
        rows = json.loads(json_all.stdout)["data"]["providers"]
        assert rows[0]["catalog_freshness"]["age_days"] == 77

        text_one = runner.invoke(cli.app, ["provider", "list", "gemini"])
        assert text_one.exit_code == 0, text_one.output
        assert "(stale: 77d old; >30d)" in text_one.output
        assert "Notice (2027-01-12, in 21d)" in text_one.output

        json_one = runner.invoke(cli.app, ["--json", "provider", "list", "gemini"])
        assert json_one.exit_code == 0, json_one.output
        data = json.loads(json_one.stdout)["data"]
        assert data["catalog_freshness"]["stale"] is True
        assert data["upcoming_notices"][0]["effective_date"] == "2027-01-12"


def test_doctor_catalog_freshness_helpers_and_empty_noop(
    capsys: pytest.CaptureFixture[str],
) -> None:
    warnings = _doctor_catalog_freshness_warnings(as_of=date(2026, 12, 22))
    assert any("openrouter" in w and "77d old" in w for w in warnings)
    assert any("gemini-4-*" in w and "2027-01-12" in w for w in warnings)

    with patch(
        "distill.commands._doctor_report._doctor_catalog_freshness_warnings", return_value=[]
    ):
        _render_catalog_freshness_section(as_of=date(2027, 2, 1))
    assert capsys.readouterr().out == ""

    _render_catalog_freshness_section(as_of=date(2026, 12, 22))
    rendered = capsys.readouterr().out
    assert "Catalog Freshness" in rendered
    assert "openrouter" in rendered
