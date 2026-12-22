# pyright: strict
"""Deterministic Living Evidence Matrix over captured corpus artifacts ($0 spend).

Compiles a structured source-by-source evidence matrix (Markdown table or JSON)
across one topic or the entire library from existing Markdown artifacts, YAML
frontmatter, and verification sidecars. No model calls or network access.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from distill.config import DistillConfig
from distill.library import Library
from distill.library.confined import read_confined_text
from distill.library.insights import (
    InsightRef,
    discover_insights,
    insight_content_sha256,
    verify_sidecar_for_insight,
)
from distill.library.links import collect_backlink_index
from distill.library.paths import extract_frontmatter
from distill.library.verify_sidecar import parse_verify_sidecar
from distill.parsing import strict_json_loads
from distill.prompts.registry import PROMPT_IDS

__all__ = [
    "EvidenceMatrix",
    "EvidenceMatrixRow",
    "VerificationState",
    "build_evidence_matrix",
    "evidence_matrix_to_dict",
    "render_evidence_matrix_markdown",
]

VerificationState = Literal["verified", "flagged", "unchecked", "invalid"]
_MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
_MAX_SIDECAR_BYTES = 512 * 1024
_CURRENT_PROMPT_IDS: frozenset[str] = frozenset(PROMPT_IDS.values())


@dataclass(frozen=True, slots=True)
class EvidenceMatrixRow:
    """One captured source row in the deterministic evidence matrix."""

    topic: str
    source_id: str
    title: str
    source_type: str
    date: str
    artifact_path: str
    verification_status: VerificationState
    flagged_claims: int
    caption_coverage: str
    caption_duration_known: bool | None
    prompt_stale: bool
    cited_by_count: int = 0


@dataclass(frozen=True, slots=True)
class EvidenceMatrix:
    """Corpus-level deterministic evidence matrix and rollup counts."""

    scope: str
    topics: tuple[str, ...]
    rows: tuple[EvidenceMatrixRow, ...]
    verified_count: int
    flagged_count: int
    unchecked_count: int
    invalid_count: int
    partial_coverage_count: int
    stale_prompt_count: int


def _source_type_from_path(rel_path: str, frontmatter: dict[str, str]) -> str:
    lowered = rel_path.casefold()
    if "/papers/" in lowered:
        return "paper"
    if "/channels/" in lowered or "/videos/" in lowered:
        return "video"
    if "/sites/" in lowered:
        return "site"
    if "/local/" in lowered:
        return "local"
    kind = frontmatter.get("source_type") or frontmatter.get("type") or "source"
    return kind.strip().casefold() or "source"


def _canonical_sidecar_status(
    parsed: object,
    content_sha: str,
) -> tuple[VerificationState, int] | None:
    canonical = parse_verify_sidecar(parsed)
    if canonical is None:
        return None
    if canonical.insight_sha256 and canonical.insight_sha256 != content_sha:
        return ("invalid", 0)
    if canonical.flags:
        return ("flagged", len(canonical.flags))
    if canonical.has_usable_coverage:
        return ("verified", 0)
    return ("unchecked", 0)


def _sidecar_status(
    ref: InsightRef,
    content: str,
    library_root: Path,
) -> tuple[VerificationState, int]:
    sidecar = verify_sidecar_for_insight(ref.path)
    if not sidecar.is_file():
        return ("unchecked", 0)
    raw = read_confined_text(sidecar, library_root, max_bytes=_MAX_SIDECAR_BYTES)
    if raw is None:
        return ("invalid", 0)
    try:
        parsed = strict_json_loads(raw)
    except (RecursionError, ValueError):
        return ("invalid", 0)
    if not isinstance(parsed, dict):
        return ("invalid", 0)
    payload = cast(dict[str, object], parsed)
    content_sha = insight_content_sha256(content)
    canonical_status = _canonical_sidecar_status(payload, content_sha)
    if canonical_status is not None:
        return canonical_status
    expected_sha = payload.get("content_sha256")
    if isinstance(expected_sha, str) and expected_sha and expected_sha != content_sha:
        return ("invalid", 0)
    raw_flagged = payload.get("flagged_claims")
    flagged_count = len(cast(list[object], raw_flagged)) if isinstance(raw_flagged, list) else 0
    raw_unsupported = payload.get("unsupported_count")
    if isinstance(raw_unsupported, int) and not isinstance(raw_unsupported, bool):
        flagged_count = max(flagged_count, raw_unsupported)
    status_val = str(payload.get("status", "")).strip().lower()
    if flagged_count > 0 or status_val == "flagged":
        return ("flagged", flagged_count)
    if status_val in {"verified", "clean", "passed", "ok"}:
        return ("verified", 0)
    return ("unchecked", 0)


def _row_from_ref(
    topic: str,
    ref: InsightRef,
    library_root: Path,
    *,
    cited_by_count: int = 0,
) -> EvidenceMatrixRow | None:
    content = read_confined_text(ref.path, library_root, max_bytes=_MAX_ARTIFACT_BYTES)
    if content is None:
        return None
    fm = extract_frontmatter(content)
    rel_path = ref.path.relative_to(library_root).as_posix()
    title = (
        fm.get("title") or fm.get("video_title") or fm.get("paper_title") or ref.source_id
    ).strip()
    date = (
        fm.get("published")
        or fm.get("upload_date")
        or fm.get("date")
        or fm.get("captured_at")
        or "unknown"
    ).strip()
    verification_status, flagged_claims = _sidecar_status(ref, content, library_root)
    caption_coverage = fm.get("caption_text_coverage", "").strip() or "n/a"
    raw_dur = fm.get("caption_duration_known", "").strip().lower()
    caption_duration_known: bool | None = (
        True if raw_dur == "true" else False if raw_dur == "false" else None
    )
    prompt_id = fm.get("prompt_id", "").strip().strip('"')
    prompt_stale = bool(prompt_id and prompt_id not in _CURRENT_PROMPT_IDS)
    return EvidenceMatrixRow(
        topic=topic,
        source_id=ref.source_id,
        title=title,
        source_type=_source_type_from_path(rel_path, fm),
        date=date,
        artifact_path=rel_path,
        verification_status=verification_status,
        flagged_claims=flagged_claims,
        caption_coverage=caption_coverage,
        caption_duration_known=caption_duration_known,
        prompt_stale=prompt_stale,
        cited_by_count=cited_by_count,
    )


def build_evidence_matrix(config: DistillConfig, topic: str = "all") -> EvidenceMatrix:
    """Build a deterministic evidence matrix for one topic or the entire library."""
    lib = Library(config)
    topics = tuple(lib.get_corpus_topics()) if topic == "all" else (topic,)
    backlink_index = collect_backlink_index(config.library_dir)
    rows: list[EvidenceMatrixRow] = []
    for topic_name in topics:
        topic_dir = config.topic_dir(topic_name)
        if not topic_dir.is_dir():
            continue
        refs = discover_insights(topic_dir, confinement_root=config.library_dir)
        for ref in refs:
            cited_by_count = len(backlink_index.get(ref.path.stem, ()))
            row = _row_from_ref(topic_name, ref, config.library_dir, cited_by_count=cited_by_count)
            if row is not None:
                rows.append(row)
    rows.sort(key=lambda r: (r.topic, r.source_type, r.source_id))
    return EvidenceMatrix(
        scope=topic,
        topics=topics,
        rows=tuple(rows),
        verified_count=sum(1 for r in rows if r.verification_status == "verified"),
        flagged_count=sum(1 for r in rows if r.verification_status == "flagged"),
        unchecked_count=sum(1 for r in rows if r.verification_status == "unchecked"),
        invalid_count=sum(1 for r in rows if r.verification_status == "invalid"),
        partial_coverage_count=sum(1 for r in rows if r.caption_coverage == "partial"),
        stale_prompt_count=sum(1 for r in rows if r.prompt_stale),
    )


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def render_evidence_matrix_markdown(matrix: EvidenceMatrix) -> str:
    """Render an EvidenceMatrix as a clean GitHub-Flavored Markdown table."""
    lines = [
        f"# Evidence Matrix ({matrix.scope})",
        "",
        (
            f"- Sources: {len(matrix.rows)} | Verified: {matrix.verified_count} | "
            f"Flagged: {matrix.flagged_count} | Unchecked: {matrix.unchecked_count} | "
            f"Invalid: {matrix.invalid_count} | Partial captions: {matrix.partial_coverage_count} | "
            f"Stale prompts: {matrix.stale_prompt_count}"
        ),
        "",
    ]
    if not matrix.rows:
        lines.append("No captured insight artifacts found in scope.")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            "| Topic | Type | Title | Date | Verify | Flagged | Cited By | Captions | Stale |",
            "|---|---|---|---|---|---:|---:|---|---|",
        ]
    )
    for row in matrix.rows:
        dur_tag = (
            ""
            if row.caption_duration_known is None
            else f" ({'dur' if row.caption_duration_known else 'dur?'})"
        )
        lines.append(
            f"| {_escape_cell(row.topic)} | {_escape_cell(row.source_type)} | "
            f"{_escape_cell(row.title[:60])} | {_escape_cell(row.date)} | "
            f"{row.verification_status} | {row.flagged_claims} | {row.cited_by_count} | "
            f"{_escape_cell(row.caption_coverage)}{dur_tag} | "
            f"{'yes' if row.prompt_stale else 'no'} |"
        )
    return "\n".join(lines) + "\n"


def evidence_matrix_to_dict(matrix: EvidenceMatrix) -> dict[str, object]:
    """Return a strict JSON-serializable representation of an EvidenceMatrix."""
    return {
        "scope": matrix.scope,
        "topics": list(matrix.topics),
        "summary": {
            "total_sources": len(matrix.rows),
            "verified": matrix.verified_count,
            "flagged": matrix.flagged_count,
            "unchecked": matrix.unchecked_count,
            "invalid": matrix.invalid_count,
            "partial_caption_coverage": matrix.partial_coverage_count,
            "stale_prompts": matrix.stale_prompt_count,
        },
        "rows": [
            {
                "topic": r.topic,
                "source_id": r.source_id,
                "title": r.title,
                "source_type": r.source_type,
                "date": r.date,
                "artifact_path": r.artifact_path,
                "verification_status": r.verification_status,
                "flagged_claims": r.flagged_claims,
                "caption_coverage": r.caption_coverage,
                "caption_duration_known": r.caption_duration_known,
                "prompt_stale": r.prompt_stale,
                "cited_by_count": r.cited_by_count,
            }
            for r in matrix.rows
        ],
    }
