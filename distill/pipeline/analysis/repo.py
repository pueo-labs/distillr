# pyright: strict
"""GitHub repository, pinned file (blob), and bounded tree ingest orchestration.

Root repository URLs preserve the existing overview receipt (metadata + README +
recent releases) and optional structured ``_Insights.md``. Deep links to
``/blob/<ref>/<path>`` capture the exact requested file at the resolved commit
SHA (literal UTF-8 text or bounded PDF extraction plus exact raw PDF bytes),
retaining commit SHA, Git blob OID, acquired byte SHA-256, media type, license,
locator, and limitations. Deep links to ``/tree/<ref>[/<path>]`` emit a
read-only bounded collection preview with zero recursive downloads or model
calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from distill._console import console
from distill.config import DistillConfig
from distill.ingestors.github import (
    GitHubTarget,
    GitHubTargetKind,
    RepoBlobRecord,
    RepoRecord,
    RepoTreeRecord,
    fetch_repo,
    fetch_repo_blob,
    fetch_repo_tree,
    parse_github_target,
)
from distill.library.insights import insight_has_body, receipt_body_sha256
from distill.library.paths import (
    ProvenanceFields,
    artifact_path,
    atomic_write_bytes,
    base_frontmatter,
    slugify_title,
    tags_for,
    write_markdown_artifact,
)
from distill.llm import call as llm_call
from distill.llm.router import RouterConfig
from distill.pipeline.costs import CostTracker, TokenUsage
from distill.prompts.github import repo_blob_insight_prompt, repo_insight_prompt
from distill.prompts.registry import PROMPT_IDS

__all__ = ["RepoIngestResult", "ingest_repo"]

PROMPT_ID = PROMPT_IDS["analysis.github_repo"]
BLOB_PROMPT_ID = PROMPT_IDS["analysis.github_blob"]


@dataclass(slots=True)
class RepoIngestResult:
    """Paths and metadata from a repository, pinned file, or tree preview ingest."""

    repo_path: Path
    insights_path: Path | None
    record: RepoRecord | None
    skipped_reasons: list[str]
    kind: GitHubTargetKind = "repo"
    blob_record: RepoBlobRecord | None = None
    tree_record: RepoTreeRecord | None = None
    raw_artifact_path: Path | None = None


def _repo_markdown(record: RepoRecord) -> str:
    """Render the root-repository capture receipt: verifiable metadata, README, releases."""
    parts = [
        f"# {record.full_name}",
        "",
        record.description or "_(no description)_",
        "",
        "## Metadata",
        "",
        record.metadata_block(),
    ]
    releases = record.releases_block()
    if releases:
        parts += ["", "## Recent releases", "", releases]
    parts += ["", "## README", "", record.readme or "_(no README found)_", ""]
    return "\n".join(parts)


def _blob_markdown(blob: RepoBlobRecord, *, raw_name: str = "") -> str:
    """Render an immutable GitHub file (blob) capture receipt."""
    parts = [
        f"# {blob.full_name}: {blob.path}",
        "",
        "## Provenance",
        "",
        blob.metadata_block(),
    ]
    if raw_name:
        parts.append(f"- Preserved raw bytes: `{raw_name}`")
    parts += ["", "## Captured Content", ""]
    if not blob.supported:
        parts.append("_(unsupported or unreadable binary payload; held without text decoding)_")
    elif blob.content:
        parts.append(blob.content)
    else:
        parts.append("_(empty file)_")
    parts.append("")
    return "\n".join(parts)


def _tree_markdown(tree: RepoTreeRecord) -> str:
    """Render a read-only bounded GitHub tree collection preview receipt."""
    parts = [
        f"# {tree.full_name}: {tree.path or '/'}",
        "",
        "## Collection Preview Metadata",
        "",
        tree.metadata_block(),
        "",
        "## Entries",
        "",
        "| Path | Type | Size (bytes) | Media type | Status |",
        "|---|---|---:|---|---|",
    ]
    for entry in tree.entries:
        status = "unsupported/binary" if entry.binary_or_unsupported else "supported"
        safe_path = entry.path.replace("|", "\\|")
        parts.append(
            f"| `{safe_path}` | {entry.entry_type} | {entry.size_bytes:,} "
            f"| `{entry.media_type}` | {status} |"
        )
    parts.append("")
    return "\n".join(parts)


def _analyze_and_verify(
    *,
    repo_dir: Path,
    slug: str,
    receipt_md: str,
    receipt_name: str,
    receipt_sha256: str,
    prompt: str,
    prompt_id: str,
    title: str,
    topic: str,
    source_id: str,
    url: str,
    date: str,
    extra: dict[str, object],
    config: DistillConfig,
    tracker: CostTracker | None,
    skipped: list[str],
) -> Path | None:
    rc = RouterConfig()
    response = llm_call(
        rc,
        workload_tag="site",
        prompt=prompt,
        call_type="repo_analysis",
        usage_tracker=tracker,
    )
    if tracker is not None:
        tracker.record(TokenUsage.from_response(response, call_type="repo_analysis"))

    from distill.pipeline.verify import resolve_verify_mode, run_verify_hook

    if not insight_has_body(response.text):
        console.print("  [red]empty analysis[/red]")
        skipped.append("Empty analysis")
        return None
    outcome = run_verify_hook(
        repo_dir,
        response.text,
        receipt_md,
        mode=resolve_verify_mode(config.distill_verify),
        identity=slug,
        insight_name=artifact_path(repo_dir, "insights", identity=slug).name,
        source_name=receipt_name,
    )
    if outcome is not None:
        style = "red" if outcome.refused else "yellow"
        console.print(f"  [{style}]{outcome.summary_line}[/{style}]")
    if outcome is not None and outcome.refused:
        skipped.append(outcome.summary_line)
        return None
    return write_markdown_artifact(
        repo_dir,
        "insights",
        response.text,
        identity=slug,
        frontmatter=base_frontmatter(
            artifact_type="insights",
            title=title,
            topic=topic,
            source="github",
            source_id=source_id,
            url=url,
            date=date,
            tags=tags_for(topic, "github"),
            synthesis_scope="single-source",
            extra={
                **extra,
                "source_receipt": receipt_name,
                "source_receipt_sha256": receipt_sha256,
            },
            provenance=ProvenanceFields(
                model=response.model,
                model_version=response.model,
                temperature=0.0,
                prompt_id=prompt_id,
            ),
        ),
    )


def _ingest_repo_overview(
    target: GitHubTarget,
    *,
    topic: str,
    config: DistillConfig,
    analyze: bool,
    tracker: CostTracker | None,
) -> RepoIngestResult:
    record = fetch_repo(target.owner, target.repo)
    skipped: list[str] = []

    slug = slugify_title(record.full_name.replace("/", " "), source_id=target.repo)
    repo_dir = config.topic_dir(topic) / "repos" / slug
    repo_md = _repo_markdown(record)
    receipt_sha256 = receipt_body_sha256(repo_md)
    repo_name = artifact_path(repo_dir, "repo", identity=slug).name
    frontmatter = base_frontmatter(
        artifact_type="repo",
        title=record.full_name,
        topic=topic,
        source="github",
        source_id=record.full_name,
        url=record.url,
        date=record.pushed_at,
        tags=tags_for(topic, "github"),
        extra={
            "stars": record.stars,
            "language": record.language,
            "license": record.license_name,
            "archived": record.archived,
            "receipt_sha256": receipt_sha256,
        },
    )
    repo_path = write_markdown_artifact(
        repo_dir, "repo", repo_md, identity=slug, frontmatter=frontmatter
    )

    insights_path: Path | None = None
    if analyze:
        insights_path = _analyze_and_verify(
            repo_dir=repo_dir,
            slug=slug,
            receipt_md=repo_md,
            receipt_name=repo_name,
            receipt_sha256=receipt_sha256,
            prompt=repo_insight_prompt(
                full_name=record.full_name,
                url=record.url,
                description=record.description,
                metadata_block=record.metadata_block(),
                readme=record.readme,
                releases_block=record.releases_block(),
            ),
            prompt_id=PROMPT_ID,
            title=record.full_name,
            topic=topic,
            source_id=record.full_name,
            url=record.url,
            date=record.pushed_at,
            extra={"stars": record.stars, "language": record.language},
            config=config,
            tracker=tracker,
            skipped=skipped,
        )

    return RepoIngestResult(
        repo_path=repo_path,
        insights_path=insights_path,
        record=record,
        skipped_reasons=skipped,
        kind="repo",
    )


def _ingest_repo_blob(
    target: GitHubTarget,
    *,
    requested_url: str,
    topic: str,
    config: DistillConfig,
    analyze: bool,
    tracker: CostTracker | None,
) -> RepoIngestResult:
    blob = fetch_repo_blob(target, requested_url=requested_url)
    skipped: list[str] = []

    slug = slugify_title(
        f"{target.owner} {target.repo} {blob.path}",
        source_id=f"{blob.commit_sha[:12]}-{blob.byte_sha256[:8]}",
    )
    repo_dir = config.topic_dir(topic) / "repos" / slug
    raw_artifact_path: Path | None = None
    raw_name = ""
    if blob.raw_bytes:
        raw_name = f"{slug}_Source.pdf"
        raw_artifact_path = repo_dir / raw_name
        atomic_write_bytes(raw_artifact_path, blob.raw_bytes)

    receipt_md = _blob_markdown(blob, raw_name=raw_name)
    receipt_sha256 = receipt_body_sha256(receipt_md)
    repo_name = artifact_path(repo_dir, "repo", identity=slug).name
    provenance_extra: dict[str, object] = {
        "github_kind": "blob",
        "github_ref": blob.ref,
        "github_commit_sha": blob.commit_sha,
        "github_ref_pinned": blob.is_pinned_ref,
        "github_path": blob.path,
        "github_blob_sha": blob.blob_sha,
        "byte_sha256": blob.byte_sha256,
        "size_bytes": blob.size_bytes,
        "media_type": blob.media_type,
        "license": blob.license_name,
        "locator": blob.locator,
        "supported": blob.supported,
        "truncated": blob.truncated,
    }
    if blob.limitations:
        provenance_extra["limitations"] = list(blob.limitations)
    if raw_name:
        provenance_extra["raw_artifact"] = raw_name

    frontmatter = base_frontmatter(
        artifact_type="repo",
        title=f"{blob.full_name}: {blob.path}",
        topic=topic,
        source="github",
        source_id=blob.locator,
        url=blob.url,
        tags=tags_for(topic, "github"),
        extra={**provenance_extra, "receipt_sha256": receipt_sha256},
    )
    repo_path = write_markdown_artifact(
        repo_dir, "repo", receipt_md, identity=slug, frontmatter=frontmatter
    )

    insights_path: Path | None = None
    if analyze:
        if not blob.supported:
            skipped.append(
                f"Unsupported or unreadable file ({blob.media_type}); held without analysis."
            )
        else:
            insights_path = _analyze_and_verify(
                repo_dir=repo_dir,
                slug=slug,
                receipt_md=receipt_md,
                receipt_name=repo_name,
                receipt_sha256=receipt_sha256,
                prompt=repo_blob_insight_prompt(
                    full_name=blob.full_name,
                    url=blob.url,
                    metadata_block=blob.metadata_block(),
                    content=blob.content,
                ),
                prompt_id=BLOB_PROMPT_ID,
                title=f"{blob.full_name}: {blob.path}",
                topic=topic,
                source_id=blob.locator,
                url=blob.url,
                date="",
                extra=provenance_extra,
                config=config,
                tracker=tracker,
                skipped=skipped,
            )

    return RepoIngestResult(
        repo_path=repo_path,
        insights_path=insights_path,
        record=None,
        skipped_reasons=skipped,
        kind="blob",
        blob_record=blob,
        raw_artifact_path=raw_artifact_path,
    )


def _ingest_repo_tree(
    target: GitHubTarget,
    *,
    requested_url: str,
    topic: str,
    config: DistillConfig,
) -> RepoIngestResult:
    tree = fetch_repo_tree(target, requested_url=requested_url)
    path_label = tree.path or "root"
    slug = slugify_title(
        f"{target.owner} {target.repo} tree {path_label}",
        source_id=tree.commit_sha[:12],
    )
    repo_dir = config.topic_dir(topic) / "repos" / slug
    receipt_md = _tree_markdown(tree)
    receipt_sha256 = receipt_body_sha256(receipt_md)
    frontmatter = base_frontmatter(
        artifact_type="repo",
        title=f"{tree.full_name}: {tree.path or '/'}",
        topic=topic,
        source="github",
        source_id=tree.locator,
        url=tree.url,
        tags=tags_for(topic, "github"),
        extra={
            "github_kind": "tree",
            "github_ref": tree.ref,
            "github_commit_sha": tree.commit_sha,
            "github_ref_pinned": tree.is_pinned_ref,
            "github_path": tree.path,
            "license": tree.license_name,
            "locator": tree.locator,
            "entry_count": tree.total_entries,
            "listed_entries": len(tree.entries),
            "listed_bytes": tree.total_bytes,
            "truncated": tree.truncated,
            "limitations": list(tree.limitations),
            "receipt_sha256": receipt_sha256,
        },
    )
    repo_path = write_markdown_artifact(
        repo_dir, "repo", receipt_md, identity=slug, frontmatter=frontmatter
    )
    return RepoIngestResult(
        repo_path=repo_path,
        insights_path=None,
        record=None,
        skipped_reasons=[],
        kind="tree",
        tree_record=tree,
    )


def ingest_repo(
    url: str,
    *,
    topic: str,
    config: DistillConfig,
    analyze: bool = True,
    tracker: CostTracker | None = None,
) -> RepoIngestResult:
    """Ingest one GitHub repository overview, pinned file (blob), or tree preview.

    Files live under ``library/topics/<topic>/repos/<slug>/`` with cost tracking
    and write-time verification. Deep links are never silently downgraded to a
    default repository README.
    """
    target = parse_github_target(url)
    if target.kind == "blob":
        return _ingest_repo_blob(
            target,
            requested_url=url,
            topic=topic,
            config=config,
            analyze=analyze,
            tracker=tracker,
        )
    if target.kind == "tree":
        return _ingest_repo_tree(target, requested_url=url, topic=topic, config=config)
    return _ingest_repo_overview(
        target,
        topic=topic,
        config=config,
        analyze=analyze,
        tracker=tracker,
    )
