from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from distill.library import Library
from distill.web._helpers import (
    confine_subdir,
    estimate_reading_stats,
    format_authors,
    load_verify_summary,
    read_web_json,
    resolve_search_result_target,
    safe_http_url,
)
from distill.web.server import create_app
from distill.web.theme import Theme, ThemeCollection
from distill.web.theme_ui import appearance_controls


def _seed_full_topic(config):
    lib = Library(config)
    lib.add_channel("ai", "https://www.youtube.com/@Lab", "Lab")

    topic_dir = config.topic_dir("ai")
    topic_dir.mkdir(parents=True, exist_ok=True)
    (topic_dir / "topic_synthesis.md").write_text(
        "---\ntype: synthesis\n---\n# AI Synthesis\n\n## Findings\n\nBitemporal graphs improve recall.\n",
        encoding="utf-8",
    )
    (topic_dir / "report.md").write_text(
        "# AI Deep Report\n\n## Scope\n\nDetailed corpus analysis.\n",
        encoding="utf-8",
    )
    (topic_dir / "brief.md").write_text(
        "# AI Brief\n\n## Highlights\n\nQuick summary.\n",
        encoding="utf-8",
    )

    # Paper with verified sidecar + authors list > 4
    paper_dir = config.papers_dir("ai") / "paper-credal"
    paper_dir.mkdir(parents=True, exist_ok=True)
    (paper_dir / "metadata.json").write_text(
        json.dumps(
            {
                "title": "Credal Bounds Paper",
                "authors": ["A. One", "B. Two", "C. Three", "D. Four", "E. Five"],
                "published": "2026-11-10",
                "arxiv_id": "2611.00001",
                "url": "https://arxiv.org/abs/2611.00001",
            }
        ),
        encoding="utf-8",
    )
    (paper_dir / "paper.md").write_text("# Source Paper\n\nCredal bounds body.", encoding="utf-8")
    (paper_dir / "insights.md").write_text(
        "---\ntype: insights\n---\n# Paper Insights\n\nCredal bounds key claim.",
        encoding="utf-8",
    )
    (paper_dir / "verify.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "checked": 5,
                "supported": 5,
                "unsupported": [],
                "entailment": None,
            }
        ),
        encoding="utf-8",
    )

    # Site + page with flagged sidecar + site synthesis
    site_dir = config.sites_dir("ai") / "docs.example.org"
    page_dir = site_dir / "pages" / "guide"
    page_dir.mkdir(parents=True, exist_ok=True)
    (site_dir / "manifest.json").write_text(
        json.dumps({"seed_url": "https://docs.example.org/"}),
        encoding="utf-8",
    )
    (site_dir / "synthesis.md").write_text(
        "# Docs Site Synthesis\n\nOverview of docs.",
        encoding="utf-8",
    )
    (page_dir / "metadata.json").write_text(
        json.dumps(
            {
                "title": "Temporal Query Guide",
                "url": "https://docs.example.org/guide",
            }
        ),
        encoding="utf-8",
    )
    (page_dir / "content.md").write_text(
        "# Temporal Query Guide\n\nQuerying historical snapshots.",
        encoding="utf-8",
    )
    (page_dir / "insights.md").write_text(
        "# Guide Insights\n\nSnapshots prevent silent overwrite.",
        encoding="utf-8",
    )
    (page_dir / "verify.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "checked": 2,
                "supported": 1,
                "unsupported": [
                    {"token": "99%", "kind": "percent", "context": "Not in page source"}
                ],
                "entailment": None,
            }
        ),
        encoding="utf-8",
    )
    # Stray non-dir file inside sites/papers/pages to exercise skip branches
    (config.sites_dir("ai") / "note.txt").write_text("ignore", encoding="utf-8")
    (site_dir / "pages" / "note.txt").write_text("ignore", encoding="utf-8")
    (config.papers_dir("ai") / "note.txt").write_text("ignore", encoding="utf-8")


def test_helpers_cover_confinement_authors_urls_reading_and_verify(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    child = base / "valid-slug"
    child.mkdir()
    assert confine_subdir(base, "valid-slug") == child.resolve()

    for bad in ("", ".", "..", "a/b", "a\\b", "a\x00b"):
        with pytest.raises(HTTPException) as exc:
            confine_subdir(base, bad)
        assert exc.value.status_code == 404

    # Symlink escaping base directory must raise 404
    outside = tmp_path / "outside"
    outside.mkdir()
    escape_link = base / "escape"
    try:
        escape_link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pass
    else:
        with pytest.raises(HTTPException) as exc:
            confine_subdir(base, "escape")
        assert exc.value.status_code == 404

    assert read_web_json(base / "missing.json", tmp_path) == {}
    (base / "list.json").write_text("[]", encoding="utf-8")
    assert read_web_json(base / "list.json", tmp_path) == {}
    (base / "bad.json").write_text("{bad", encoding="utf-8")
    assert read_web_json(base / "bad.json", tmp_path) == {}

    assert format_authors(["A", "B", "C", "D", "E"], limit=3) == "A, B, C +2 more"
    assert format_authors(["A", " ", "B"], limit=4) == "A, B"
    assert format_authors("  Single Author  ") == "Single Author"
    assert format_authors(123) == ""

    assert safe_http_url("https://example.org/a") == "https://example.org/a"
    assert safe_http_url("javascript:alert(1)") == ""
    assert safe_http_url(42) == ""

    assert estimate_reading_stats("") == {"words": 0, "minutes": 0}
    assert estimate_reading_stats("---\ntitle: x\n---\n\n") == {"words": 0, "minutes": 0}
    stats = estimate_reading_stats("word " * 450)
    assert stats["words"] == 450
    assert stats["minutes"] == 3

    # Verify sidecar states: missing, malformed, unchecked (0 checked), flagged, verified
    assert load_verify_summary(child, tmp_path) is None
    (child / "verify.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    assert load_verify_summary(child, tmp_path) is None
    (child / "verify.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "checked": 0,
                "supported": 0,
                "unsupported": [],
                "entailment": None,
            }
        ),
        encoding="utf-8",
    )
    assert load_verify_summary(child, tmp_path)["status"] == "unchecked"


def test_resolve_search_result_target_covers_all_corpus_shapes():
    assert resolve_search_result_target("outside/file.md")["url"] == "/topics"
    assert (
        resolve_search_result_target("topics/ai/channels/Lab/videos/vid-1/insights.md")["url"]
        == "/topics/ai/channels/Lab/videos/vid-1"
    )
    assert (
        resolve_search_result_target("topics/ai/channels/Lab/synthesis.md")["url"]
        == "/topics/ai/channels/Lab#view=synthesis"
    )
    assert (
        resolve_search_result_target("topics/ai/papers/p-1/paper.md")["url"]
        == "/topics/ai/papers/p-1"
    )
    assert (
        resolve_search_result_target("topics/ai/sites/docs.org/pages/intro/content.md")["url"]
        == "/topics/ai/sites/docs.org/pages/intro"
    )
    assert (
        resolve_search_result_target("topics/ai/sites/docs.org/synthesis.md")["url"]
        == "/topics/ai/sites/docs.org"
    )
    assert resolve_search_result_target("topics/ai/brief.md")["url"] == "/topics/ai#view=brief"
    assert resolve_search_result_target("topics/ai/report.md")["url"] == "/topics/ai#view=report"
    assert (
        resolve_search_result_target("topics/ai/topic_synthesis.md")["url"]
        == "/topics/ai#view=synthesis"
    )


def test_paper_site_report_and_search_routes(config):
    _seed_full_topic(config)
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")

    # Topic detail exposes Report tab and clickable paper/site links
    topic_resp = client.get("/topics/ai")
    assert topic_resp.status_code == 200
    assert "AI Deep Report" in topic_resp.text
    assert "/topics/ai/papers/paper-credal" in topic_resp.text
    assert "/topics/ai/sites/docs.example.org" in topic_resp.text
    assert "verified (5)" in topic_resp.text

    # Paper reader + 404 on missing/traversal
    paper_resp = client.get("/topics/ai/papers/paper-credal")
    assert paper_resp.status_code == 200
    assert "Credal Bounds Paper" in paper_resp.text
    assert "A. One, B. Two, C. Three, D. Four +1 more" in paper_resp.text
    assert "verified (5 claims)" in paper_resp.text
    assert client.get("/topics/ai/papers/does-not-exist").status_code == 404
    assert client.get("/topics/ai/papers/..%2Fsecret").status_code == 404

    # Site detail + page detail + 404 guards
    site_resp = client.get("/topics/ai/sites/docs.example.org")
    assert site_resp.status_code == 200
    assert "Temporal Query Guide" in site_resp.text
    assert "Docs Site Synthesis" in site_resp.text
    assert "/topics/ai/sites/docs.example.org/pages/guide" in site_resp.text
    assert client.get("/topics/ai/sites/missing.example").status_code == 404

    page_resp = client.get("/topics/ai/sites/docs.example.org/pages/guide")
    assert page_resp.status_code == 200
    assert "Temporal Query Guide" in page_resp.text
    assert "1 flagged claim" in page_resp.text
    assert "Not in page source" in page_resp.text
    assert client.get("/topics/ai/sites/docs.example.org/pages/missing").status_code == 404

    # Empty site pages dir branch
    empty_site = config.sites_dir("ai") / "empty.example"
    empty_site.mkdir(parents=True, exist_ok=True)
    assert client.get("/topics/ai/sites/empty.example").status_code == 200

    # Search HTML + JSON API (matching, topic filter, kind filter, nonexistent topic, empty, invalid)
    assert client.get("/search").status_code == 200
    html_search = client.get("/search", params={"q": "credal"})
    assert html_search.status_code == 200
    assert "Credal Bounds Paper" in html_search.text
    assert "/topics/ai/papers/paper-credal" in html_search.text

    api_resp = client.get("/api/search", params={"q": "credal", "topic": "ai", "kind": "paper"})
    assert api_resp.status_code == 200
    payload = api_resp.json()
    assert len(payload["results"]) == 1
    assert payload["results"][0]["label"] == "Credal Bounds Paper"

    # Nonexistent topic returns empty cleanly
    miss_topic = client.get("/api/search", params={"q": "credal", "topic": "nonexistent"})
    assert miss_topic.status_code == 200
    assert miss_topic.json()["results"] == []

    # Over-length query fails cleanly with 400
    long_resp = client.get("/api/search", params={"q": "x" * 5000})
    assert long_resp.status_code == 400
    assert long_resp.json()["error"]


def test_search_on_empty_library_and_theme_ui_single_variant(config, monkeypatch):
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")
    assert client.get("/api/search", params={"q": "anything"}).json()["results"] == []

    # Single-variant ThemeCollection skips empty variant group cleanly
    dark_only = ThemeCollection(
        (
            Theme(
                name="Solo Dark",
                slug="solo-dark",
                variant="dark",
                colors={"bg": "#111111", "surface": "#222222"},
            ),
        )
    )
    html = appearance_controls(dark_only)
    assert "Dark palettes" in html
    assert "Light palettes" not in html

    # Fail-soft nav_topics when Library.get_topics raises
    monkeypatch.setattr(
        Library, "get_topics", lambda _self: (_ for _ in ()).throw(OSError("disk error"))
    )
    resp = client.get("/costs")
    assert resp.status_code == 200


def test_web_edge_branches_for_topics_and_server_helpers(config):
    from distill.web.server import _is_loopback_host_header, _split_host_header

    lib = Library(config)
    lib.add_channel("empty-topic", "https://www.youtube.com/@Empty", "Empty")
    # Video dir without insights + site without pages dir + non-dir entries
    vdir = config.videos_dir("empty-topic", "Empty")
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "file.txt").write_text("x", encoding="utf-8")
    (vdir / "no-insights").mkdir()
    site_no_pages = config.sites_dir("empty-topic") / "plain.example"
    site_no_pages.mkdir(parents=True, exist_ok=True)
    papers_dir = config.papers_dir("empty-topic")
    papers_dir.mkdir(parents=True, exist_ok=True)
    (papers_dir / "file.txt").write_text("x", encoding="utf-8")

    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")
    resp = client.get("/topics/empty-topic")
    assert resp.status_code == 200
    assert "plain.example" in resp.text

    # Host header edge cases (IPv6 bracket errors, zone id, extra colons)
    assert _split_host_header("[]") is None
    assert _split_host_header("[::1]:8000") == ("::1", "8000")
    assert _is_loopback_host_header("[fe80::1%25eth0]:8899") is False
    assert _is_loopback_host_header("localhost:70000") is False


def test_url_encoding_non_string_urls_and_topics_empty_branches(config):
    import shutil

    from distill.commands.dashboard import render_dashboard_html
    from distill.pipeline.dashboard_data import dashboard_snapshot

    lib = Library(config)
    lib.add_channel("bare", "https://www.youtube.com/@aiml", "AI & ML #1")
    empty_site = config.sites_dir("bare") / "empty.example"
    empty_site.mkdir(parents=True, exist_ok=True)

    vid_dir = config.videos_dir("bare", "AI & ML #1") / "vid-nonstring"
    vid_dir.mkdir(parents=True, exist_ok=True)
    (vid_dir / "metadata.json").write_text(
        json.dumps({"title": "Edge Case Video", "url": 12345}),
        encoding="utf-8",
    )

    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")
    # Topic with no papers dir, empty site (no pages dir), and special-char channel name
    topic_resp = client.get("/topics/bare")
    assert topic_resp.status_code == 200
    assert "/topics/bare/channels/AI%20%26%20ML%20%231" in topic_resp.text

    # Channel without videos dir on a second channel exercises 27->25
    lib.add_channel("bare", "https://www.youtube.com/@novids", "NoVids")
    novids_dir = config.videos_dir("bare", "NoVids")
    if novids_dir.exists():
        shutil.rmtree(novids_dir)
    assert client.get("/topics/bare").status_code == 200

    # Video detail handles non-string metadata url safely (no HTTP 500)
    vid_resp = client.get("/topics/bare/channels/AI%20%26%20ML%20%231/videos/vid-nonstring")
    assert vid_resp.status_code == 200
    assert "Edge Case Video" in vid_resp.text
    assert "Watch on YouTube" not in vid_resp.text

    # Standalone dashboard export uses clean singular labels
    snapshot = dashboard_snapshot(config)
    snapshot["total_channels"] = 1
    snapshot["total_videos"] = 1
    snapshot["paper_count"] = 1
    snapshot["site_count"] = 1
    snapshot["synthesis_count"] = 1
    snapshot["report_count"] = 1
    snapshot["brief_count"] = 1
    html = render_dashboard_html("0.20.12", snapshot)
    assert "1 channel tracked" in html
    assert "1 video · 1 paper · 1 site" in html
    assert "1 synthesis · 1 report · 1 brief" in html


def test_evidence_desk_contested_concepts_recent_docs_and_split_view(config):
    from distill.web._helpers import collect_recent_documents, relative_artifact_path
    from distill.web.routes.evidence import collect_topic_evidence

    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")

    # Empty library evidence page
    empty_ev = client.get("/evidence")
    assert empty_ev.status_code == 200
    assert "No topics to audit yet" in empty_ev.text
    assert collect_topic_evidence(config, "missing")["insights_total"] == 0
    assert relative_artifact_path(config.library_dir / "nope.md", config.library_dir) == ""

    # Seed full topic + contested concepts (confirmed + possible disagreement)
    from distill.library.insights import insight_content_sha256, verify_sidecar_for_insight

    _seed_full_topic(config)
    topic_dir = config.topic_dir("ai")
    # Write a canonical content-bound v3 verify sidecar on the site page insight
    page_dir = config.sites_dir("ai") / "docs.example.org" / "pages" / "guide"
    page_insight = page_dir / "guide_Insights.md"
    page_insights_text = "# Guide Insights\n\nSnapshots prevent silent overwrite.\n"
    page_insight.write_text(page_insights_text, encoding="utf-8")
    sidecar = verify_sidecar_for_insight(page_insight)
    sidecar.write_text(
        json.dumps(
            {
                "schema_version": 3,
                "mode": "warn",
                "insight": page_insight.name,
                "insight_sha256": insight_content_sha256(page_insights_text),
                "checked": 2,
                "supported": 1,
                "unsupported": [
                    {"token": "99%", "kind": "percent", "context": "Not in page source"}
                ],
                "entailment": None,
            }
        ),
        encoding="utf-8",
    )
    (topic_dir / "concepts.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "name": "Local Rerankers",
                        "slug": "local-rerankers",
                        "kind": "technique",
                        "topic": "ai",
                        "source_count": 4,
                        "helpful_count": 3,
                        "harmful_count": 2,
                        "helpful_evidence": [2, 3],
                        "harmful_evidence": [1, 2],
                        "contested": True,
                    }
                ),
                json.dumps(
                    {
                        "name": "Chunk Overlap",
                        "slug": "chunk-overlap",
                        "kind": "technique",
                        "topic": "ai",
                        "source_count": 2,
                        "helpful_count": 1,
                        "harmful_count": 1,
                        "helpful_evidence": [0, 1],
                        "harmful_evidence": [0, 1],
                        "contested": True,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Evidence desk aggregates verified insights, flagged claims, and contested concepts
    ev_resp = client.get("/evidence")
    assert ev_resp.status_code == 200
    assert "Local Rerankers" in ev_resp.text
    assert "confirmed disagreement" in ev_resp.text
    assert "possible disagreement" in ev_resp.text
    assert "Not in page source" in ev_resp.text
    assert "/topics/ai#view=evidence" in ev_resp.text
    assert "Export Matrix (MD)" in ev_resp.text
    assert "Export Matrix (JSON)" in ev_resp.text

    # Deterministic Living Evidence Matrix API (JSON + Markdown)
    mx_json = client.get("/api/evidence-matrix?topic=all")
    assert mx_json.status_code == 200
    mx_data = mx_json.json()
    assert mx_data["scope"] == "all"
    assert mx_data["summary"]["total_sources"] >= 1

    mx_md = client.get("/api/evidence-matrix?topic=ai&format=markdown")
    assert mx_md.status_code == 200
    assert "# Evidence Matrix (ai)" in mx_md.text

    # Deterministic citation backlinks API
    (topic_dir / "ai_Topic_Synthesis.md").write_text(
        "# Synthesis\n\nCites [[paper-credal_Insights|Credal Paper]].\n",
        encoding="utf-8",
    )
    bl_empty = client.get("/api/backlinks")
    assert bl_empty.status_code == 200
    assert bl_empty.json()["count"] == 0

    bl_resp = client.get("/api/backlinks?target=paper-credal_Insights")
    assert bl_resp.status_code == 200
    bl_data = bl_resp.json()
    assert bl_data["count"] == 1
    assert bl_data["backlinks"][0]["source_path"] == "topics/ai/ai_Topic_Synthesis.md"

    # Deterministic citation impact report API (JSON + Markdown)
    imp_json = client.get("/api/impact?topic=all")
    assert imp_json.status_code == 200
    assert imp_json.json()["scope"] == "all"

    imp_md = client.get("/api/impact?topic=ai&format=markdown")
    assert imp_md.status_code == 200
    assert "# Citation Impact Report (ai)" in imp_md.text

    # Topic detail exposes trust strip, Evidence tab, and Copy path
    topic_resp = client.get("/topics/ai")
    assert topic_resp.status_code == 200
    assert "topic-tab-evidence" in topic_resp.text
    assert "Local Rerankers" in topic_resp.text
    assert "data-copy-text=" in topic_resp.text

    # Paper reader exposes Split View + Copy path + Cited By backlinks panel
    paper_resp = client.get("/topics/ai/papers/paper-credal")
    assert paper_resp.status_code == 200
    assert "data-split-toggle" in paper_resp.text
    assert "data-split-pane" in paper_resp.text
    assert "data-copy-text=" in paper_resp.text
    assert "Cited By (1)" in paper_resp.text

    # Dashboard Jump Back In + Hero Search
    dash_resp = client.get("/")
    assert dash_resp.status_code == 200
    assert "Jump Back In" in dash_resp.text
    assert "Credal Bounds Paper" in dash_resp.text
    assert 'class="hero-search"' in dash_resp.text

    # Recent documents helper covers paper without insights (fallback to paper.md)
    bare_paper = config.papers_dir("ai") / "paper-only"
    bare_paper.mkdir(parents=True, exist_ok=True)
    (bare_paper / "paper.md").write_text("# Raw Paper Only", encoding="utf-8")
    docs = collect_recent_documents(config, ["ai"], limit=10)
    assert any(d["kind"] == "Paper" for d in docs)
    assert any(d["kind"] == "Synthesis" for d in docs)

    # Flagged claim link on /evidence deep-links straight into Split View (?split=1)
    assert "/topics/ai/sites/docs.example.org/pages/guide?split=1" in ev_resp.text


def test_v3_search_origin_highlight_prev_next_and_smart_default_tab(config, tmp_path) -> None:
    from distill.library.paths import artifact_path
    from distill.web._helpers import sibling_source_nav, split_highlighted_preview
    from distill.web.routes.evidence import _flag_target_url

    # Non-source flag URL stays without ?split=1
    synth_url, _ = _flag_target_url("ai", "ai_Topic_Synthesis.md")
    assert "?split=1" not in synth_url

    # Safe query term highlighting returns autoescaped segments without Markup
    segments = split_highlighted_preview("Use <script>x</script> for bm25 ranking.", "bm25 bm25 a")
    assert ("bm25", True) in segments
    assert ("Use <script>x</script> for ", False) in segments
    assert split_highlighted_preview("plain text", "a") == [("plain text", False)]
    assert split_highlighted_preview("bm25", "bm25") == [("bm25", True)]
    assert split_highlighted_preview("", "bm25") == []

    # Sibling navigation edge cases
    assert sibling_source_nav(tmp_path / "missing", "a", "/p", tmp_path) == (None, None)
    sib_root = tmp_path / "sibs"
    for name in ("alpha", "beta", "gamma"):
        d = sib_root / name
        d.mkdir(parents=True)
        (d / "metadata.json").write_text(json.dumps({"title": f"Title {name}"}), encoding="utf-8")
    (sib_root / "not-a-dir.txt").write_text("ignore", encoding="utf-8")
    assert sibling_source_nav(sib_root, "missing", "/p", tmp_path) == (None, None)
    p_first, n_first = sibling_source_nav(sib_root, "alpha", "/p", tmp_path)
    assert p_first is None and n_first is not None and n_first["slug"] == "beta"
    p_mid, n_mid = sibling_source_nav(sib_root, "beta", "/p", tmp_path)
    assert p_mid is not None and p_mid["slug"] == "alpha"
    assert n_mid is not None and n_mid["slug"] == "gamma"
    p_last, n_last = sibling_source_nav(sib_root, "gamma", "/p", tmp_path)
    assert p_last is not None and p_last["slug"] == "beta" and n_last is None

    # Build topics exercising smart default tabs (papers/sites/report/brief/synth/empty)
    for slug, title in (("paper-a", "Alpha Paper"), ("paper-b", "Beta Paper")):
        pdir = config.papers_dir("papers-only") / slug
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "metadata.json").write_text(json.dumps({"title": title}), encoding="utf-8")
        (pdir / "paper.md").write_text("Exact credal calibration method.\n", encoding="utf-8")
        (pdir / "paper_Insights.md").write_text(
            "Summary of credal calibration method.\n", encoding="utf-8"
        )

    sdir = config.sites_dir("sites-only") / "docs" / "pages" / "page-a"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "content.md").write_text("# Docs Page", encoding="utf-8")

    rdir = config.topic_dir("report-only")
    rdir.mkdir(parents=True, exist_ok=True)
    artifact_path(rdir, "report", identity="report-only").write_text(
        "# Standalone Report", encoding="utf-8"
    )

    bdir = config.topic_dir("brief-only")
    bdir.mkdir(parents=True, exist_ok=True)
    artifact_path(bdir, "brief", identity="brief-only").write_text(
        "# Standalone Brief", encoding="utf-8"
    )

    sydir = config.topic_dir("synth-only")
    sydir.mkdir(parents=True, exist_ok=True)
    artifact_path(sydir, "topic_synthesis", identity="synth-only").write_text(
        "Credal synthesis summary.\n", encoding="utf-8"
    )

    config.topic_dir("empty-only").mkdir(parents=True, exist_ok=True)

    client = TestClient(create_app(config), base_url="http://127.0.0.1:8899")

    # Smart default tabs activate real content when channel_count == 0
    assert (
        'id="topic-tab-papers" role="tab" aria-selected="true"'
        in client.get("/topics/papers-only").text
    )
    assert (
        'id="topic-tab-sites" role="tab" aria-selected="true"'
        in client.get("/topics/sites-only").text
    )
    assert (
        'id="topic-tab-report" role="tab" aria-selected="true"'
        in client.get("/topics/report-only").text
    )
    assert (
        'id="topic-tab-brief" role="tab" aria-selected="true"'
        in client.get("/topics/brief-only").text
    )
    assert (
        'id="topic-tab-synthesis" role="tab" aria-selected="true"'
        in client.get("/topics/synth-only").text
    )
    assert (
        'id="topic-tab-channels" role="tab" aria-selected="true"'
        in client.get("/topics/empty-only").text
    )

    # Prev/Next pager on paper reader + ARIA combobox + mobile drawer landmarks
    paper_a = client.get("/topics/papers-only/papers/paper-a")
    assert paper_a.status_code == 200
    assert "data-next-source" in paper_a.text
    assert "Beta Paper" in paper_a.text
    assert 'role="combobox"' in paper_a.text
    assert 'id="desk-status"' in paper_a.text
    assert "data-sidebar-toggle" in paper_a.text

    # Search origin filtering + <mark> preview highlighting
    src_resp = client.get("/search", params={"q": "credal", "origin": "source"})
    assert src_resp.status_code == 200
    assert '<mark class="search-mark">' in src_resp.text

    api_src = client.get("/api/search", params={"q": "credal", "origin": "source"})
    assert api_src.status_code == 200
    assert len(api_src.json()["results"]) >= 1
    assert all(hit["origin"] == "source" for hit in api_src.json()["results"])

    api_der = client.get("/api/search", params={"q": "credal", "origin": "derived"})
    assert api_der.status_code == 200
    assert len(api_der.json()["results"]) >= 1
    assert all(hit["origin"] == "derived" for hit in api_der.json()["results"])

    # Direct-ingested paper-only topics appear in /topics and /evidence without library.json registration
    topics_list = client.get("/topics")
    assert topics_list.status_code == 200
    assert "papers-only" in topics_list.text
    assert topics_list.headers["x-content-type-options"] == "nosniff"
    assert topics_list.headers["x-frame-options"] == "DENY"

    # Security confinement rejects traversal on {topic} and {channel} segments
    for bad_url in (
        "/topics/..%2Fescape",
        "/topics/..%2Fescape/papers/a",
        "/topics/..%2Fescape/sites/a",
        "/topics/..%2Fescape/channels/a",
        "/topics/papers-only/channels/..%2Fescape",
        "/topics/papers-only/channels/..%2Fescape/videos/v",
    ):
        assert client.get(bad_url).status_code == 404

    # Live dashboard shows real multi-source topic counts and external-unknown spend honesty
    from distill.web.routes.dashboard import _recent_spend_label

    dash_resp = client.get("/")
    assert dash_resp.status_code == 200
    assert "2 papers" in dash_resp.text
    assert _recent_spend_label({"recent_spend": None, "recent_runs": []}) == "Unavailable"  # type: ignore[arg-type]
    assert (
        _recent_spend_label(
            {"recent_spend": 1.25, "recent_runs": [{"cost_status": "external_unknown"}]}  # type: ignore[typeddict-item]
        )
        == "$1.25 + ext"
    )
    assert _recent_spend_label({"recent_spend": 1.25, "recent_runs": []}) == "$1.25"  # type: ignore[arg-type]

    # format_run_cost filter preserves external_unknown honesty across /costs and /
    fmt_cost = create_app(config).state.templates.env.filters["format_run_cost"]
    assert fmt_cost("not-a-dict") == "$0.00"
    assert fmt_cost({"actual_cost": "bad"}) == "$0.00"
    assert fmt_cost({"actual_cost": 0.0, "cost_status": "external_unknown"}) == "external unknown"
    assert fmt_cost({"actual_cost": 1.5, "external_cost_unknown": True}) == "$1.50 + ext"
    assert fmt_cost({"actual_cost": 0.42}) == "$0.42"
