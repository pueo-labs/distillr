"""Tests for Web Desk answer reader, answer link routing, and paper capture provenance."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from distill.config import DistillConfig
from distill.web._helpers import resolve_search_result_target
from distill.web.server import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    lib = tmp_path / "library"
    cfg = DistillConfig(xai_api_key="test", distill_output_dir=lib)
    return TestClient(create_app(cfg), base_url="http://127.0.0.1:8000"), lib


def test_resolve_search_result_target_routes_answers_correctly():
    res = resolve_search_result_target("topics/ai/answers/which_checker_ask_Answer.md")
    assert res["url"] == "/topics/ai/answers/which_checker_ask"
    assert res["section"] == "Answer"
    assert res["topic"] == "ai"

    promoted = resolve_search_result_target(
        "topics/ai/answers/which_checker_ask/which_checker_ask_Insights.md"
    )
    assert promoted["url"] == "/topics/ai/answers/which_checker_ask"
    assert promoted["section"] == "Answer"


def test_paper_detail_and_topic_list_surface_capture_provenance(tmp_path: Path):
    client, lib = _make_client(tmp_path)
    pdir = lib / "topics" / "html-t" / "papers" / "sample-paper"
    pdir.mkdir(parents=True)
    (pdir / "metadata.json").write_text(
        json.dumps({"title": "Sample HTML Paper", "authors": ["A. Author"]}),
        encoding="utf-8",
    )
    (pdir / "sample_paper_Paper.md").write_text(
        '---\ntitle: "Sample HTML Paper"\n---\n\n- Capture Source: arxiv_html\n\n## 1 Intro\nBody.\n',
        encoding="utf-8",
    )
    (pdir / "paper-input-evidence.abc123.json").write_text(
        json.dumps(
            {
                "source_capture": "full_html",
                "html_converter": "LaTeXML 0.9",
                "html_fallback_reason": "",
            }
        ),
        encoding="utf-8",
    )

    # Also test fallback bullet parsing when sidecar is absent.
    pdir2 = lib / "topics" / "html-t" / "papers" / "bullet-only"
    pdir2.mkdir(parents=True)
    (pdir2 / "metadata.json").write_text(json.dumps({"title": "Bullet Only"}), encoding="utf-8")
    (pdir2 / "bullet_only_Paper.md").write_text(
        '---\ntitle: "Bullet Only"\n---\n\n- Capture Source: arxiv_html\n- HTML Converter: LaTeXML 0.8\n\n## 1 Intro\nText.\n',
        encoding="utf-8",
    )

    topic_resp = client.get("/topics/html-t")
    assert topic_resp.status_code == 200
    assert "arXiv HTML" in topic_resp.text

    detail_resp = client.get("/topics/html-t/papers/sample-paper")
    assert detail_resp.status_code == 200
    assert "arXiv HTML" in detail_resp.text
    assert "LaTeXML 0.9" in detail_resp.text

    detail2_resp = client.get("/topics/html-t/papers/bullet-only")
    assert detail2_resp.status_code == 200
    assert "arXiv HTML" in detail2_resp.text
    assert "LaTeXML 0.8" in detail2_resp.text


def test_answer_detail_renders_provenance_escapes_xss_and_confines_traversal(tmp_path: Path):
    client, lib = _make_client(tmp_path)
    adir = lib / "topics" / "qa-t" / "answers"
    adir.mkdir(parents=True)
    xss_q = '<script>alert("xss")</script>'
    answer_file = adir / "late_sec_ask_Answer.md"
    answer_file.write_text(
        "\n".join(
            [
                "---",
                f"title: {json.dumps(xss_q)}",
                'type: "answer"',
                'topic: "qa-t"',
                'source: "distill-answer"',
                f"question: {json.dumps(xss_q)}",
                f"retrieval_queries: {json.dumps([xss_q, 'alt variant'])}",
                'cited_sources: ["p1_Paper"]',
                'citation_origins: {"p1_Paper": "source"}',
                'citation_paths: {"p1_Paper": "topics/qa-t/papers/p1/p1_Paper.md"}',
                f"citation_sections: {json.dumps({'p1_Paper': '6 Methods <b>raw</b>'})}",
                'model: "qwen3.6:27b"',
                'prompt_id: "ask.v2"',
                'generated_at: "2026-12-22T18:00:00"',
                "---",
                "",
                "# Answer",
                "",
                "Grounded body [p1_Paper].",
            ]
        ),
        encoding="utf-8",
    )
    (adir / "late_sec_ask_Verify.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "verification_scope": "numeric-only",
                "mode": "warn",
                "checked": 1,
                "supported": 1,
                "unsupported": [],
                "insight": "late_sec_ask_Answer.md",
                "source": "(retrieved corpus excerpts)",
            }
        ),
        encoding="utf-8",
    )

    topic_resp = client.get("/topics/qa-t")
    assert topic_resp.status_code == 200
    assert "Answers (1)" in topic_resp.text
    assert "/topics/qa-t/answers/late_sec_ask" in topic_resp.text

    detail = client.get("/topics/qa-t/answers/late_sec_ask")
    assert detail.status_code == 200
    assert "alt variant" in detail.text
    assert "verified (1 claim)" in detail.text
    assert "6 Methods" in detail.text
    assert "/topics/qa-t/papers/p1" in detail.text
    assert '<script>alert("xss")</script>' not in detail.text
    assert "&lt;script&gt;" in detail.text
    assert "<b>raw</b>" not in detail.text

    assert client.get("/topics/qa-t/answers/missing").status_code == 404
    assert client.get("/topics/qa-t/answers/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/topics/no-such-topic/answers/late_sec_ask").status_code == 404


def test_answer_and_capture_edge_branches(tmp_path: Path):
    from distill.web._helpers import (
        load_paper_capture_info,
        parse_frontmatter_json_dict,
        parse_frontmatter_json_list,
    )

    client, lib = _make_client(tmp_path)

    # Frontmatter JSON helpers handle non-JSON, wrong types, and malformed input.
    assert parse_frontmatter_json_list("plain") == []
    assert parse_frontmatter_json_list("[invalid") == []
    assert parse_frontmatter_json_list('{"a": 1}') == []
    assert parse_frontmatter_json_list('["ok", 2, "yes"]') == ["ok", "yes"]
    assert parse_frontmatter_json_dict("plain") == {}
    assert parse_frontmatter_json_dict("{invalid") == {}
    assert parse_frontmatter_json_dict('["list"]') == {}
    assert parse_frontmatter_json_dict('{"k": "v", "n": 3, "drop": []}') == {"k": "v", "n": "3"}

    # Paper capture info handles missing dir, empty/corrupt sidecar, fallback reason, and pdf/unknown modes.
    assert load_paper_capture_info(lib / "missing", lib)["source_capture"] == ""
    pdir = lib / "topics" / "edge" / "papers" / "p-fb"
    pdir.mkdir(parents=True)
    (pdir / "paper-input-evidence.000.json").write_text("{corrupt", encoding="utf-8")
    (pdir / "paper-input-evidence.001.json").write_text(
        json.dumps({"source_capture": "full_pdf", "html_fallback_reason": "conversion_errors"}),
        encoding="utf-8",
    )
    info = load_paper_capture_info(
        pdir, lib, "- Capture Source: ignored\n- HTML Converter: LaTeXML 0.9\n"
    )
    assert info["source_capture"] == "full_pdf"
    assert info["label"] == "PDF"
    assert info["html_fallback_reason"] == "conversion_errors"
    assert info["html_converter"] == "LaTeXML 0.9"
    assert (
        load_paper_capture_info(pdir.parent / "other", lib, "- Capture Source: abstract_only\n")[
            "label"
        ]
        == "abstract only"
    )
    assert (
        load_paper_capture_info(pdir.parent / "other", lib, "- Capture Source: custom_mode\n")[
            "label"
        ]
        == "custom mode"
    )
    assert load_paper_capture_info(pdir.parent / "other", lib, "- Capture Source:\n")["label"] == ""
    assert (
        load_paper_capture_info(pdir.parent / "other", lib, "- HTML Converter:\n")["html_converter"]
        == ""
    )

    # Empty answer file is skipped in collection and returns 404 on detail route.
    adir = lib / "topics" / "edge" / "answers"
    adir.mkdir(parents=True)
    (adir / "empty_Answer.md").write_text("", encoding="utf-8")
    (adir / "dir_Answer.md").mkdir()
    (adir / "no_verify_Answer.md").write_text(
        '---\ntitle: "No Verify"\ncited_sources: []\n---\n\nBody.\n',
        encoding="utf-8",
    )
    # Non-matching topic answers/ dir returns 404 cleanly.
    assert client.get("/topics/edge/answers/empty").status_code == 404
    assert client.get("/topics/edge/answers/dir").status_code == 404
    assert client.get("/topics/edge/answers/no_verify").status_code == 200
    assert (
        resolve_search_result_target("topics/ai/answers/note.md")["url"]
        == "/topics/ai/answers/note"
    )
    topic_resp = client.get("/topics/edge")
    assert topic_resp.status_code == 200
    assert "No Verify" in topic_resp.text
