# pyright: strict
"""Shared leaf-section splitting and BM25 ranking for structured Markdown sources.

Both ``distill.pipeline.ask`` excerpt selection and the offline outline-first
evaluation harness (``distill.eval.outline_read_path``) reuse this scorer so
benchmarks measure the exact ranking logic that ships.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "LeafSection",
    "bm25_rank_texts",
    "extract_section_span",
    "iter_markdown_headings",
    "rank_leaf_sections",
    "split_leaf_sections",
]

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_BM25_K1 = 1.2
_BM25_B = 0.75


@dataclass(frozen=True, slots=True)
class LeafSection:
    """One heading block spanning from its heading line to the next heading of any level."""

    heading: str
    level: int
    heading_line: str
    body: str
    start_line: int
    end_line: int


def _next_fence_state(line: str, active_fence: tuple[str, int] | None) -> tuple[str, int] | None:
    match = _FENCE_RE.match(line)
    if match is None:
        return active_fence
    marker = match.group(1)
    if active_fence is None:
        return (marker[0], len(marker))
    fence_char, fence_len = active_fence
    if marker[0] == fence_char and len(marker) >= fence_len and not line[match.end() :].strip():
        return None
    return active_fence


def iter_markdown_headings(lines: Sequence[str]) -> list[tuple[int, int, str, str]]:
    """Return ``(line_index, level, heading_text, raw_line)`` skipping fenced code blocks."""
    headings: list[tuple[int, int, str, str]] = []
    active_fence: tuple[str, int] | None = None
    for idx, line in enumerate(lines):
        new_fence = _next_fence_state(line, active_fence)
        if new_fence != active_fence or active_fence is not None:
            active_fence = new_fence
            continue
        match = _HEADING_RE.match(line.strip())
        if match is not None:
            headings.append((idx, len(match.group(1)), match.group(2).strip(), line))
    return headings


def split_leaf_sections(markdown: str) -> tuple[LeafSection, ...]:
    """Split Markdown into non-overlapping leaf blocks at every heading outside code fences."""
    lines = markdown.split("\n")
    headings = iter_markdown_headings(lines)
    if not headings:
        return ()
    sections: list[LeafSection] = []
    for pos, (start_line, level, heading, raw_line) in enumerate(headings):
        end_line = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
        body = "\n".join(lines[start_line + 1 : end_line]).strip()
        sections.append(
            LeafSection(
                heading=heading,
                level=level,
                heading_line=raw_line,
                body=body,
                start_line=start_line,
                end_line=end_line,
            )
        )
    return tuple(sections)


def _tokenize(text: str, *, min_token_len: int) -> list[str]:
    if min_token_len <= 1:
        return re.findall(r"[a-z0-9]+", text.casefold())
    return [tok for tok in re.findall(r"[a-z0-9]+", text.casefold()) if len(tok) >= min_token_len]


def bm25_rank_texts(
    query: str,
    docs: Sequence[str],
    *,
    headings: Sequence[str] | None = None,
    heading_tf_bonus: int = 0,
    min_token_len: int = 1,
) -> list[tuple[int, float]]:
    """Rank ``docs`` with Robertson-Sparck Jones BM25 (plus optional heading TF bonus).

    Returns ``(index, score)`` sorted by ``(-score, index)``. Documents whose
    tokenized text is empty receive score ``0.0`` and do not distort ``avg_dl``.
    """
    q_terms = _tokenize(query, min_token_len=min_token_len)
    if not q_terms or not docs:
        return []
    tokenized = [_tokenize(doc, min_token_len=min_token_len) for doc in docs]
    non_empty_lengths = [len(toks) for toks in tokenized if toks]
    if not non_empty_lengths:
        return [(idx, 0.0) for idx in range(len(docs))]
    avg_len = sum(non_empty_lengths) / len(non_empty_lengths)
    n_docs = len(non_empty_lengths)
    doc_freq: Counter[str] = Counter()
    for toks in tokenized:
        if toks:
            doc_freq.update(set(toks))
    idfs = {
        term: math.log(1.0 + (n_docs - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5))
        for term in set(q_terms)
    }

    scores: list[tuple[int, float]] = []
    for idx, toks in enumerate(tokenized):
        if not toks:
            scores.append((idx, 0.0))
            continue
        tf = Counter(toks)
        heading_terms: frozenset[str] = (
            frozenset(_tokenize(headings[idx], min_token_len=min_token_len))
            if headings is not None and heading_tf_bonus > 0 and idx < len(headings)
            else frozenset()
        )
        norm = 1.0 - _BM25_B + _BM25_B * (len(toks) / max(1.0, avg_len))
        score = 0.0
        for term in q_terms:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            effective_tf = freq + (heading_tf_bonus if term in heading_terms else 0)
            score += (
                idfs[term] * (effective_tf * (_BM25_K1 + 1.0)) / (effective_tf + _BM25_K1 * norm)
            )
        scores.append((idx, score))
    scores.sort(key=lambda item: (-item[1], item[0]))
    return scores


def rank_leaf_sections(
    query: str,
    sections: Sequence[LeafSection],
    *,
    heading_tf_bonus: int = 2,
    min_token_len: int = 2,
) -> list[tuple[int, float]]:
    """Rank populated leaf sections by BM25 with a heading term bonus.

    Container headings with an empty leaf body score ``0.0`` so they cannot
    win over populated subsections through BM25 length normalization.
    """
    if not sections:
        return []
    docs = [f"{sec.heading}\n{sec.body}" if sec.body else "" for sec in sections]
    headings = [sec.heading for sec in sections]
    return bm25_rank_texts(
        query,
        docs,
        headings=headings,
        heading_tf_bonus=heading_tf_bonus,
        min_token_len=min_token_len,
    )


def extract_section_span(lines: Sequence[str], section: LeafSection) -> str:
    """Extract the winning section cleanly while preventing level-1 full-doc expansion.

    A level-1 winner returns only its own leaf block. A level-2+ winner extends
    through its nested subsections until the next heading of equal or higher
    level outside fenced code blocks, anchored to the winning line index so
    duplicate headings select the exact matched occurrence.
    """
    if section.level <= 1:
        return "\n".join(lines[section.start_line : section.end_line]).strip()
    end_idx = len(lines)
    active_fence: tuple[str, int] | None = None
    for idx in range(section.start_line + 1, len(lines)):
        line = lines[idx]
        new_fence = _next_fence_state(line, active_fence)
        if new_fence != active_fence or active_fence is not None:
            active_fence = new_fence
            continue
        match = _HEADING_RE.match(line.strip())
        if match is not None and len(match.group(1)) <= section.level:
            end_idx = idx
            break
    return "\n".join(lines[section.start_line : end_idx]).strip()
