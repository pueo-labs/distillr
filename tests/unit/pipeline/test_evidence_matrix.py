"""Tests for the deterministic Living Evidence Matrix ($0 spend)."""

from __future__ import annotations

import json
from pathlib import Path

from distill.config import DistillConfig
from distill.library.insights import insight_content_sha256
from distill.pipeline.evidence_matrix import (
    build_evidence_matrix,
    evidence_matrix_to_dict,
    render_evidence_matrix_markdown,
)
from distill.prompts.registry import PROMPT_IDS


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_build_evidence_matrix_across_topics_and_sidecar_states(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")

    # 1. Verified paper in topic-a
    paper_md = (
        f'---\ntitle: "Verified Paper"\npublished: "2026-10-01"\n'
        f'prompt_id: "{PROMPT_IDS["analysis.paper"]}"\n---\n\n# Summary\nResult is 42.\n'
    )
    paper_path = config.topic_dir("topic-a") / "papers" / "p1" / "p1_Insights.md"
    _write(paper_path, paper_md)
    _write(
        paper_path.with_name("p1_Verify.json"),
        json.dumps(
            {
                "status": "verified",
                "content_sha256": insight_content_sha256(paper_md),
                "flagged_claims": [],
            }
        ),
    )

    # 2. Flagged video with partial captions and stale prompt in topic-b
    video_md = (
        '---\nvideo_title: "Flagged Talk | Part 1"\nupload_date: "20261201"\n'
        'prompt_id: "legacy.prompt.v0"\ncaption_text_coverage: partial\n'
        "caption_duration_known: true\n---\n\n# Summary\nClaims 99% speedup.\n"
    )
    video_path = (
        config.topic_dir("topic-b") / "channels" / "ch1" / "videos" / "v1" / "v1_Insights.md"
    )
    _write(video_path, video_md)
    _write(
        video_path.with_name("v1_Verify.json"),
        json.dumps(
            {
                "status": "flagged",
                "content_sha256": insight_content_sha256(video_md),
                "flagged_claims": [{"claim": "99% speedup"}],
            }
        ),
    )

    # 3. Unchecked site page in topic-b
    site_md = '---\ntitle: "Docs Page"\ndate: "2026-12-10"\n---\n\n# Notes\nPlain.\n'
    site_path = config.topic_dir("topic-b") / "sites" / "s1" / "pages" / "pg1" / "pg1_Insights.md"
    _write(site_path, site_md)

    # 4. Invalid sidecar (corrupt JSON) on local doc in topic-a
    local_md = '---\ntitle: "Local PDF"\n---\n\n# Body\nContent.\n'
    local_path = config.topic_dir("topic-a") / "local" / "doc1" / "doc1_Insights.md"
    _write(local_path, local_md)
    _write(local_path.with_name("doc1_Verify.json"), "{not-valid-json")

    # Synthesis citing p1_Insights so cited_by_count > 0 is exercised
    _write(
        config.topic_dir("topic-a") / "topic-a_Topic_Synthesis.md",
        "# Synthesis\n\nBuilds on [[p1_Insights]].\n",
    )

    matrix = build_evidence_matrix(config, topic="all")
    assert len(matrix.rows) == 4
    assert matrix.verified_count == 1
    assert matrix.flagged_count == 1
    assert matrix.unchecked_count == 1
    assert matrix.invalid_count == 1
    assert matrix.partial_coverage_count == 1
    assert matrix.stale_prompt_count == 1

    by_id = {r.source_id: r for r in matrix.rows}
    assert by_id["p1"].cited_by_count == 1
    assert by_id["v1"].cited_by_count == 0

    md = render_evidence_matrix_markdown(matrix)
    assert "# Evidence Matrix (all)" in md
    assert "| Cited By |" in md
    assert "Verified Paper" in md
    assert "Flagged Talk \\| Part 1" in md
    assert "partial (dur)" in md

    payload = evidence_matrix_to_dict(matrix)
    assert payload["scope"] == "all"
    summary = payload["summary"]
    assert isinstance(summary, dict)
    assert summary["total_sources"] == 4
    assert summary["flagged"] == 1


def test_build_evidence_matrix_empty_topic(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")
    matrix = build_evidence_matrix(config, topic="nonexistent")
    assert matrix.rows == ()
    md = render_evidence_matrix_markdown(matrix)
    assert "No captured insight artifacts found in scope." in md


def test_evidence_matrix_edge_sidecar_states_and_source_types(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")
    tdir = config.topic_dir("edge")

    # Non-dict JSON sidecar -> invalid; custom frontmatter source_type fallback
    doc_a = '---\ntitle: "Doc A"\nsource_type: "transcript"\n---\nBody A.\n'
    path_a = tdir / "custom" / "a" / "a_Insights.md"
    _write(path_a, doc_a)
    _write(path_a.with_name("a_Verify.json"), "[1, 2, 3]")

    # Hash mismatch sidecar -> invalid
    doc_b = '---\ntitle: "Doc B"\n---\nBody B.\n'
    path_b = tdir / "custom" / "b" / "b_Insights.md"
    _write(path_b, doc_b)
    _write(
        path_b.with_name("b_Verify.json"),
        json.dumps({"status": "verified", "content_sha256": "0" * 64}),
    )

    # Unknown status with unsupported_count=0 -> unchecked; unsupported_count=2 -> flagged
    doc_c = '---\ntitle: "Doc C"\ncaption_duration_known: false\n---\nBody C.\n'
    path_c = tdir / "custom" / "c" / "c_Insights.md"
    _write(path_c, doc_c)
    _write(
        path_c.with_name("c_Verify.json"),
        json.dumps({"status": "pending", "unsupported_count": 0}),
    )

    doc_d = '---\ntitle: "Doc D"\n---\nBody D.\n'
    path_d = tdir / "custom" / "d" / "d_Insights.md"
    _write(path_d, doc_d)
    _write(
        path_d.with_name("d_Verify.json"),
        json.dumps({"status": "ok", "unsupported_count": 2}),
    )

    # Oversized sidecar -> read_confined_text returns None -> invalid
    doc_e = '---\ntitle: "Doc E"\n---\nBody E.\n'
    path_e = tdir / "custom" / "e" / "e_Insights.md"
    _write(path_e, doc_e)
    _write(path_e.with_name("e_Verify.json"), "x" * 600_000)

    matrix = build_evidence_matrix(config, topic="edge")
    by_id = {row.source_id: row for row in matrix.rows}
    assert by_id["a"].verification_status == "invalid"
    assert by_id["a"].source_type == "transcript"
    assert by_id["b"].verification_status == "invalid"
    assert by_id["c"].verification_status == "unchecked"
    assert by_id["c"].caption_duration_known is False
    assert by_id["d"].verification_status == "flagged"
    assert by_id["d"].flagged_claims == 2
    assert by_id["e"].verification_status == "invalid"


def test_evidence_matrix_parses_canonical_v3_verify_sidecars(tmp_path: Path) -> None:
    config = DistillConfig(distill_output_dir=tmp_path / "library")
    tdir = config.topic_dir("v3")

    # 1. Canonical v3 verified sidecar
    ok_md = '---\ntitle: "V3 Verified"\n---\nBody with 42%.\n'
    ok_path = tdir / "papers" / "v3ok" / "v3ok_Insights.md"
    _write(ok_path, ok_md)
    _write(
        ok_path.with_name("v3ok_Verify.json"),
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "insight": ok_path.name,
                "insight_sha256": insight_content_sha256(ok_md),
                "checked": 1,
                "supported": 1,
                "unsupported": [],
                "entailment": None,
            }
        ),
    )

    # 2. Canonical v3 flagged sidecar
    flag_md = '---\ntitle: "V3 Flagged"\n---\nBody with 99%.\n'
    flag_path = tdir / "papers" / "v3flag" / "v3flag_Insights.md"
    _write(flag_path, flag_md)
    _write(
        flag_path.with_name("v3flag_Verify.json"),
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "insight": flag_path.name,
                "insight_sha256": insight_content_sha256(flag_md),
                "checked": 1,
                "supported": 0,
                "unsupported": [{"token": "99%", "kind": "percent", "context": "not in source"}],
                "entailment": None,
            }
        ),
    )

    # 3. Canonical v3 mismatched SHA -> invalid
    bad_md = '---\ntitle: "V3 Mismatch"\n---\nBody.\n'
    bad_path = tdir / "papers" / "v3bad" / "v3bad_Insights.md"
    _write(bad_path, bad_md)
    _write(
        bad_path.with_name("v3bad_Verify.json"),
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "insight": bad_path.name,
                "insight_sha256": "0" * 64,
                "checked": 1,
                "supported": 1,
                "unsupported": [],
                "entailment": None,
            }
        ),
    )

    # 4. Canonical v3 zero-checked -> unchecked
    zero_md = '---\ntitle: "V3 Zero"\n---\nBody.\n'
    zero_path = tdir / "papers" / "v3zero" / "v3zero_Insights.md"
    _write(zero_path, zero_md)
    _write(
        zero_path.with_name("v3zero_Verify.json"),
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "insight": zero_path.name,
                "insight_sha256": insight_content_sha256(zero_md),
                "checked": 0,
                "supported": 0,
                "unsupported": [],
                "entailment": None,
            }
        ),
    )

    matrix = build_evidence_matrix(config, topic="v3")
    by_id = {row.source_id: row for row in matrix.rows}
    assert by_id["v3ok"].verification_status == "verified"
    assert by_id["v3flag"].verification_status == "flagged"
    assert by_id["v3flag"].flagged_claims == 1
    # Fail-closed discover_insights excludes mismatched v3 sidecars; also verify direct helper
    assert "v3bad" not in by_id
    assert by_id["v3zero"].verification_status == "unchecked"

    from distill.pipeline.evidence_matrix import _canonical_sidecar_status

    assert _canonical_sidecar_status(
        {
            "schema_version": 3,
            "mode": "warn",
            "insight": "v3bad_Insights.md",
            "insight_sha256": "0" * 64,
            "checked": 1,
            "supported": 1,
            "unsupported": [],
            "entailment": None,
        },
        insight_content_sha256(bad_md),
    ) == ("invalid", 0)
