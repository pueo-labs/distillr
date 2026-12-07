"""Branch and boundary tests for distill.concepts.pipeline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import distill.concepts.pipeline as pipeline_mod
from distill.concepts.extract import ExtractionResult
from distill.concepts.pipeline import ConceptRunSummary, run_concepts
from distill.concepts.records import ConceptKind, ConceptMention, Polarity
from distill.llm import RouterConfig
from distill.pipeline.costs import BudgetExceededError


def _make_insight(
    topic_dir: Path,
    *,
    slug: str = "paper_a",
    source_id: str = "A",
) -> Path:
    path = topic_dir / "papers" / slug / f"{slug}_Insights.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'---\npaper_id: {source_id}\ntitle: "Sample"\n---\n\n# Sample\n\nBody text.\n',
        encoding="utf-8",
    )
    return path


def _entity_mention(source_id: str) -> ConceptMention:
    return ConceptMention(
        name="Acme Research",
        normalized_name="acme research",
        kind=ConceptKind.ORGANIZATION,
        polarity=Polarity.HELPFUL,
        source_id=source_id,
        artifact_path=f"papers/{source_id}/{source_id}_Insights.md",
        extracted_at="2026-05-15T10:00:00Z",
    )


def test_concept_run_summary_to_dict_includes_computed_notes_written() -> None:
    summary = ConceptRunSummary(
        topic="tkg",
        insights_scanned=5,
        insights_extracted=3,
        mentions_added=4,
        concepts_written=2,
        entities_written=1,
        concepts_unchanged=1,
    )
    assert summary.to_dict() == {
        "topic": "tkg",
        "insights_scanned": 5,
        "insights_extracted": 3,
        "mentions_added": 4,
        "concepts_written": 2,
        "entities_written": 1,
        "concepts_unchanged": 1,
        "notes_written": 3,
    }


def test_read_derived_dirty_rejects_marker_vanishing_before_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    topic_dir.mkdir(parents=True)
    marker = topic_dir / ".distill-concepts-derived-dirty"
    marker.write_text(json.dumps({"version": 1, "provenance": {}}), encoding="utf-8")

    real_read = pipeline_mod.read_confined_state_text

    def unlink_then_read(path: Path, root: Path, *, max_bytes: int) -> str | None:
        marker.unlink()
        return real_read(path, root, max_bytes=max_bytes)

    monkeypatch.setattr(pipeline_mod, "read_confined_state_text", unlink_then_read)

    with pytest.raises(ValueError, match="Could not safely read derived-state recovery marker"):
        pipeline_mod._read_derived_dirty(topic_dir)


@pytest.mark.parametrize(
    ("raw_content", "expected_message"),
    [
        ("{not valid json", "Invalid derived-state recovery marker at"),
        ("[]", "Invalid derived-state recovery marker schema at"),
        (json.dumps({"version": 1}), "Invalid derived-state recovery marker schema at"),
        (
            json.dumps({"version": 2, "provenance": {}}),
            "Unsupported derived-state recovery marker version at",
        ),
        (
            json.dumps({"version": 1, "provenance": ["bad"]}),
            "Invalid derived-state recovery provenance at",
        ),
        (
            json.dumps({"version": 1, "provenance": {"model": 123}}),
            "Invalid derived-state recovery provenance at",
        ),
    ],
)
def test_read_derived_dirty_rejects_malformed_marker_payloads(
    tmp_path: Path,
    raw_content: str,
    expected_message: str,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    topic_dir.mkdir(parents=True)
    (topic_dir / ".distill-concepts-derived-dirty").write_text(raw_content, encoding="utf-8")

    with pytest.raises(ValueError, match=expected_message):
        pipeline_mod._read_derived_dirty(topic_dir)


def test_mark_derived_dirty_rejects_oversized_provenance(tmp_path: Path) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    topic_dir.mkdir(parents=True)
    oversized_value = "a" * (pipeline_mod._MAX_DERIVED_DIRTY_BYTES + 1)

    with pytest.raises(ValueError, match="exceeds its storage limit"):
        pipeline_mod._mark_derived_dirty(topic_dir, provenance={"model": oversized_value})


def test_clear_derived_dirty_is_noop_when_marker_is_absent(tmp_path: Path) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    topic_dir.mkdir(parents=True)
    pipeline_mod._clear_derived_dirty(topic_dir)
    assert not (topic_dir / ".distill-concepts-derived-dirty").exists()


def test_transaction_returns_empty_summary_when_insights_disappear_under_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    _make_insight(topic_dir)
    initial_refs = pipeline_mod.discover_insights(topic_dir)
    calls = iter([initial_refs, []])
    monkeypatch.setattr(pipeline_mod, "discover_insights", lambda _dir: next(calls))

    summary = run_concepts("tkg", topic_dir, rc=RouterConfig(), now_iso="2026-05-15T10:00:00Z")

    assert summary.insights_scanned == 0
    assert summary.insights_extracted == 0
    assert summary.mentions_added == 0


def test_refresh_rebuild_with_zero_mentions_clears_dirty_and_returns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    _make_insight(topic_dir)
    monkeypatch.setattr(
        pipeline_mod,
        "extract_from_insight",
        lambda *_args, **_kwargs: ExtractionResult([], "stub", "concepts.extract.v1", []),
    )

    summary = run_concepts(
        "tkg",
        topic_dir,
        rc=RouterConfig(),
        refresh=True,
        threshold=1,
        now_iso="2026-05-15T10:00:00Z",
    )

    assert summary.insights_scanned == 1
    assert summary.insights_extracted == 1
    assert summary.mentions_added == 0
    assert summary.notes_written == 0
    assert not (topic_dir / ".distill-concepts-derived-dirty").exists()


def test_dirty_rebuild_with_zero_mentions_clears_marker_and_reraises_budget_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    _make_insight(topic_dir)
    pipeline_mod._mark_derived_dirty(topic_dir, provenance={"model": "prior-model"})

    def raise_budget(*_args, **_kwargs) -> ExtractionResult:
        raise BudgetExceededError(2.0, 1.0)

    monkeypatch.setattr(pipeline_mod, "extract_from_insight", raise_budget)

    with pytest.raises(BudgetExceededError):
        run_concepts(
            "tkg",
            topic_dir,
            rc=RouterConfig(),
            threshold=1,
            now_iso="2026-05-15T10:00:00Z",
        )

    assert not (topic_dir / ".distill-concepts-derived-dirty").exists()


def test_entity_kind_increments_entities_written_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_dir = tmp_path / "topics" / "tkg"
    _make_insight(topic_dir, slug="paper_a", source_id="A")
    monkeypatch.setattr(
        pipeline_mod,
        "extract_from_insight",
        lambda *_args, **_kwargs: ExtractionResult(
            [_entity_mention("A")],
            "stub-model",
            "concepts.extract.v1",
            [],
        ),
    )

    summary = run_concepts(
        "tkg",
        topic_dir,
        rc=RouterConfig(),
        threshold=1,
        now_iso="2026-05-15T10:00:00Z",
    )

    assert summary.entities_written == 1
    assert summary.concepts_written == 0
    assert summary.notes_written == 1
    assert (topic_dir / "entities" / "acme_research.md").is_file()
