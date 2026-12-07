"""Behavioral and boundary branch tests for distill.library.paths."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from distill.library import paths


class TestAtomicWritesAndLocks:
    def test_atomic_write_text_and_bytes_clean_up_temp_file_on_replace_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target_text = tmp_path / "nested" / "note.md"
        target_bytes = tmp_path / "nested" / "blob.bin"

        def fail_replace(_source: Path, _target: Path) -> None:
            raise OSError("replace failed")

        monkeypatch.setattr(paths, "_replace_with_retry", fail_replace)

        with pytest.raises(OSError, match="replace failed"):
            paths.atomic_write_text(target_text, "hello")
        assert not target_text.exists()
        assert list(target_text.parent.glob("*.tmp")) == []

        with pytest.raises(OSError, match="replace failed"):
            paths.atomic_write_bytes(target_bytes, b"binary")
        assert not target_bytes.exists()
        assert list(target_bytes.parent.glob("*.tmp")) == []

    def test_atomic_write_bytes_and_replace_helpers_persist_expected_content(
        self, tmp_path: Path
    ) -> None:
        blob = tmp_path / "bin" / "data.bin"
        paths.atomic_write_bytes(blob, b"\x00\x01\x02")
        assert blob.read_bytes() == b"\x00\x01\x02"

        staged_dir = tmp_path / "staged"
        staged_text = staged_dir / "note.md"
        paths.atomic_replace_text(staged_text, "clean")
        assert staged_text.read_text(encoding="utf-8") == "clean"
        assert list(staged_dir.glob(".distill-write-*.lock")) == []

        staged_json = staged_dir / "state.json"
        paths.atomic_replace_json(staged_json, {"ok": True})
        assert json.loads(staged_json.read_text(encoding="utf-8")) == {"ok": True}
        assert staged_json.read_text(encoding="utf-8").endswith("\n")

        locked_json = tmp_path / "locked.json"
        paths.atomic_write_json(locked_json, {"count": 2})
        assert json.loads(locked_json.read_text(encoding="utf-8")) == {"count": 2}

        with pytest.raises(ValueError):
            paths.atomic_write_json(locked_json, {"bad": float("nan")})

    def test_replace_with_retry_handles_retryable_non_retryable_and_timeout(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert paths._is_retryable_replace_error(PermissionError("locked")) == (os.name == "nt")

        src = tmp_path / "src.tmp"
        dst = tmp_path / "dst.txt"
        src.write_text("updated", encoding="utf-8")

        real_replace = Path.replace
        attempts = 0

        def fail_once(self: Path, target: Path) -> Path:
            nonlocal attempts
            if self == src and attempts == 0:
                attempts += 1
                raise PermissionError("sharing violation")
            return real_replace(self, target)

        monkeypatch.setattr(paths, "_is_retryable_replace_error", lambda _err: True)
        monkeypatch.setattr(paths.time, "sleep", lambda _s: None)
        monkeypatch.setattr(Path, "replace", fail_once)

        paths._replace_with_retry(src, dst)
        assert attempts == 1
        assert dst.read_text(encoding="utf-8") == "updated"

        # Non-retryable PermissionError raises immediately
        src2 = tmp_path / "src2.tmp"
        src2.write_text("second", encoding="utf-8")
        monkeypatch.setattr(paths, "_is_retryable_replace_error", lambda _err: False)
        monkeypatch.setattr(
            Path,
            "replace",
            lambda _self, _target: (_ for _ in ()).throw(PermissionError("denied")),
        )
        with pytest.raises(PermissionError, match="denied"):
            paths._replace_with_retry(src2, dst)

        # Retryable PermissionError past deadline raises
        monkeypatch.setattr(paths, "_is_retryable_replace_error", lambda _err: True)
        ticks = iter((0.0, 10.0))
        monkeypatch.setattr(paths.time, "monotonic", lambda: next(ticks, 10.0))
        with pytest.raises(PermissionError, match="denied"):
            paths._replace_with_retry(src2, dst)

    def test_text_write_lock_is_reentrant_on_same_thread(self, tmp_path: Path) -> None:
        target = tmp_path / "reentrant.md"
        with paths.text_write_lock(target), paths.text_write_lock(target):
            paths.atomic_write_text(target, "nested")
        assert target.read_text(encoding="utf-8") == "nested"

    def test_workspace_output_path_sanitizes_and_falls_back(self, tmp_path: Path) -> None:
        library = tmp_path / "library"
        library.mkdir()

        regular = paths.workspace_output_path(library, "report: 2026?.md")
        assert regular.parent == tmp_path / "output"
        assert regular.parent.is_dir()
        assert regular.name == "report- 2026-.md"

        fallback = paths.workspace_output_path(library, "...   ")
        assert fallback == tmp_path / "output" / "untitled"


class TestAtomicUpdateText:
    def test_rejects_negative_max_bytes_and_missing_file_without_default(
        self, tmp_path: Path
    ) -> None:
        target = tmp_path / "state.txt"

        with pytest.raises(ValueError, match="non-negative"):
            paths.atomic_update_text(target, lambda s: (s, s), max_bytes=-1)

        with pytest.raises(FileNotFoundError):
            paths.atomic_update_text(target, lambda s: (s, s))

    def test_creates_missing_file_and_skips_unchanged_rewrite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / "state.txt"

        # Creates file when missing default is provided even if update returns same text
        result = paths.atomic_update_text(target, lambda s: (s, f"created:{s}"), missing="seed")
        assert result == "created:seed"
        assert target.read_text(encoding="utf-8") == "seed"

        # Unchanged update on existing file skips disk write
        writes: list[str] = []
        real_write = paths._atomic_write_text_unlocked

        def spy_write(path: Path, content: str) -> None:
            writes.append(content)
            real_write(path, content)

        monkeypatch.setattr(paths, "_atomic_write_text_unlocked", spy_write)

        assert paths.atomic_update_text(target, lambda s: (s, "noop")) == "noop"
        assert writes == []

        assert paths.atomic_update_text(target, lambda s: (s + "!", "changed")) == "changed"
        assert writes == ["seed!"]
        assert target.read_text(encoding="utf-8") == "seed!"

    def test_enforces_max_bytes_and_recovers_invalid_state(self, tmp_path: Path) -> None:
        target = tmp_path / "bounded.txt"
        target.write_text("hello", encoding="utf-8")

        # Within max_bytes succeeds
        res = paths.atomic_update_text(target, lambda s: (s.upper(), len(s)), max_bytes=10)
        assert res == 5
        assert target.read_text(encoding="utf-8") == "HELLO"

        # Exceeds max_bytes without recover_invalid raises ValueError
        with pytest.raises(ValueError, match="exceeds the 3-byte limit"):
            paths.atomic_update_text(target, lambda s: (s, s), max_bytes=3)

        # Exceeds max_bytes with recover_invalid recovers
        recovered = paths.atomic_update_text(
            target,
            lambda s: (s + "-ok", s),
            max_bytes=3,
            recover_invalid=lambda _exc: "reset",
        )
        assert recovered == "reset"
        assert target.read_text(encoding="utf-8") == "reset-ok"

        # Invalid UTF-8 recovers when recover_invalid is provided
        target.write_bytes(b"\xff\xfe")
        recovered_utf8 = paths.atomic_update_text(
            target,
            lambda s: (s + "-clean", s),
            recover_invalid=lambda _exc: "fresh",
        )
        assert recovered_utf8 == "fresh"
        assert target.read_text(encoding="utf-8") == "fresh-clean"


class TestSlugAndPathHelpers:
    def test_provenance_frontmatter_maps_all_fields(self) -> None:
        prov = paths.ProvenanceFields(
            model="test-model",
            model_version="2026-01",
            temperature=0.2,
            prompt_id="insights-v1",
        )
        assert paths.provenance_frontmatter(prov) == {
            "model": "test-model",
            "model_version": "2026-01",
            "temperature": 0.2,
            "prompt_id": "insights-v1",
        }

    @pytest.mark.parametrize(
        ("slug", "expected"),
        [
            ("", False),
            ("bad\x00name", False),
            ("a/b", False),
            ("a\\b", False),
            ("c:file", False),
            (".", False),
            ("..", False),
            ("con", False),
            ("CON.md", False),
            ("lpt9.txt", False),
            ("safe-slug_1", True),
            ("note.md", True),
        ],
    )
    def test_is_safe_path_slug_enforces_all_guards(self, slug: str, expected: bool) -> None:
        assert paths.is_safe_path_slug(slug) is expected

    def test_sanitize_topic_rejects_non_string(self) -> None:
        assert paths.sanitize_topic(12345) == "untitled"
        assert paths.sanitize_topic(None) == "untitled"

    def test_sanitize_path_component_and_slugify_prefix_windows_reserved_names(self) -> None:
        assert paths.sanitize_path_component("CON") == "_CON"
        assert paths.sanitize_path_component("aux.txt") == "_aux.txt"
        assert paths.slugify_title("nul") == "_nul"
        assert paths.slugify_title("PRN", source_id="ab12") == "_prn_ab12"

    def test_site_name_from_url_strips_credentials_and_www(self) -> None:
        assert paths.site_name_from_url("https://user:secret@www.Example.COM/page") == "example.com"
        assert paths.site_name_from_url("https://www.docs.example.org:8443/a") == (
            "docs.example.org-8443"
        )
        assert paths.site_name_from_url("not-a-url") == "site"

    def test_resolve_slug_collision_handles_missing_and_corrupt_meta(self, tmp_path: Path) -> None:
        # Existing directory without .source_meta.json collides -> _2
        (tmp_path / "topic").mkdir()
        assert paths.resolve_slug_collision(tmp_path, "topic", "paper", "p1") == "topic_2"

        # Existing _2 directory with invalid JSON collides -> _3
        dir2 = tmp_path / "topic_2"
        dir2.mkdir()
        (dir2 / ".source_meta.json").write_text("{broken json", encoding="utf-8")

        # Existing _3 directory with non-mapping JSON collides -> _4
        dir3 = tmp_path / "topic_3"
        dir3.mkdir()
        (dir3 / ".source_meta.json").write_text("[]", encoding="utf-8")

        assert paths.resolve_slug_collision(tmp_path, "topic", "paper", "p1") == "topic_4"


class TestArtifactReadWriteAndNormalization:
    def test_artifact_write_exists_and_read_round_trip(self, tmp_path: Path) -> None:
        assert not paths.artifact_exists(tmp_path, "insights", identity="doc1")

        written = paths.write_text_artifact(tmp_path, "insights", "# Body\n", identity="doc1")
        assert written == tmp_path / "doc1_Insights.md"
        assert paths.artifact_exists(tmp_path, "insights", identity="doc1")
        assert paths.read_artifact(tmp_path, "insights", identity="doc1") == "# Body\n"

    def test_normalize_markdown_headings_respects_fences_and_unwraps_bold_headings(self) -> None:
        raw = "\n".join(
            [
                "**## Top Heading**",
                "  **### Indented**",
                "## **Valid Bold Inside**",
                "Normal line",
                "```markdown",
                "**## Inside Backtick Fence**",
                "```",
                "~~~",
                "**## Inside Tilde Fence**",
                "~~~",
                "**#### After Fence**",
            ]
        )
        normalized = paths.normalize_markdown_headings(raw)
        assert normalized.splitlines() == [
            "## Top Heading",
            "  ### Indented",
            "## **Valid Bold Inside**",
            "Normal line",
            "```markdown",
            "**## Inside Backtick Fence**",
            "```",
            "~~~",
            "**## Inside Tilde Fence**",
            "~~~",
            "#### After Fence",
        ]

    def test_normalize_dashes_replaces_outside_fences_only(self) -> None:
        em = "\u2014"
        raw = "\n".join(
            [
                f"Alpha{em}Beta",
                f"Gamma {em} Delta",
                "```text",
                f"Keep {em} inside code",
                "```",
                "~~~",
                f"Keep {em} inside tilde",
                "~~~",
                f"Final {em} prose",
            ]
        )
        normalized = paths.normalize_dashes(raw)
        assert normalized.splitlines() == [
            "Alpha - Beta",
            "Gamma - Delta",
            "```text",
            f"Keep {em} inside code",
            "```",
            "~~~",
            f"Keep {em} inside tilde",
            "~~~",
            "Final - prose",
        ]

    def test_render_and_write_markdown_artifact_respect_source_capture_and_frontmatter(
        self, tmp_path: Path
    ) -> None:
        em = "\u2014"
        body = f"**## Heading**\n\nText {em} detail.\n"

        # Authored type normalizes dashes and applies frontmatter
        authored = paths.render_markdown_artifact(
            "insights",
            body,
            frontmatter={"title": "Demo", "empty": ""},
        )
        assert "## Heading" in authored
        assert "Text - detail." in authored
        assert 'title: "Demo"' in authored

        # Source capture type preserves verbatim punctuation and omits frontmatter when None
        receipt = paths.render_markdown_artifact("paper", body, frontmatter=None)
        assert "## Heading" in receipt
        assert f"Text {em} detail." in receipt
        assert not receipt.startswith("---")

        out_path = paths.write_markdown_artifact(
            tmp_path,
            "insights",
            body,
            identity="demo",
            frontmatter={"title": "Demo"},
        )
        assert out_path.read_text(encoding="utf-8") == authored


class TestFrontmatterParsingAndSerialization:
    def test_parse_scalar_or_list_handles_scalars_lists_invalid_json_and_deep_nesting(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert paths._parse_scalar_or_list("plain text") == "plain text"
        assert paths._parse_scalar_or_list('["a", 2]') == ["a", "2"]
        assert paths._parse_scalar_or_list("[not valid json]") == "[not valid json]"

        def raise_recursion(_raw: str) -> object:
            raise RecursionError("maximum recursion depth exceeded")

        monkeypatch.setattr(paths.json, "loads", raise_recursion)
        deep = "[[[[nested]]]]"
        assert paths._parse_scalar_or_list(deep) == deep

    def test_apply_frontmatter_carries_forward_lists_and_drops_legacy_title_keys(self) -> None:
        existing = (
            '---\npaper_title: "Legacy"\ntags: ["alpha", "beta"]\nnote: "keep"\n---\n\n# Body\n'
        )
        updated = paths.apply_frontmatter(
            existing,
            {"title": "Canonical", "unused": "", "nested": {}},
        )
        assert "paper_title:" not in updated
        assert 'title: "Canonical"' in updated
        assert 'tags: ["alpha", "beta"]' in updated
        assert 'note: "keep"' in updated
        assert updated.endswith("# Body\n")

    def test_frontmatter_contract_predicates_reject_malformed_shapes(self) -> None:
        assert not paths._dump_frontmatter_round_trips_keys({"a": "1"}, result="no fence")
        assert not paths._dump_frontmatter_round_trips_keys(
            {"a": "1"}, result='---\na: "1"\n---\nextra'
        )
        assert not paths._apply_frontmatter_shape("body", {"a": "1"}, result="no fence")
        assert not paths._apply_frontmatter_shape(
            "body", {"a": "1"}, result='---\na: "1"\n---\n\nbody'
        )
        assert not paths._apply_frontmatter_shape(
            "body", {"a": "1", "b": "2"}, result='---\na: "1"\n---\n\nbody\n'
        )

    def test_split_extract_and_unquote_frontmatter_edge_cases(self) -> None:
        assert paths._split_physical_lines("") == []
        assert paths.split_frontmatter("") == (None, "")

        # Opening line with extra text after --- is not a frontmatter fence
        not_fence = "--- extra\nkey: val\n---\nbody"
        assert paths.split_frontmatter(not_fence) == (None, not_fence)

        # Unclosed frontmatter returns (None, content)
        unclosed = "---\nkey: val\nbody"
        assert paths.split_frontmatter(unclosed) == (None, unclosed)

        # Lines without ':' and lines with empty keys are ignored; bad JSON escapes fall back
        mixed = (
            "---\n"
            "# comment without colon\n"
            ": missing-key\n"
            'good: "escaped \\"quote\\""\n'
            'bad_escape: "raw \\x value"\n'
            "---\n"
            "body\n"
        )
        extracted = paths.extract_frontmatter(mixed)
        assert extracted == {
            "good": 'escaped "quote"',
            "bad_escape": "raw \\x value",
        }

    def test_dump_frontmatter_and_yaml_value_types(self) -> None:
        dumped = paths.dump_frontmatter(
            {
                "": "skipped-empty-key",
                "none_val": None,
                "empty_str": "",
                "empty_list": [],
                "empty_dict": {},
                "flag_true": True,
                "flag_false": False,
                "count": 42,
                "ratio": 0.75,
                "items": ["x", 1, False],
                "meta": {"b": 2, "a": 1},
                "title": "Hello",
            }
        )
        assert "none_val" not in dumped
        assert "empty_str" not in dumped
        assert "empty_list" not in dumped
        assert "empty_dict" not in dumped
        assert "flag_true: true" in dumped
        assert "flag_false: false" in dumped
        assert "count: 42" in dumped
        assert "ratio: 0.75" in dumped
        assert 'items: ["x", 1, false]' in dumped
        assert 'meta: {"a": 1, "b": 2}' in dumped
        assert 'title: "Hello"' in dumped

    def test_base_frontmatter_and_tags_for_all_branches(self) -> None:
        minimal = paths.base_frontmatter(artifact_type="insights", title="Title")
        assert minimal["title"] == "Title"
        assert minimal["type"] == "insights"
        assert "model" not in minimal

        prov = paths.ProvenanceFields(
            model="prov-model",
            model_version="v1",
            temperature=0.0,
            prompt_id="p1",
        )
        merged = paths.base_frontmatter(
            artifact_type="insights",
            title="Primary Title",
            extra={
                "title": "Should Not Overwrite",
                "topic": "ai",
                "model": "explicit-model",
                "custom": "yes",
            },
            provenance=prov,
        )
        assert merged["title"] == "Primary Title"
        assert merged["topic"] == "ai"
        assert merged["custom"] == "yes"
        assert merged["model"] == "explicit-model"
        assert merged["model_version"] == "v1"
        assert merged["temperature"] == 0.0
        assert merged["prompt_id"] == "p1"

        assert paths.tags_for() == []
        assert paths.tags_for("AI & ML", "arxiv", "", "youtube") == [
            "distill/AI_and_ML",
            "source/arxiv",
            "source/youtube",
        ]
