"""Tests for the deterministic Citation Impact & Selective-Refresh Report ($0 spend)."""

from __future__ import annotations

import json
from pathlib import Path

from distill.config import DistillConfig
from distill.library.insights import insight_content_sha256
from distill.pipeline.impact import (
    build_impact_report,
    impact_report_to_dict,
    render_impact_report_markdown,
)
from distill.prompts.registry import PROMPT_IDS


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_build_impact_report_identifies_high_priority_blast_radius(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")

    # 1. Clean verified paper -> not at risk
    clean_md = (
        f'---\ntitle: "Clean Paper"\nprompt_id: "{PROMPT_IDS["analysis.paper"]}"\n---\nBody.\n'
    )
    clean_path = config.topic_dir("ai") / "papers" / "clean" / "clean_Insights.md"
    _write(clean_path, clean_md)
    _write(
        clean_path.with_name("clean_Verify.json"),
        json.dumps(
            {
                "status": "verified",
                "content_sha256": insight_content_sha256(clean_md),
                "flagged_claims": [],
            }
        ),
    )

    # 2. Flagged paper cited by synthesis + answer -> high priority
    flagged_md = (
        '---\ntitle: "Flagged Study"\nprompt_id: "legacy.v0"\n'
        "caption_text_coverage: partial\n---\nClaims 99%.\n"
    )
    flagged_path = config.topic_dir("ai") / "papers" / "bad" / "bad_Insights.md"
    _write(flagged_path, flagged_md)
    _write(
        flagged_path.with_name("bad_Verify.json"),
        json.dumps(
            {
                "status": "flagged",
                "content_sha256": insight_content_sha256(flagged_md),
                "flagged_claims": [{"claim": "99%"}],
            }
        ),
    )
    _write(
        config.topic_dir("ai") / "ai_Topic_Synthesis.md",
        "# Synthesis\n\nDepends on [[bad_Insights]] and [[clean_Insights]].\n",
    )
    _write(
        config.topic_dir("ai") / "answers" / "q_Answer.md",
        "# Answer\n\nCites [[bad_Insights]].\n",
    )

    # 3. Invalid sidecar uncited source -> at risk, not high priority
    bad_json_path = config.topic_dir("ai") / "papers" / "corrupt" / "corrupt_Insights.md"
    _write(bad_json_path, '---\ntitle: "Corrupt Sidecar"\n---\nBody.\n')
    _write(bad_json_path.with_name("corrupt_Verify.json"), "{broken")

    report = build_impact_report(config, topic="all")
    assert report.total_sources == 3
    assert report.at_risk_sources == 2
    assert report.high_priority_sources == 1
    assert report.affected_downstream_artifacts == (
        "topics/ai/ai_Topic_Synthesis.md",
        "topics/ai/answers/q_Answer.md",
    )
    assert report.entries[0].source_id == "bad"
    assert "flagged (1)" in report.entries[0].reasons
    assert "stale-prompt" in report.entries[0].reasons
    assert "partial-captions" in report.entries[0].reasons

    md = render_impact_report_markdown(report)
    assert "# Citation Impact Report (all)" in md
    assert "Flagged Study" in md
    assert "topics/ai/ai_Topic_Synthesis.md" in md

    payload = impact_report_to_dict(report)
    assert payload["scope"] == "all"
    summary = payload["summary"]
    assert isinstance(summary, dict)
    assert summary["high_priority_sources"] == 1


def test_build_impact_report_clean_corpus(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")
    report = build_impact_report(config, topic="empty")
    assert report.entries == ()
    md = render_impact_report_markdown(report)
    assert "No flagged, invalid, stale, or partial-coverage sources found in scope." in md
