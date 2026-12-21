"""Offline outline-first read path experiment tests (Issue #127)."""

from distill.eval.outline_read_path import (
    build_markdown_outline,
    compare_read_paths,
    default_structured_fixtures,
    is_node_current,
)


def test_outline_preserves_duplicate_headings_and_detects_revision_staleness():
    fixture = default_structured_fixtures()[0]
    nodes = build_markdown_outline(fixture.markdown)
    limits_nodes = [n for n in nodes if n.heading == "Limits"]
    assert len(limits_nodes) == 2
    assert limits_nodes[0].heading_path == ("Operations Manual", "Phase 1", "Limits")
    assert limits_nodes[1].heading_path == ("Operations Manual", "Phase 2", "Limits")
    assert limits_nodes[0].node_id != limits_nodes[1].node_id

    assert is_node_current(limits_nodes[1], fixture.markdown) is True
    revised = fixture.markdown.replace("30 days", "45 days")
    assert is_node_current(limits_nodes[1], revised) is False


def test_section_bm25_with_xref_expansion_recovers_appendix_exception():
    fixture = default_structured_fixtures()[0]
    comparison = compare_read_paths(
        fixture,
        section_budget=3,
        outline_router=lambda _q, nodes, budget: [
            i for i, n in enumerate(nodes) if n.heading in {"Limits", "Appendix B"}
        ][:budget],
    )

    # Whole-artifact / single-section BM25 finds 30 days but omits the Appendix B exception.
    assert comparison.artifact_bm25.all_necessary_evidence_recovered is False
    assert comparison.artifact_bm25.omitted_exception_failure is True

    # Section BM25 + explicit cross-reference expansion recovers both main rule and exception.
    assert comparison.section_bm25_expanded.all_necessary_evidence_recovered is True
    assert comparison.section_bm25_expanded.omitted_exception_failure is False
    assert comparison.section_bm25_expanded.sections_read <= 3

    # Optional outline router also recovers both within budget.
    assert comparison.outline_routed is not None
    assert comparison.outline_routed.all_necessary_evidence_recovered is True


def test_unstructured_document_falls_back_cleanly():
    fixture = default_structured_fixtures()[1]
    comparison = compare_read_paths(
        fixture,
        outline_router=lambda _q, _nodes, _budget: [],
    )
    assert comparison.artifact_bm25.sections_read == 0
    assert comparison.artifact_bm25.all_necessary_evidence_recovered is True
    assert comparison.section_bm25_expanded.all_necessary_evidence_recovered is True
    assert comparison.outline_routed is not None
    assert comparison.outline_routed.all_necessary_evidence_recovered is True
