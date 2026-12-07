"""Branch coverage tests for distill.pipeline.analysis.chunk_selection."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from distill.llm.router import LLM_Response, RouterConfig
from distill.pipeline.analysis import chunk_selection
from distill.pipeline.analysis.chunk_selection import (
    PassSelectionSpec,
    build_chunk_selection_plan,
    select_chunks_for_category,
)
from distill.pipeline.analysis.chunking import Chunk, estimate_tokens


def _chunk(
    text: str,
    *,
    index: int = 0,
    total: int = 1,
    heading_context: str = "## Methods",
) -> Chunk:
    return Chunk(
        text=text,
        heading_context=heading_context,
        index=index,
        total_chunks=total,
    )


def test_duplicate_section_skips_redundant_model_and_fallback_assignment() -> None:
    chunks = [_chunk("intro paragraph", index=0, total=1, heading_context="## Intro")]
    passes = (
        PassSelectionSpec(section="Shared", heading_patterns=("intro",)),
        PassSelectionSpec(section="Shared", heading_patterns=("nonexistent",)),
    )

    with (
        patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=True),
        patch(
            "distill.pipeline.analysis.chunk_selection.call",
            return_value=LLM_Response(
                text='{"indices": [0]}',
                input_tokens=5,
                output_tokens=3,
                model="grok-4.3",
            ),
        ),
    ):
        plan = build_chunk_selection_plan(
            chunks,
            passes,
            context_window=500,
            config=RouterConfig(xai_api_key="t"),
        )

    assert plan.modes == {"Shared": "structural"}
    assert [sc.chunk.index for sc in plan.by_section["Shared"]] == [0]


def test_fallback_leaves_section_empty_when_no_chunk_fits_window() -> None:
    chunks = [_chunk("word " * 80, index=0, total=1, heading_context="## Body")]
    passes = (PassSelectionSpec(section="CustomSection", heading_patterns=("missing",)),)

    with patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=False):
        plan = build_chunk_selection_plan(
            chunks,
            passes,
            context_window=1,
            config=RouterConfig(xai_api_key="t"),
        )

    assert "CustomSection" not in plan.by_section
    assert "CustomSection" not in plan.modes


def test_keyword_fallback_degrades_to_positional_order_when_no_keywords_match() -> None:
    chunks = [
        _chunk("The cat sat on the mat.", index=0, total=2, heading_context="## Notes"),
        _chunk("A quiet afternoon outside.", index=1, total=2, heading_context="## Notes"),
    ]

    with patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=False):
        selected, mode = select_chunks_for_category(
            chunks,
            "Methods",
            500,
            RouterConfig(xai_api_key="t"),
            heading_patterns=("unmatched",),
        )

    assert mode == "positional_order"
    assert [sc.chunk.index for sc in selected] == [0, 1]


def test_select_positional_order_respects_budget_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c0 = _chunk("short chunk", index=0, total=2)
    c1 = _chunk("oversized " * 40, index=1, total=2)
    budget = estimate_tokens(c0.text) + 1
    monkeypatch.setattr(
        chunk_selection, "_positional_spread", lambda chunks, context_window: chunks
    )

    selected = chunk_selection._select_positional_order([c0, c1], "Summary", budget)

    assert [sc.chunk.index for sc in selected] == [0]


@pytest.mark.parametrize(
    "response_or_error",
    [
        RuntimeError("provider error"),
        LLM_Response(text="[0, 1]", input_tokens=5, output_tokens=2, model="grok-4.3"),
        LLM_Response(
            text='{"assignments": "not-a-dict"}',
            input_tokens=5,
            output_tokens=2,
            model="grok-4.3",
        ),
        LLM_Response(
            text='{"assignments": {"SecA": "not-a-list", "SecB": [999]}}',
            input_tokens=5,
            output_tokens=2,
            model="grok-4.3",
        ),
    ],
)
def test_batch_model_selection_error_and_malformed_json_degrade_cleanly(
    response_or_error: LLM_Response | Exception,
) -> None:
    chunks = [_chunk("content paragraph", index=0, total=1, heading_context="## Body")]
    passes = (
        PassSelectionSpec(section="SecA", heading_patterns=("missing-a",)),
        PassSelectionSpec(section="SecB", heading_patterns=("missing-b",)),
    )

    side_effect = response_or_error if isinstance(response_or_error, Exception) else None
    return_value = None if isinstance(response_or_error, Exception) else response_or_error

    with (
        patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=True),
        patch(
            "distill.pipeline.analysis.chunk_selection.call",
            side_effect=side_effect,
            return_value=return_value,
        ),
    ):
        plan = build_chunk_selection_plan(
            chunks,
            passes,
            context_window=500,
            config=RouterConfig(xai_api_key="t"),
        )

    assert plan.modes == {"SecA": "positional_order", "SecB": "positional_order"}
    assert [sc.chunk.index for sc in plan.by_section["SecA"]] == [0]
    assert [sc.chunk.index for sc in plan.by_section["SecB"]] == [0]


def test_single_model_selection_degrades_when_indices_is_not_a_list() -> None:
    chunks = [_chunk("content paragraph", index=0, total=1, heading_context="## Body")]

    with (
        patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=True),
        patch(
            "distill.pipeline.analysis.chunk_selection.call",
            return_value=LLM_Response(
                text='{"indices": "not-a-list"}',
                input_tokens=5,
                output_tokens=2,
                model="grok-4.3",
            ),
        ),
    ):
        selected, mode = select_chunks_for_category(
            chunks,
            "SecA",
            500,
            RouterConfig(xai_api_key="t"),
            heading_patterns=("missing",),
        )

    assert mode == "positional_order"
    assert [sc.chunk.index for sc in selected] == [0]


def test_indices_to_scored_chunks_skips_invalid_duplicates_and_oversized() -> None:
    c0 = _chunk("alpha " * 20, index=0, total=3)
    c1 = _chunk("beta " * 20, index=1, total=3)
    c2 = _chunk("gamma " * 20, index=2, total=3)
    budget = estimate_tokens(c0.text)

    selected = chunk_selection._indices_to_scored_chunks(
        [c0, c1, c2],
        ["bad", -1, 99, 0, 0, 1, 2],
        "SecA",
        budget,
    )

    assert [sc.chunk.index for sc in selected] == [0]
    assert selected[0].score == 3.0


def test_structural_selection_skips_matching_chunks_over_budget() -> None:
    c0 = _chunk("method detail " * 25, index=0, total=2, heading_context="## Methods 1")
    c1 = _chunk("method detail " * 25, index=1, total=2, heading_context="## Methods 2")
    budget = estimate_tokens(c0.text)

    with patch("distill.pipeline.analysis.chunk_selection.model_available", return_value=False):
        selected, mode = select_chunks_for_category(
            [c0, c1],
            "Methods",
            budget,
            RouterConfig(xai_api_key="t"),
            heading_patterns=("methods",),
        )

    assert mode == "structural"
    assert [sc.chunk.index for sc in selected] == [0]


def test_evenly_spaced_indices_and_max_fitting_count_boundaries() -> None:
    assert chunk_selection._evenly_spaced_indices(5, 1) == [0]
    assert chunk_selection._evenly_spaced_indices(5, 0) == [0]
    assert chunk_selection._evenly_spaced_indices(3, 3) == [0, 1, 2]
    assert chunk_selection._evenly_spaced_indices(3, 5) == [0, 1, 2]
    assert chunk_selection._max_fitting_count([10, 20], 50) == 2


def test_positional_spread_backs_off_when_evenly_spaced_selection_exceeds_budget() -> None:
    c0 = _chunk("a" * 240, index=0, total=4)
    c1 = _chunk("b" * 40, index=1, total=4)
    c2 = _chunk("c" * 40, index=2, total=4)
    c3 = _chunk("d" * 240, index=3, total=4)
    budget = estimate_tokens(c0.text) + estimate_tokens(c3.text)

    spread = chunk_selection._positional_spread([c0, c1, c2, c3], context_window=budget)

    assert [chunk.index for chunk in spread] == [0, 3]
