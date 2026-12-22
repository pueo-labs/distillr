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
