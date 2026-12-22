"""Tests for deterministic wiki-link citation backlinks ($0 spend)."""

from __future__ import annotations

from pathlib import Path

from distill.library.links import collect_backlink_index, collect_backlinks


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_collect_backlinks_finds_inbound_citations_and_ignores_self_and_hidden(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    _write(
        lib / "topics" / "ai" / "papers" / "p1" / "p1_Insights.md",
        "# Paper 1\n\nSelf reference [[p1_Insights]] should be ignored.\n",
    )
    _write(
        lib / "topics" / "ai" / "ai_Topic_Synthesis.md",
        "# Synthesis\n\nSupported by [[p1_Insights]] and [[topics/ai/papers/p1/p1_Insights|Paper 1]].\n",
    )
    _write(
        lib / "topics" / "ai" / "answers" / "q_Answer.md",
        "# Answer\n\nSee [[p1_Insights|P1]].\n",
    )
    _write(
        lib / ".distill" / "scratch.md",
        "Hidden operational file citing [[p1_Insights]] must be skipped.\n",
    )

    refs = collect_backlinks(lib, "topics/ai/papers/p1/p1_Insights.md")
    assert len(refs) == 3
    sources = {r.source_path for r in refs}
    assert sources == {
        "topics/ai/ai_Topic_Synthesis.md",
        "topics/ai/answers/q_Answer.md",
    }
    assert all(r.line_number == 3 for r in refs)
    assert collect_backlinks(lib, "   ") == []
    assert collect_backlink_index(tmp_path / "missing") == {}
