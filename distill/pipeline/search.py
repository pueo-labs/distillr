"""Search engine for the Distill corpus.

Provides term-frequency based search across all artifact types in a topic,
with preview generation and section extraction for JIT context retrieval.
"""

# pyright: strict

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from distill.config import DistillConfig
from distill.library.confined import read_confined_text
from distill.library.insights import (
    discover_insights,
    insight_content_sha256,
    read_discovered_insight,
)
from distill.library.paths import extract_frontmatter, strip_frontmatter

__all__ = [
    "MAX_SEARCH_QUERY_CHARS",
    "MAX_SEARCH_QUERY_TERMS",
    "MAX_SEARCH_RESULTS",
    "SearchResult",
    "classify_artifact",
    "extract_section",
    "extract_section_with_xrefs",
    "is_corpus_artifact_path",
    "read_search_result",
    "search_all_topics",
    "search_all_topics_queries",
    "search_corpus",
    "search_corpus_queries",
]

MAX_SEARCH_QUERY_CHARS = 4_096
MAX_SEARCH_QUERY_TERMS = 128
MAX_SEARCH_RESULTS = 50
_MAX_CORPUS_ARTIFACT_BYTES = 4 * 1024 * 1024

_BM25_K1 = 1.2
_BM25_B = 0.75
_HEADING_TF_BONUS = 2
_PHRASE_BONUS = 2.0
_EXCLUDED_PHRASE_RE = re.compile(r'(?:^|\s)-"([^"]+)"')
_QUOTED_PHRASE_RE = re.compile(r'"([^"]+)"')
_EXCLUDED_TERM_RE = re.compile(r"(?:^|\s)-([A-Za-z0-9_]+)")

# Patterns for detecting artifact types from file paths/names
_ARTIFACT_TYPE_PATTERNS: list[tuple[str, str]] = [
    ("topic_synthesis", "synthesis"),
    ("corpus_synthesis", "corpus"),
    ("paper_synthesis", "synthesis"),
    ("site_synthesis", "synthesis"),
    ("topic_diff", "diff"),
    ("topic_trends", "trends"),
    ("synthesis", "synthesis"),
    ("insights", "insights"),
    ("paper", "paper"),
    ("content", "insights"),
    ("diff", "diff"),
    ("trends", "trends"),
]


@dataclass(frozen=True)
class SearchResult:
    """A single search hit from the corpus."""

    path: str  # Relative path from library root
    preview: str  # Single line, <= 120 chars, no frontmatter
    score: float  # Relevance score (higher = more relevant)
    artifact_type: str  # insights | synthesis | diff | trends | corpus | paper
    content_sha256: str = ""  # Digest of the exact content snapshot that was ranked
    origin: Literal["source", "derived", "unknown"] = "unknown"
    topic: str = ""  # Owning topic name when ranked across topics


def classify_artifact(
    path: Path,
    relative_path: Path,
    frontmatter: dict[str, str],
) -> tuple[str, Literal["source", "derived", "unknown"]]:
    """Return the search type and source-versus-derived origin for one artifact."""

    return _detect_artifact_type(path, relative_path), _artifact_origin(path, frontmatter)


def is_corpus_artifact_path(config: DistillConfig, path: Path) -> bool:
    """Return whether a path belongs to the searchable topic-artifact namespace."""

    try:
        relative = path.relative_to(config.library_dir)
    except ValueError:
        return False
    parts = relative.parts
    if len(parts) < 3 or parts[0] != "topics" or path.suffix.casefold() != ".md":
        return False
    if any(part.startswith(".") for part in parts[1:]):
        return False
    name = path.stem.casefold()
    return not (
        name.endswith(("_answer", "_audit"))
        or name in {"audit", "answer", "agents", "claude"}
        or (len(parts) > 3 and parts[2].casefold() in {"audits", "reports", "answers"})
    )


def read_search_result(config: DistillConfig, result: SearchResult) -> str | None:
    """Return a hit only if its bounded content still matches the ranked snapshot."""

    content = read_confined_text(
        config.library_dir / result.path,
        config.library_dir,
        max_bytes=_MAX_CORPUS_ARTIFACT_BYTES,
    )
    if content is None or insight_content_sha256(content) != result.content_sha256:
        return None
    return content


@dataclass(frozen=True, slots=True)
class _ParsedQuery:
    terms: list[str]
    phrases: tuple[str, ...] = ()
    excluded_terms: tuple[str, ...] = ()
    excluded_phrases: tuple[str, ...] = ()


def _parse_query(query: str, limit: int) -> _ParsedQuery:
    """Validate and parse BM25 query terms, quoted phrase boosts, and -exclusions."""
    if not 1 <= limit <= MAX_SEARCH_RESULTS:
        raise ValueError(f"search limit must be between 1 and {MAX_SEARCH_RESULTS}")
    if len(query) > MAX_SEARCH_QUERY_CHARS:
        raise ValueError(f"search query exceeds {MAX_SEARCH_QUERY_CHARS} characters")

    excluded_phrases = tuple(
        m.group(1).strip().lower()
        for m in _EXCLUDED_PHRASE_RE.finditer(query)
        if m.group(1).strip()
    )
    cleaned = _EXCLUDED_PHRASE_RE.sub(" ", query)

    phrases = tuple(
        m.group(1).strip().lower()
        for m in _QUOTED_PHRASE_RE.finditer(cleaned)
        if m.group(1).strip()
    )
    excluded_terms = tuple(
        dict.fromkeys(
            tok for m in _EXCLUDED_TERM_RE.finditer(cleaned) for tok in _tokenize_doc(m.group(1))
        )
    )
    positive_text = _EXCLUDED_TERM_RE.sub(" ", cleaned)
    terms = _tokenize(positive_text)
    if len(terms) > MAX_SEARCH_QUERY_TERMS:
        raise ValueError(f"search query exceeds {MAX_SEARCH_QUERY_TERMS} unique terms")
    return _ParsedQuery(
        terms=terms,
        phrases=phrases,
        excluded_terms=excluded_terms,
        excluded_phrases=excluded_phrases,
    )


@dataclass(frozen=True, slots=True)
class _IndexedDoc:
    """One searchable topic artifact prepared for corpus-level BM25 scoring."""

    rel_path: str
    body: str
    artifact_type: str
    content_sha256: str
    origin: Literal["source", "derived", "unknown"]
    term_counts: Counter[str]
    heading_terms: frozenset[str]
    doc_len: int


def _collect_searchable_docs(
    config: DistillConfig,
    topic_dir: Path,
) -> list[_IndexedDoc]:
    """Read and tokenize all valid searchable artifacts in ``topic_dir``."""
    docs: list[_IndexedDoc] = []
    library_root = config.library_dir
    trusted_insights = {
        ref.path: ref for ref in discover_insights(topic_dir, confinement_root=library_root)
    }

    for md_file in topic_dir.rglob("*.md"):
        if not md_file.is_file() or not is_corpus_artifact_path(config, md_file):
            continue
        artifact_name = md_file.name.casefold()
        if artifact_name.endswith("_insights.md"):
            ref = trusted_insights.get(md_file)
            content = read_discovered_insight(ref, library_root) if ref is not None else None
        else:
            content = read_confined_text(
                md_file,
                library_root,
                max_bytes=_MAX_CORPUS_ARTIFACT_BYTES,
            )
        if content is None:
            continue
        frontmatter = extract_frontmatter(content)
        if (
            frontmatter.get("type", "").casefold() in {"audit", "answer", "report", "run_summary"}
            or frontmatter.get("source") == "distill-answer"
        ):
            continue

        body = strip_frontmatter(content)
        if not body.strip():
            continue

        tokens = _tokenize_doc(body)
        if not tokens:
            continue
        rel_path_obj = md_file.relative_to(library_root)
        docs.append(
            _IndexedDoc(
                rel_path=rel_path_obj.as_posix(),
                body=body,
                artifact_type=_detect_artifact_type(md_file, rel_path_obj),
                content_sha256=insight_content_sha256(content),
                origin=_artifact_origin(md_file, frontmatter),
                term_counts=Counter(tokens),
                heading_terms=_extract_heading_terms(body),
                doc_len=len(tokens),
            )
        )
    return docs


def _doc_is_excluded(doc: _IndexedDoc, parsed: _ParsedQuery) -> bool:
    if any(doc.term_counts.get(term, 0) > 0 for term in parsed.excluded_terms):
        return True
    if parsed.excluded_phrases:
        body_lower = doc.body.lower()
        if any(phrase in body_lower for phrase in parsed.excluded_phrases):
            return True
    return False


def _rank_docs(
    docs_with_topic: list[tuple[str, _IndexedDoc]],
    parsed: _ParsedQuery,
    *,
    limit: int,
) -> list[SearchResult]:
    if not docs_with_topic or not parsed.terms:
        return []

    doc_count = len(docs_with_topic)
    avg_dl = sum(doc.doc_len for _, doc in docs_with_topic) / doc_count
    doc_freq = {
        term: sum(1 for _, doc in docs_with_topic if doc.term_counts.get(term, 0) > 0)
        for term in parsed.terms
    }
    idfs = {
        term: math.log(1.0 + (doc_count - df + 0.5) / (df + 0.5)) for term, df in doc_freq.items()
    }

    results: list[SearchResult] = []
    for topic_name, doc in docs_with_topic:
        if _doc_is_excluded(doc, parsed):
            continue
        score = _score_document(doc, parsed.terms, idfs, avg_dl=avg_dl)
        if score <= 0.0:
            continue
        if parsed.phrases:
            body_lower = doc.body.lower()
            score += sum(_PHRASE_BONUS for phrase in parsed.phrases if phrase in body_lower)
        results.append(
            SearchResult(
                path=doc.rel_path,
                preview=_generate_preview(doc.body, parsed.terms),
                score=score,
                artifact_type=doc.artifact_type,
                content_sha256=doc.content_sha256,
                origin=doc.origin,
                topic=topic_name,
            )
        )

    results.sort(key=lambda result: (-result.score, result.path))
    return results[:limit]


def search_corpus(
    config: DistillConfig,
    topic: str,
    query: str,
    *,
    limit: int = 10,
) -> list[SearchResult]:
    """Search all artifacts in a topic with whole-word BM25 ranking."""
    return search_corpus_queries(config, topic, (query,), limit=limit)[0]


def search_corpus_queries(
    config: DistillConfig,
    topic: str,
    queries: Sequence[str],
    *,
    limit: int = 10,
) -> list[list[SearchResult]]:
    """Rank multiple queries against one topic in a single file-read/tokenization pass."""
    parsed_queries = [_parse_query(query, limit) for query in queries]
    if not parsed_queries:
        return []
    if not any(parsed.terms for parsed in parsed_queries):
        return [[] for _ in parsed_queries]

    topic_dir = config.topic_dir(topic)
    if not topic_dir.exists():
        return [[] for _ in parsed_queries]

    docs_with_topic = [("", doc) for doc in _collect_searchable_docs(config, topic_dir)]
    return [
        _rank_docs(docs_with_topic, parsed, limit=limit) if parsed.terms else []
        for parsed in parsed_queries
    ]


def search_all_topics(
    config: DistillConfig,
    query: str,
    *,
    limit: int = 10,
) -> list[SearchResult]:
    """Search across every corpus topic with unified library-wide BM25 ranking."""
    return search_all_topics_queries(config, (query,), limit=limit)[0]


def search_all_topics_queries(
    config: DistillConfig,
    queries: Sequence[str],
    *,
    limit: int = 10,
) -> list[list[SearchResult]]:
    """Rank multiple queries across every corpus topic in a single collection pass."""
    from distill.library import Library

    parsed_queries = [_parse_query(query, limit) for query in queries]
    if not parsed_queries:
        return []
    if not any(parsed.terms for parsed in parsed_queries):
        return [[] for _ in parsed_queries]

    topics = Library(config).get_corpus_topics()
    if not topics:
        return [[] for _ in parsed_queries]

    docs_with_topic: list[tuple[str, _IndexedDoc]] = []
    for topic_name in topics:
        topic_dir = config.topic_dir(topic_name)
        if not topic_dir.exists():
            continue
        for doc in _collect_searchable_docs(config, topic_dir):
            docs_with_topic.append((topic_name, doc))

    return [
        _rank_docs(docs_with_topic, parsed, limit=limit) if parsed.terms else []
        for parsed in parsed_queries
    ]


def _artifact_origin(
    path: Path, frontmatter: dict[str, str]
) -> Literal["source", "derived", "unknown"]:
    kind = frontmatter.get("type", "").casefold()
    name = path.stem.casefold()
    if (
        kind
        in {
            "insights",
            "synthesis",
            "corpus_synthesis",
            "topic_synthesis",
            "paper_synthesis",
            "site_synthesis",
            "diff",
            "trends",
        }
        or name in {"insights", "synthesis", "diff", "trends"}
        or name.endswith(("_insights", "_synthesis", "_diff", "_trends"))
    ):
        return "derived"
    if (
        kind in {"content", "paper", "transcript"}
        or name in {"content", "paper", "transcript"}
        or name.endswith(("_content", "_paper", "_transcript"))
    ):
        return "source"
    return "unknown"


def extract_section(content: str, section_name: str) -> tuple[str, bool]:
    """Extract a section by heading name from markdown content.

    Returns (content, found). If not found, returns (full_content, False).
    """
    lines = content.split("\n")
    target = section_name.strip().lower()

    # Find the heading line
    start_idx = -1
    start_level = 0

    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#"):
            heading_match = re.match(r"^(#{1,6})\s+(.*)", stripped)
            if heading_match:
                level = len(heading_match.group(1))
                heading_text = heading_match.group(2).strip().lower()
                if heading_text == target:
                    start_idx = i
                    start_level = level
                    break

    if start_idx < 0:
        return (content, False)

    # Find the end: next heading of equal or higher level
    end_idx = len(lines)
    for i in range(start_idx + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped.startswith("#"):
            heading_match = re.match(r"^(#{1,6})\s+", stripped)
            if heading_match:
                level = len(heading_match.group(1))
                if level <= start_level:
                    end_idx = i
                    break

    section_lines = lines[start_idx:end_idx]
    return ("\n".join(section_lines).strip(), True)


_SECTION_XREF_RE = re.compile(r"\bsee\s+([A-Z][A-Za-z0-9 _-]{1,40})", re.IGNORECASE)


def _heading_titles(content: str) -> list[str]:
    titles: list[str] = []
    for line in content.split("\n"):
        match = re.match(r"^#{1,6}\s+(.+?)\s*$", line.strip())
        if match:
            titles.append(match.group(1).strip())
    return titles


def append_section_xrefs(
    content: str,
    primary: str,
    *,
    primary_heading: str,
    max_xrefs: int = 2,
) -> tuple[str, tuple[str, ...]]:
    """Append up to ``max_xrefs`` explicit ``see <Heading>`` sections referenced in ``primary``."""
    if max_xrefs <= 0:
        return (primary, ())

    titles = _heading_titles(content)
    seen_lower = {primary_heading.strip().casefold()}
    parts = [primary]
    appended: list[str] = []

    for ref_match in _SECTION_XREF_RE.finditer(primary):
        if len(appended) >= max_xrefs:
            break
        ref_key = ref_match.group(1).strip().casefold()
        for title in titles:
            title_key = title.casefold()
            if title_key in seen_lower:
                continue
            if ref_key == title_key or title_key in ref_key or ref_key in title_key:
                xref_body, xref_found = extract_section(content, title)
                if xref_found:
                    seen_lower.add(title_key)
                    parts.append(xref_body)
                    appended.append(title)
                break
    return ("\n\n".join(parts), tuple(appended))


def extract_section_with_xrefs(
    content: str,
    section_name: str,
    *,
    max_xrefs: int = 2,
) -> tuple[str, bool, tuple[str, ...]]:
    """Extract a section plus bounded explicit cross-referenced sections.

    Follows explicit ``see <Heading>`` references within the extracted section
    to matching headings in the same document (for example, appendix exceptions
    or footnotes), returning ``(combined_text, found, appended_headings)``.
    """
    primary, found = extract_section(content, section_name)
    if not found or max_xrefs <= 0:
        return (primary, found, ())
    combined, appended = append_section_xrefs(
        content,
        primary,
        primary_heading=section_name,
        max_xrefs=max_xrefs,
    )
    return (combined, True, appended)


def _tokenize_doc(text: str) -> list[str]:
    """Tokenize text into whole-word lowercase terms, preserving multiplicities."""
    return [t for t in re.split(r"[\s\W]+", text.lower()) if t]


def _tokenize(text: str) -> list[str]:
    """Tokenize text into unique lowercase terms while preserving order."""
    return list(dict.fromkeys(_tokenize_doc(text)))


def _extract_heading_terms(body: str) -> frozenset[str]:
    """Return unique whole-word terms appearing in markdown headings."""
    terms: set[str] = set()
    for line in body.split("\n"):
        stripped = line.strip()
        if stripped.startswith("#"):
            terms.update(_tokenize_doc(stripped))
    return frozenset(terms)


def _detect_artifact_type(path: Path, relative_path: Path) -> str:
    """Detect artifact type from filename, falling back to relative parent dirs.

    ``relative_path`` must be ``path`` expressed relative to the library root;
    parent-directory classification (``papers/``, ``sites/``) is intentionally
    scoped to the corpus tree, since ``path.parts`` includes absolute ancestors
    that may legitimately contain the same names (e.g. a library configured
    under ``/home/alice/papers/library``).
    """
    name = path.stem.lower()
    for pattern, atype in _ARTIFACT_TYPE_PATTERNS:
        if pattern in name:
            return atype
    # Check parent directory names within the library tree only.
    parts = [p.lower() for p in relative_path.parts]
    if "papers" in parts:
        return "paper"
    if "sites" in parts:
        return "insights"
    return "insights"


def _score_document(
    doc: _IndexedDoc,
    terms: list[str],
    idfs: dict[str, float],
    *,
    avg_dl: float,
) -> float:
    """Score one document with whole-word BM25 (IDF + length normalization, no type boost)."""
    score = 0.0
    norm = 1.0 - _BM25_B + _BM25_B * (doc.doc_len / max(avg_dl, 1.0))
    for term in terms:
        tf = doc.term_counts.get(term, 0)
        if tf <= 0:
            continue
        effective_tf = tf + (_HEADING_TF_BONUS if term in doc.heading_terms else 0)
        denom = effective_tf + _BM25_K1 * norm
        score += idfs[term] * (effective_tf * (_BM25_K1 + 1.0)) / denom
    return score


def _generate_preview(body: str, terms: list[str]) -> str:
    """Generate a single-line preview <=120 chars from artifact content."""
    lines = body.split("\n")
    term_set = set(terms)

    # Find first line containing a whole-word query term match
    best_line = ""
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        # Skip pure heading markers
        if re.match(r"^#{1,6}\s*$", stripped):
            continue
        if term_set & set(_tokenize_doc(stripped)):
            best_line = stripped
            break

    # Fall back to first non-empty line after frontmatter
    if not best_line:
        for line in lines:
            stripped = line.strip()
            if stripped and not re.match(r"^#{1,6}\s*$", stripped):
                best_line = stripped
                break

    if not best_line:
        return ""

    # Strip markdown formatting
    cleaned = _strip_markdown(best_line)

    # Truncate at word boundary to 120 chars
    return _truncate_at_word(cleaned, 120)


def _strip_markdown(text: str) -> str:
    """Strip markdown formatting from text."""
    # Remove heading markers
    text = re.sub(r"^#{1,6}\s+", "", text)
    # Replace bold with content
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    # Replace italic with content
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    # Replace links with text
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Replace inline code with content
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # Remove remaining markdown chars
    text = re.sub(r"^[-*+]\s+", "", text)
    return text.strip()


def _truncate_at_word(text: str, max_len: int) -> str:
    """Truncate text at a word boundary without exceeding max_len."""
    if len(text) <= max_len:
        return text
    if max_len <= 3:
        return text[:max_len]
    budget = max_len - 3
    truncated = text[:budget]
    last_space = truncated.rfind(" ")
    if last_space > budget // 2:
        return truncated[:last_space].rstrip() + "..."
    return truncated.rstrip() + "..."
