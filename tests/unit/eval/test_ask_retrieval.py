"""Offline known-item retrieval benchmark tests for ``distill ask`` (Issue #147)."""

from __future__ import annotations

from pathlib import Path

from distill.eval.ask_retrieval import (
    EXAMPLE_LIBRARY_ROOT,
    build_expanded_example_corpus,
    default_retrieval_cases,
    evaluate_excerpt_reach_comparison,
    evaluate_retrieval,
    fuse_rrf,
)
from distill.library.paths import strip_frontmatter
from distill.pipeline.search import SearchResult, extract_section


def test_all_36_retrieval_cases_match_real_example_corpus_verbatim() -> None:
    cases = default_retrieval_cases()
    assert len(cases) == 36
    assert sum(1 for c in cases if c.overlap == "high") == 18
    assert sum(1 for c in cases if c.overlap == "low") == 18
    for case in cases:
        path = EXAMPLE_LIBRARY_ROOT / case.expected_source
        assert path.is_file(), case.case_id
        body = strip_frontmatter(path.read_text(encoding="utf-8"))
        section_text, found = extract_section(body, case.expected_section)
        assert found, f"{case.case_id}: missing section {case.expected_section!r}"
        assert case.expected_evidence in section_text, (
            f"{case.case_id}: evidence {case.expected_evidence!r} missing in {case.expected_section!r}"
        )


def test_excerpt_reach_comparison_captures_issue_145_improvement() -> None:
    reach = evaluate_excerpt_reach_comparison()
    assert reach.total == 10
    assert reach.before_hits < reach.after_hits
    assert reach.after_hits == reach.total


def test_real_corpus_retrieval_baseline_and_caller_rrf_floors() -> None:
    base = evaluate_retrieval()
    assert base.overall.recall_at_6 >= 0.95
    assert base.overall.mrr >= 0.80
    assert base.overall.ndcg_at_10 >= 0.85

    rrf = evaluate_retrieval(use_caller_queries=True)
    assert rrf.low_overlap.mrr > base.low_overlap.mrr
    assert rrf.low_overlap.ndcg_at_10 > base.low_overlap.ndcg_at_10
    assert rrf.high_overlap.mrr >= base.high_overlap.mrr
    assert rrf.high_overlap.ndcg_at_10 >= base.high_overlap.ndcg_at_10


def test_expanded_corpus_retrieval_baseline_and_caller_rrf_floors(tmp_path: Path) -> None:
    cfg = build_expanded_example_corpus(tmp_path / "lib")
    base = evaluate_retrieval(config=cfg)
    rrf = evaluate_retrieval(config=cfg, use_caller_queries=True)
    assert base.overall.recall_at_6 >= 0.95
    assert rrf.low_overlap.recall_at_1 > base.low_overlap.recall_at_1
    assert rrf.low_overlap.mrr > base.low_overlap.mrr
    assert rrf.low_overlap.ndcg_at_10 > base.low_overlap.ndcg_at_10
    assert rrf.high_overlap.mrr >= base.high_overlap.mrr
    # Re-building into an existing directory replaces cleanly.
    cfg2 = build_expanded_example_corpus(tmp_path / "lib")
    assert cfg2.library_dir == cfg.library_dir


def test_fuse_rrf_weights_and_tie_breaking() -> None:
    a = SearchResult("a.md", "", 1.0, "insights", "h1", "derived", "t")
    b = SearchResult("b.md", "", 1.0, "insights", "h2", "derived", "t")
    fused = fuse_rrf([(0.0, [b]), (2.0, [a, b]), (1.0, [b, a])], k=60, limit=2)
    assert [hit.path for hit in fused] == ["a.md", "b.md"]


def test_sectioned_arxiv_html_receipt_beats_flat_pdf_on_later_paper_questions() -> None:
    from distill.ingestors.papers.arxiv import PaperRecord, build_paper_document
    from distill.pipeline.ask import _select_source_excerpt_with_section

    paper = PaperRecord(
        paper_id="2410.03461v2",
        title="Auto-GDA Grounding Study",
        abstract="Overview of synthetic adaptation for lightweight verification models.",
    )
    filler = "Introductory background context covering prior grounding literature. " * 130
    late_sections = [
        (
            "3 Experimental Setup",
            "Hyperparameter tuning runs 50 Optuna trials on 30 validation samples.",
        ),
        (
            "4 Latency Benchmarks",
            "DeBERTaV2 executes 50 samples in 2.12 seconds versus GPT-4o at 20.47 seconds.",
        ),
        (
            "5 Limitations",
            "Adaptation requires a separate checkpoint per target domain without joint training.",
        ),
        (
            "6 Robustness Analysis",
            "Accuracy drops mildly under 50 percent synthetic label flips during augmentation.",
        ),
    ]
    flat_body = filler + "\n\n" + "\n\n".join(f"{h}. {txt}" for h, txt in late_sections)
    html_md = (
        "## 1 Introduction\n\n"
        + filler
        + "\n\n"
        + "\n\n".join(f"## {h}\n\n{txt}" for h, txt in late_sections)
    )
    pdf_doc = build_paper_document(paper, pdf_text=flat_body)
    html_doc = build_paper_document(paper, html_markdown=html_md, html_converter="LaTeXML v0.9.1")

    probes = (
        ("How many Optuna trials are used for tuning?", "50 Optuna trials"),
        ("How fast is DeBERTaV2 latency versus GPT-4o?", "2.12 seconds"),
        (
            "What limitation affects multi-domain checkpoints?",
            "separate checkpoint per target domain",
        ),
        ("What happens under synthetic label flips?", "50 percent synthetic label flips"),
    )
    pdf_hits = sum(
        needle in _select_source_excerpt_with_section(pdf_doc, q, max_chars=6000)[0]
        for q, needle in probes
    )
    html_hits = sum(
        needle in _select_source_excerpt_with_section(html_doc, q, max_chars=6000)[0]
        for q, needle in probes
    )
    assert pdf_hits == 0
    assert html_hits == len(probes)


def test_ask_retrieval_edge_branches(tmp_path: Path) -> None:
    from distill.eval.ask_retrieval import (
        RetrievalCase,
        _summarize,
        legacy_enclosing_select_excerpt,
    )

    # Short body, empty query terms, no matching heading, and intro-prefix overlap.
    assert legacy_enclosing_select_excerpt("short text", "anything", max_chars=100) == "short text"
    long_plain = "word " * 1400
    assert len(legacy_enclosing_select_excerpt(long_plain, "??", max_chars=500)) == 500
    assert len(legacy_enclosing_select_excerpt(long_plain, "unmatched", max_chars=500)) == 500
    intro_doc = "## Alpha\n" + ("alpha details " * 80) + "\n## Beta\n" + ("other " * 400)
    assert "alpha details" in legacy_enclosing_select_excerpt(intro_doc, "alpha", max_chars=500)
    # Empty summarize input.
    assert _summarize([]).case_count == 0
    # Custom rank_fn returning no hits and missing target source file.
    missing_case = RetrievalCase(
        case_id="m1",
        overlap="high",
        question="missing doc question",
        expected_source="topics/claim-verification/missing.md",
        expected_section="Summary",
        expected_evidence="needle",
    )
    report = evaluate_retrieval(
        [missing_case],
        rank_fn=lambda _cfg, _topic, _case: [
            SearchResult(missing_case.expected_source, "", 1.0, "insights", "h", "derived", "t")
        ],
    )
    assert report.overall.recall_at_6 == 1.0
    assert report.overall.section_hit_at_6 == 0.0
    empty_report = evaluate_retrieval(
        [missing_case],
        rank_fn=lambda _cfg, _topic, _case: [],
    )
    assert empty_report.overall.mrr == 0.0
    assert empty_report.overall.ndcg_at_10 == 0.0
