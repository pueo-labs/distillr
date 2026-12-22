# pyright: strict
"""Deterministic Citation Impact & Selective-Refresh Report ($0 spend).

Combines the Living Evidence Matrix with the wiki-link citation backlink graph
to identify which downstream syntheses, answers, and reports depend on flagged,
invalid, stale, or partial-coverage sources. Zero model calls or network access.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from distill.config import DistillConfig
from distill.library.links import collect_backlink_index
from distill.pipeline.evidence_matrix import EvidenceMatrixRow, build_evidence_matrix

__all__ = [
    "ImpactEntry",
    "ImpactReport",
    "build_impact_report",
    "impact_report_to_dict",
    "render_impact_report_markdown",
]


@dataclass(frozen=True, slots=True)
class ImpactEntry:
    """One at-risk source and the downstream artifacts that cite it."""

    topic: str
    source_id: str
    title: str
    artifact_path: str
    reasons: tuple[str, ...]
    verification_status: str
    flagged_claims: int
    affected_artifacts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ImpactReport:
    """Deterministic blast-radius summary for flagged, invalid, stale, or partial sources."""

    scope: str
    total_sources: int
    at_risk_sources: int
    high_priority_sources: int
    affected_downstream_artifacts: tuple[str, ...]
    entries: tuple[ImpactEntry, ...]


def _risk_reasons(row: EvidenceMatrixRow) -> tuple[str, ...]:
    reasons: list[str] = []
    if row.verification_status == "flagged":
        reasons.append(f"flagged ({row.flagged_claims})")
    elif row.verification_status == "invalid":
        reasons.append("invalid-sidecar")
    if row.prompt_stale:
        reasons.append("stale-prompt")
    if row.caption_coverage == "partial":
        reasons.append("partial-captions")
    return tuple(reasons)


def build_impact_report(config: DistillConfig, topic: str = "all") -> ImpactReport:
    """Build a deterministic citation-impact report for one topic or the full library."""
    matrix = build_evidence_matrix(config, topic=topic)
    backlink_index = collect_backlink_index(config.library_dir)

    entries: list[ImpactEntry] = []
    all_affected: set[str] = set()
    high_priority = 0

    for row in matrix.rows:
        reasons = _risk_reasons(row)
        if not reasons:
            continue
        stem = Path(row.artifact_path).stem
        downstream = sorted(
            {
                ref.source_path
                for key in (stem, row.source_id, f"{row.source_id}_Insights")
                for ref in backlink_index.get(key, ())
                if ref.source_path != row.artifact_path
            }
        )
        all_affected.update(downstream)
        if downstream and row.verification_status in {"flagged", "invalid"}:
            high_priority += 1
        entries.append(
            ImpactEntry(
                topic=row.topic,
                source_id=row.source_id,
                title=row.title,
                artifact_path=row.artifact_path,
                reasons=reasons,
                verification_status=row.verification_status,
                flagged_claims=row.flagged_claims,
                affected_artifacts=tuple(downstream),
            )
        )

    entries.sort(
        key=lambda item: (
            -len(item.affected_artifacts),
            0 if item.verification_status in {"flagged", "invalid"} else 1,
            item.topic,
            item.source_id,
        )
    )
    return ImpactReport(
        scope=topic,
        total_sources=len(matrix.rows),
        at_risk_sources=len(entries),
        high_priority_sources=high_priority,
        affected_downstream_artifacts=tuple(sorted(all_affected)),
        entries=tuple(entries),
    )


def render_impact_report_markdown(report: ImpactReport) -> str:
    """Render an ImpactReport as clean GitHub-Flavored Markdown."""
    lines = [
        f"# Citation Impact Report ({report.scope})",
        "",
        (
            f"- Sources scanned: {report.total_sources} | At-risk sources: {report.at_risk_sources} | "
            f"High-priority (flagged/invalid + cited): {report.high_priority_sources} | "
            f"Affected downstream artifacts: {len(report.affected_downstream_artifacts)}"
        ),
        "",
    ]
    if not report.entries:
        lines.append("No flagged, invalid, stale, or partial-coverage sources found in scope.")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            "| Topic | Source | Risk Reasons | Affected Downstream Artifacts |",
            "|---|---|---|---|",
        ]
    )
    for entry in report.entries:
        affected = ", ".join(entry.affected_artifacts) if entry.affected_artifacts else "none"
        title = entry.title[:50].replace("|", "\\|").replace("\n", " ").strip()
        reasons = ", ".join(entry.reasons)
        lines.append(f"| {entry.topic} | {title} | {reasons} | {affected.replace('|', '\\|')} |")
    return "\n".join(lines) + "\n"


def impact_report_to_dict(report: ImpactReport) -> dict[str, object]:
    """Return a JSON-serializable representation of an ImpactReport."""
    return {
        "scope": report.scope,
        "summary": {
            "total_sources": report.total_sources,
            "at_risk_sources": report.at_risk_sources,
            "high_priority_sources": report.high_priority_sources,
            "affected_downstream_count": len(report.affected_downstream_artifacts),
        },
        "affected_downstream_artifacts": list(report.affected_downstream_artifacts),
        "entries": [
            {
                "topic": e.topic,
                "source_id": e.source_id,
                "title": e.title,
                "artifact_path": e.artifact_path,
                "reasons": list(e.reasons),
                "verification_status": e.verification_status,
                "flagged_claims": e.flagged_claims,
                "affected_artifacts": list(e.affected_artifacts),
            }
            for e in report.entries
        ],
    }
