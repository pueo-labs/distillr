"""A saved paper preview reloads the same papers in the same order."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from distill.config import DistillConfig
from distill.ingestors.papers.arxiv import PaperRecord
from distill.pipeline import paper_shortlist as shortlist_io
from distill.pipeline.paper_shortlist import (
    PaperShortlistError,
    load_library_last,
    load_topic_latest,
    load_topic_shortlist,
    save_paper_shortlist,
)
from distill.pipeline.ranking import RankedPaper


@pytest.fixture(autouse=True)
def require_native_shortlist_io(request):
    if (
        request.node.name != "test_unsupported_descriptor_controls_hold_without_writes"
        and not shortlist_io._SAFE_PUBLISH
    ):
        pytest.skip("Native safe shortlist descriptor/no-replace storage is not available")


def _config(tmp_path: Path) -> DistillConfig:
    config = DistillConfig(distill_output_dir=tmp_path.resolve() / "library")
    config.library_dir.mkdir(parents=True, exist_ok=True)
    return config


def _paper(paper_id: str, title: str) -> PaperRecord:
    return PaperRecord(
        paper_id=paper_id,
        title=title,
        abstract="abstract",
        authors=["Ada"],
        published_at="2026-01-01T00:00:00Z",
        categories=["cs.AI"],
        abs_url=f"https://arxiv.org/abs/{paper_id}",
    )


def _ranked(paper: PaperRecord, score: float) -> RankedPaper:
    return RankedPaper(
        paper=paper,
        final_score=score,
        relevance_score=score,
        depth_score=0.1,
        novelty_score=0.1,
        credibility_score=0.1,
        rationale="because",
        selected_by="llm",
    )


def test_round_trip_keeps_order_scores_and_pointers(tmp_path: Path) -> None:
    config = _config(tmp_path)
    first = _paper("2607.00001v1", "First")
    second = _paper("2607.00002v2", "Second")
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="temporal",
        expansion_queries=["temporal", "graph"],
        model="ollama/gemma4:e4b",
        ranked=[_ranked(first, 0.2), _ranked(second, 0.9)],
    )
    assert len(saved.id) == 64
    loaded = load_topic_shortlist(config, "tkg", saved.id)
    assert [paper.paper_id for paper in loaded.papers] == [first.paper_id, second.paper_id]
    assert loaded.scores == (0.2, 0.9)
    assert load_topic_latest(config, "tkg").id == saved.id
    assert load_library_last(config).id == saved.id
    payload = json.loads(
        (config.topic_dir("tkg") / ".distill" / "shortlists" / f"{saved.id}.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["papers"][0]["version"] == "1"
    assert payload["papers"][1]["selected_by"] == "llm"
    assert payload["cost_mode"] == saved.cost_mode == loaded.cost_mode


def test_stale_shortlist_refuses_until_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)

    class OldClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2020, 1, 1, tzinfo=UTC)

    with monkeypatch.context() as setting:
        setting.setattr("distill.pipeline.paper_shortlist.datetime", OldClock)
        saved = save_paper_shortlist(
            config,
            topic="tkg",
            query="temporal",
            expansion_queries=["temporal"],
            model="ollama/gemma",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
        )
    with pytest.raises(PaperShortlistError, match="DISTILL_SHORTLIST_MAX_AGE_HOURS"):
        load_topic_shortlist(config, "tkg", saved.id)
    for bad_age in ("nope", "-5"):
        monkeypatch.setenv("DISTILL_SHORTLIST_MAX_AGE_HOURS", bad_age)
        with pytest.raises(PaperShortlistError, match="older than"):
            load_topic_shortlist(config, "tkg", saved.id)
    monkeypatch.setenv("DISTILL_SHORTLIST_ALLOW_STALE", "1")
    assert load_topic_shortlist(config, "tkg", saved.id).papers[0].title == "First"


def test_invalid_timestamp_and_age_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="temporal",
        expansion_queries=[],
        model="local",
        ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
    )
    path = config.topic_dir("tkg") / ".distill" / "shortlists" / f"{saved.id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    original = dict(payload)
    payload["created_at"] = "not-a-time"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("DISTILL_SHORTLIST_ALLOW_STALE", "1")
    with pytest.raises(PaperShortlistError, match="timestamp is invalid"):
        load_topic_shortlist(config, "tkg", saved.id)
    original["papers"][0]["score"] = True
    path.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="content identity"):
        load_topic_latest(config, "tkg")


def test_policy_and_content_identity_are_immutable(tmp_path: Path) -> None:
    config = _config(tmp_path)
    options = {
        "topic": "tkg",
        "query": "q",
        "expansion_queries": ["q"],
        "model": "local",
        "ranked": [_ranked(_paper("2607.00001v1", "First"), 1.0)],
    }
    strict = save_paper_shortlist(config, **options, cost_mode="no-metered")
    paid = save_paper_shortlist(config, **options, cost_mode="paid-ok")
    assert strict.id != paid.id
    assert load_topic_shortlist(config, "tkg", strict.id).cost_mode == "no-metered"
    path = config.topic_dir("tkg") / ".distill" / "shortlists" / f"{strict.id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key, value in (("cost_mode", "paid-ok"), ("model", "different"), ("query", "different")):
        amended = {**payload, key: value}
        path.write_text(json.dumps(amended), encoding="utf-8")
        with pytest.raises(PaperShortlistError, match="content identity"):
            load_topic_shortlist(config, "tkg", strict.id)
    payload["papers"][0]["title"] = "Substituted"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="content identity"):
        load_topic_shortlist(config, "tkg", strict.id)


def test_legacy_preview_is_held_for_fresh_policy_review(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directory = config.topic_dir("tkg") / ".distill" / "shortlists"
    directory.mkdir(parents=True)
    path = directory / "abc123abc123.json"
    path.write_text(json.dumps({"schema": 1, "id": "abc123abc123"}), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match=r"Legacy shortlist.*preview again"):
        load_topic_shortlist(config, "tkg", "abc123abc123")


def test_malformed_shortlists_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path)
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="temporal",
        expansion_queries=["temporal"],
        model="local",
        ranked=[_ranked(_paper("2607.00001v1", "First"), 0.4)],
    )
    directory = config.topic_dir("tkg") / ".distill" / "shortlists"
    path = directory / f"{saved.id}.json"

    with pytest.raises(PaperShortlistError, match="12 hex"):
        load_topic_shortlist(config, "tkg", "not-an-id")
    with pytest.raises(PaperShortlistError, match="No shortlist"):
        load_topic_shortlist(config, "tkg", "abc123abc123")

    original = path.read_text(encoding="utf-8")
    path.write_text("{", encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="not valid JSON"):
        load_topic_shortlist(config, "tkg", saved.id)
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="not an object"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["schema"] = 3
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="schema"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["id"] = "abc123abc123"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="does not match"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["papers"] = [{"title": "missing id"}]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="missing an id"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["papers"] = "nope"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="papers"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["papers"] = [{"paper_id": "1", "title": "T", "authors": [1]}]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="authors"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["expansion_queries"] = "temporal"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="expansion_queries"):
        load_topic_shortlist(config, "tkg", saved.id)

    payload = json.loads(original)
    payload["query"] = 3
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="query"):
        load_topic_shortlist(config, "tkg", saved.id)

    monkeypatch.setattr("distill.pipeline.paper_shortlist._MAX_FILE_BYTES", 4)
    path.write_text(original, encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="too large"):
        load_topic_shortlist(config, "tkg", saved.id)

    monkeypatch.setattr("distill.pipeline.paper_shortlist._MAX_FILE_BYTES", 8_000_000)
    monkeypatch.setattr("distill.pipeline.paper_shortlist._MAX_PAPERS", 0)
    path.write_text(original, encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="too long"):
        load_topic_shortlist(config, "tkg", saved.id)


def test_missing_pointers_explain_what_to_pass(tmp_path: Path) -> None:
    config = _config(tmp_path)
    with pytest.raises(PaperShortlistError, match="no saved paper preview"):
        load_topic_latest(config, "tkg")
    with pytest.raises(PaperShortlistError, match="No saved paper preview"):
        load_library_last(config)
    pointer = config.library_dir / ".distill" / "last-paper-shortlist.json"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text("{}\n", encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="incomplete"):
        load_library_last(config)


def test_unsupported_descriptor_controls_hold_without_writes(tmp_path, monkeypatch):
    config = _config(tmp_path)
    monkeypatch.setattr(shortlist_io, "_SAFE_READ", False)
    monkeypatch.setattr(shortlist_io, "_SAFE_PUBLISH", False)
    monkeypatch.setattr(shortlist_io, "_SAFE_WINDOWS", False)
    with pytest.raises(PaperShortlistError, match="unavailable on this platform"):
        save_paper_shortlist(
            config,
            topic="tkg",
            query="q",
            expansion_queries=[],
            model="local",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
        )
    assert not (config.topic_dir("tkg") / ".distill" / "shortlists").exists()
    with pytest.raises(PaperShortlistError, match="unavailable on this platform"):
        load_topic_shortlist(config, "tkg", "a" * 64)


@pytest.mark.parametrize("replacement", ["symlink", "fifo"])
def test_regular_read_rejects_replacement_at_open_without_blocking(
    tmp_path, monkeypatch, replacement
):
    tmp_path = tmp_path.resolve()
    if replacement == "fifo" and not hasattr(os, "mkfifo"):
        pytest.skip("No native FIFO fixture")
    target = tmp_path / "selection.json"
    target.write_bytes(b"{}")
    unrelated = tmp_path / "unrelated.json"
    unrelated.write_bytes(b"private")
    original_open = os.open
    swapped = False

    def swap_then_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == target.name and kwargs.get("dir_fd") is not None and not swapped:
            swapped = True
            target.unlink()
            if replacement == "symlink":
                target.symlink_to(unrelated)
            else:
                os.mkfifo(target)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    with pytest.raises(PaperShortlistError):
        shortlist_io._read_regular(target, 8)
    assert swapped
    assert unrelated.read_bytes() == b"private"


def test_regular_read_rejects_inode_swap_after_read(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    target = tmp_path / "selection.json"
    target.write_bytes(b"old")
    initial = target.stat()
    original_read = os.read
    swapped = False

    def read_then_swap(fd, count):
        nonlocal swapped
        data = original_read(fd, count)
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == (initial.st_dev, initial.st_ino) and not swapped:
            swapped = True
            target.rename(tmp_path / "retained.json")
            target.write_bytes(b"new")
        return data

    monkeypatch.setattr(os, "read", read_then_swap)
    with pytest.raises(PaperShortlistError, match="changed during read"):
        shortlist_io._read_regular(target, 8)
    assert swapped
    assert target.read_bytes() == b"new"


def test_bounded_read_and_latest_pointer_exact_grammar(tmp_path):
    config = _config(tmp_path)
    directory = config.topic_dir("tkg") / ".distill" / "shortlists"
    directory.mkdir(parents=True)
    pointer = directory / "latest"
    pointer.write_bytes(b"a" * 64 + b"\n")
    assert shortlist_io._read_regular(pointer, 65) == b"a" * 64 + b"\n"
    for invalid in (b"a" * 64, b" " + b"a" * 12 + b"\n", b"a" * 12 + b"\r\n"):
        pointer.write_bytes(invalid)
        with pytest.raises(PaperShortlistError, match="malformed"):
            load_topic_latest(config, "tkg")
    pointer.write_bytes(b"a" * 65 + b"\n")
    with pytest.raises(PaperShortlistError, match="too large"):
        load_topic_latest(config, "tkg")
    library_pointer = config.library_dir / ".distill" / "last-paper-shortlist.json"
    library_pointer.parent.mkdir(parents=True, exist_ok=True)
    library_pointer.write_bytes(b" " * 4097)
    with pytest.raises(PaperShortlistError, match="too large"):
        load_library_last(config)


def test_immutable_link_never_overwrites_insertion_race(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    target = tmp_path / "selection.json"
    original_link = os.link

    def insert_then_link(src, dst, **kwargs):
        (tmp_path / dst).write_bytes(b"other writer")
        return original_link(src, dst, **kwargs)

    monkeypatch.setattr(os, "link", insert_then_link)
    with pytest.raises(PaperShortlistError, match="conflicts with its immutable identity"):
        shortlist_io._publish_immutable(target, b"intended")
    assert target.read_bytes() == b"other writer"
    assert not list(tmp_path.glob(".shortlist-*.tmp"))


def test_immutable_link_reuses_identical_prior_bytes_without_replacement(tmp_path):
    tmp_path = tmp_path.resolve()
    target = tmp_path / "selection.json"
    shortlist_io._publish_immutable(target, b"same")
    first = target.stat()
    shortlist_io._publish_immutable(target, b"same")
    second = target.stat()
    assert (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)
    assert target.read_bytes() == b"same"
    assert not list(tmp_path.glob(".shortlist-*.tmp"))


@pytest.mark.parametrize("ancestor", ["topic", "library"])
def test_shortlist_refuses_symlinked_distill_ancestor_before_publication(tmp_path, ancestor):
    config = _config(tmp_path)
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    guard = outside / "guard"
    guard.write_bytes(b"outside sentinel")
    parent = config.topic_dir("tkg") if ancestor == "topic" else config.library_dir
    parent.mkdir(parents=True, exist_ok=True)
    (parent / ".distill").symlink_to(outside, target_is_directory=True)
    with pytest.raises(PaperShortlistError, match="ancestor must be a real directory"):
        shortlist_io.preflight_shortlist_storage(config, "tkg")
    with pytest.raises(PaperShortlistError, match="ancestor must be a real directory"):
        save_paper_shortlist(
            config,
            topic="tkg",
            query="q",
            expansion_queries=[],
            model="local",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
        )
    assert guard.read_bytes() == b"outside sentinel"
    assert list(outside.iterdir()) == [guard]


def test_anchored_publish_rejects_changed_library_before_creating_children(tmp_path):
    library = tmp_path.resolve() / "library"
    library.mkdir()
    identity = shortlist_io._library_node(library)
    library.rename(library.with_name("prior-library"))
    library.mkdir()
    target = library / "topics" / "tkg" / ".distill" / "shortlists" / ("a" * 64 + ".json")
    with pytest.raises(PaperShortlistError, match="library root changed"):
        shortlist_io._publish_immutable(target, b"own", library=library, library_identity=identity)
    assert list(library.iterdir()) == []


def test_pointer_rename_stays_within_anchored_parent_during_ancestor_swap(tmp_path, monkeypatch):
    library = tmp_path.resolve() / "library"
    parent = library / ".distill"
    parent.mkdir(parents=True)
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    guard = outside / "last-paper-shortlist.json"
    guard.write_bytes(b"outside sentinel")
    identity = shortlist_io._library_node(library)
    target = parent / "last-paper-shortlist.json"
    target.write_bytes(b"old")
    original_rename = os.rename
    swapped = False

    def swap_then_rename(src, dst, **kwargs):
        nonlocal swapped
        if dst == target.name and kwargs.get("src_dir_fd") is not None and not swapped:
            swapped = True
            assert kwargs["src_dir_fd"] == kwargs["dst_dir_fd"]
            original_rename(parent, library / "prior-distill")
            parent.symlink_to(outside, target_is_directory=True)
        return original_rename(src, dst, **kwargs)

    monkeypatch.setattr(os, "rename", swap_then_rename)
    with pytest.raises(PaperShortlistError, match="ancestor changed"):
        shortlist_io._publish_pointer(
            target, b"new", max_bytes=4096, library=library, library_identity=identity
        )
    assert swapped
    assert guard.read_bytes() == b"outside sentinel"
    assert (library / "prior-distill" / target.name).read_bytes() == b"new"


def test_pointer_refuses_symlink_and_replaces_only_anchored_mutable_basename(tmp_path):
    library = tmp_path.resolve() / "library"
    library.mkdir()
    guard = tmp_path.resolve() / "other"
    guard.write_bytes(b"outside")
    target = library / "latest"
    target.symlink_to(guard)
    identity = shortlist_io._library_node(library)
    with pytest.raises(PaperShortlistError, match="pointer is unsafe"):
        shortlist_io._publish_pointer(
            target, b"new", max_bytes=65, library=library, library_identity=identity
        )
    assert guard.read_bytes() == b"outside"
    assert target.is_symlink()
    target.unlink()
    shortlist_io._publish_pointer(
        target, b"first", max_bytes=65, library=library, library_identity=identity
    )
    first = target.stat()
    shortlist_io._publish_pointer(
        target, b"second", max_bytes=65, library=library, library_identity=identity
    )
    assert target.read_bytes() == b"second"
    assert (first.st_dev, first.st_ino) != (target.stat().st_dev, target.stat().st_ino)


def test_shortlist_rejects_raw_parent_components_before_any_io(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    config = DistillConfig(distill_output_dir=base / "alias" / ".." / "target")

    def unexpected(*args, **kwargs):
        pytest.fail("raw parent traversal must be refused before directory or file I/O")

    monkeypatch.setattr(shortlist_io, "_directory_anchor", unexpected)
    with pytest.raises(PaperShortlistError, match="must not contain"):
        shortlist_io.preflight_shortlist_storage(config, "tkg")
    with pytest.raises(PaperShortlistError, match="must not contain"):
        load_topic_shortlist(config, "tkg", "a" * 64)
    with pytest.raises(PaperShortlistError, match="must not contain"):
        load_topic_latest(config, "tkg")
    with pytest.raises(PaperShortlistError, match="must not contain"):
        load_library_last(config)
    with pytest.raises(PaperShortlistError, match="must not contain"):
        save_paper_shortlist(
            config,
            topic="tkg",
            query="q",
            expansion_queries=[],
            model="local",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
        )
    with pytest.raises(PaperShortlistError, match="must not contain"):
        shortlist_io._read_regular(base / "alias" / ".." / "target", 8)
    assert not (base / "target").exists()


def test_save_refuses_existing_library_replaced_after_preflight(tmp_path):
    config = _config(tmp_path)
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    assert admission.library_identity is not None
    library = config.library_dir
    library.rename(library.with_name("prior-library"))
    library.mkdir()
    with pytest.raises(PaperShortlistError, match="root changed after preview preflight"):
        save_paper_shortlist(
            config,
            topic="tkg",
            query="q",
            expansion_queries=[],
            model="local",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
            storage_admission=admission,
        )
    assert list(library.iterdir()) == []


def test_save_without_existing_library_refuses_competing_appearance(tmp_path):
    config = DistillConfig(distill_output_dir=tmp_path.resolve() / "new-library")
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    assert admission.library_identity is None
    config.library_dir.mkdir()
    with pytest.raises(PaperShortlistError, match="appeared after preview preflight"):
        save_paper_shortlist(
            config,
            topic="tkg",
            query="q",
            expansion_queries=[],
            model="local",
            ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
            storage_admission=admission,
        )
    assert list(config.library_dir.iterdir()) == []


def test_new_library_can_be_created_under_original_missing_preflight(tmp_path):
    config = DistillConfig(distill_output_dir=tmp_path.resolve() / "new-library")
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    assert admission.library_identity is None
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="q",
        expansion_queries=[],
        model="local",
        ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
        storage_admission=admission,
    )
    assert load_topic_shortlist(config, "tkg", saved.id).id == saved.id


@pytest.mark.parametrize("field", ["cost_mode", "paper_id"])
def test_shortlist_rejects_duplicate_raw_object_keys_even_with_same_last_value(tmp_path, field):
    config = _config(tmp_path)
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="q",
        expansion_queries=[],
        model="local",
        cost_mode="no-metered",
        ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
    )
    path = config.topic_dir("tkg") / ".distill" / "shortlists" / f"{saved.id}.json"
    original = path.read_text(encoding="utf-8")
    if field == "cost_mode":
        changed = original.replace(
            '"cost_mode": "no-metered"', '"cost_mode": "paid-ok", "cost_mode": "no-metered"', 1
        )
    else:
        changed = original.replace(
            '"paper_id": "2607.00001v1"', '"paper_id": "other", "paper_id": "2607.00001v1"', 1
        )
    assert changed != original
    path.write_text(changed, encoding="utf-8")
    with pytest.raises(PaperShortlistError, match="duplicate object keys"):
        load_topic_shortlist(config, "tkg", saved.id)


def test_library_pointer_rejects_duplicate_id(tmp_path):
    config = _config(tmp_path)
    saved = save_paper_shortlist(
        config,
        topic="tkg",
        query="q",
        expansion_queries=[],
        model="local",
        ranked=[_ranked(_paper("2607.00001v1", "First"), 1.0)],
    )
    pointer = config.library_dir / ".distill" / "last-paper-shortlist.json"
    pointer.write_text(
        '{"id":"' + saved.id + '","id":"' + saved.id + '","topic":"tkg"}\n', encoding="utf-8"
    )
    with pytest.raises(PaperShortlistError, match="duplicate object keys"):
        load_library_last(config)


def test_preview_cost_log_uses_original_root_and_preserves_existing_rows(tmp_path):
    config = _config(tmp_path)
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    shortlist_io.append_preview_cost_log(admission, '{"command":"papers_preview","actual_cost":0}')
    ledger = config.library_dir / ".distill" / "cost_log.jsonl"
    first = ledger.stat()
    shortlist_io.append_preview_cost_log(
        admission, '{"command":"papers_preview","actual_cost":0.1}'
    )
    assert (first.st_dev, first.st_ino) == (ledger.stat().st_dev, ledger.stat().st_ino)
    assert [json.loads(line)["actual_cost"] for line in ledger.read_text().splitlines()] == [0, 0.1]
    config.library_dir.rename(config.library_dir.with_name("prior-library"))
    config.library_dir.mkdir()
    with pytest.raises(PaperShortlistError, match="library root changed"):
        shortlist_io.append_preview_cost_log(
            admission, '{"command":"papers_preview","actual_cost":0.2}'
        )
    assert not ledger.exists()
    assert list(config.library_dir.iterdir()) == []


@pytest.mark.parametrize("target", ["cost_log.jsonl", ".cost_log.jsonl.lock"])
def test_preview_cost_log_refuses_link_without_touching_target(tmp_path, target):
    config = _config(tmp_path)
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    parent = config.library_dir / ".distill"
    parent.mkdir()
    outside = tmp_path.resolve() / "outside"
    outside.write_bytes(b"sentinel")
    (parent / target).symlink_to(outside)
    with pytest.raises(PaperShortlistError):
        shortlist_io.append_preview_cost_log(
            admission, '{"command":"papers_preview","actual_cost":0}'
        )
    assert outside.read_bytes() == b"sentinel"


def test_preview_cost_log_refuses_legacy_only_or_incomplete_tail(tmp_path):
    config = _config(tmp_path)
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    legacy = config.library_dir / "cost_log.jsonl"
    legacy.write_bytes(b'{"actual_cost":1}\n')
    row = '{"command":"papers_preview","actual_cost":0}'
    with pytest.raises(PaperShortlistError, match="Legacy cost ledger migration"):
        shortlist_io.append_preview_cost_log(admission, row)
    current = config.library_dir / ".distill" / "cost_log.jsonl"
    assert not current.exists()
    assert legacy.read_bytes() == b'{"actual_cost":1}\n'
    legacy.unlink()
    current.write_bytes(b'{"partial":')
    with pytest.raises(PaperShortlistError, match="incomplete final row"):
        shortlist_io.append_preview_cost_log(admission, row)
    assert current.read_bytes() == b'{"partial":'


@pytest.mark.parametrize(
    "row", ["[]", "null", "{", '{"x":1,"x":2}', '{"x":{"y":1,"y":2}}', '{"x":NaN}']
)
def test_preview_cost_log_rejects_nonobject_or_ambiguous_json_before_write(tmp_path, row):
    config = _config(tmp_path)
    admission = shortlist_io.preflight_shortlist_storage(config, "tkg")
    with pytest.raises(PaperShortlistError):
        shortlist_io.append_preview_cost_log(admission, row)
    assert not (config.library_dir / ".distill" / "cost_log.jsonl").exists()
