# pyright: strict
"""MCP tools for OKF export and validation."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath

from distill.library.confined import read_confined_text, validate_confined_path
from distill.library.okf import (
    OkfValidationLimits,
    OkfValidationResult,
    export_okf_bundle,
    validate_okf_bundle,
)
from distill.mcp._tool_schemas import (
    OkfExportData,
    OkfExportResult,
    OkfValidateData,
    OkfValidateResult,
    OkfValidationPayload,
)
from distill.mcp.server import (
    READ_TOOL_ANNOTATIONS,
    agent_visible_path,
    load_config,
    mcp,
    write_tool,
    write_tool_annotations,
)

__all__: list[str] = []

_MCP_OKF_LIMITS = OkfValidationLimits(
    max_entries=10_000,
    max_files=2_000,
    max_file_bytes=2 * 1024 * 1024,
    max_total_bytes=32 * 1024 * 1024,
    max_tree_depth=32,
    max_yaml_depth=48,
    max_links_per_file=1_024,
    max_issues=500,
    timeout_seconds=10.0,
)
_MAX_OKF_PREVIEW_BYTES = 64 * 1024


def _resolve_workspace_path(workspace: Path, path: str) -> Path | None:
    """Resolve a relative path under the Distill workspace root."""
    if not path or "\x00" in path:
        return None
    windows_path = PureWindowsPath(path)
    if (
        PurePosixPath(path).is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or windows_path.root
    ):
        return None
    try:
        root = workspace.resolve(strict=False)
        candidate = root / path
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate


def _resolve_okf_bundle_path(workspace: Path, path: str) -> Path | None:
    candidate = _resolve_workspace_path(workspace, path)
    if candidate is None:
        return None
    try:
        relative = candidate.relative_to(workspace.resolve(strict=True))
    except (OSError, ValueError):
        return None
    if (
        len(relative.parts) != 2
        or relative.parts[0] != "output"
        or not relative.parts[1].casefold().startswith("okf-")
    ):
        return None
    validated = validate_confined_path(candidate, workspace, expect_directory=True)
    return validated[0] if validated is not None else None


def _agent_visible_issue_path(workspace: Path, raw_path: str) -> str:
    windows_path = PureWindowsPath(raw_path)
    if (
        PurePosixPath(raw_path).is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or windows_path.root
    ):
        return agent_visible_path(workspace, Path(raw_path))
    return raw_path


def _agent_visible_validation(
    workspace: Path, validation: OkfValidationResult
) -> OkfValidationPayload:
    """Serialize OKF validation without leaking host-absolute workspace paths."""
    return OkfValidationPayload(
        root=agent_visible_path(workspace, validation.root),
        files_checked=validation.files_checked,
        ok=validation.ok,
        errors=[
            {
                **issue.to_dict(),
                "path": _agent_visible_issue_path(workspace, issue.path),
            }
            for issue in validation.errors
        ],
        warnings=[
            {
                **issue.to_dict(),
                "path": _agent_visible_issue_path(workspace, issue.path),
            }
            for issue in validation.warnings
        ],
    )


def _bundle_preview(output_dir: Path) -> str:
    for name in ("llms.txt", "index.md"):
        path = output_dir / name
        text = read_confined_text(path, output_dir, max_bytes=_MAX_OKF_PREVIEW_BYTES)
        if text is not None:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            return text[:800] + ("\n... (truncated)" if len(text) > 800 else "")
    return ""


@mcp.tool(
    title="Export a topic as OKF",
    annotations=write_tool_annotations(destructive=True, idempotent=True, open_world=False),
)
@write_tool("okf_export", result_model=OkfExportResult)
def okf_export(topic: str) -> OkfExportResult:
    """Export a topic (or ``all``) into an OKF v0.2 bundle under output/.

    Args:
        topic: Topic name, or ``all`` for the whole library
    """
    config = load_config()
    normalized = topic.strip() or "all"
    try:
        result = export_okf_bundle(config, normalized)
    except FileNotFoundError:
        # Never surface host absolute paths from the library exception text.
        return OkfExportResult(
            outcome="error",
            reason="error",
            error=f"Topic '{normalized}' was not found under the library.",
        )
    except ValueError:
        return OkfExportResult(
            outcome="error",
            reason="error",
            error="OKF export refused an unsafe topic or workspace layout.",
        )

    # Workspace root (parent of library/) is the agent-visible path base for
    # OKF bundles under output/; never hand the host absolute layout to MCP.
    workspace = config.library_dir.parent
    output_dir = agent_visible_path(workspace, result.output_dir)
    return OkfExportResult(
        outcome="ok" if result.validation.ok else "error",
        reason="ok" if result.validation.ok else "invalid",
        data=OkfExportData(
            topic=result.topic,
            output_dir=output_dir,
            files_written=result.files_written,
            validation=_agent_visible_validation(workspace, result.validation),
            index_path=agent_visible_path(workspace, result.output_dir / "index.md"),
            log_path=agent_visible_path(workspace, result.output_dir / "log.md"),
            llms_txt_path=agent_visible_path(workspace, result.output_dir / "llms.txt"),
            preview=_bundle_preview(result.output_dir),
        ),
    )


@mcp.tool(title="Validate an OKF bundle", annotations=READ_TOOL_ANNOTATIONS)
def okf_validate(path: str) -> OkfValidateResult:
    """Validate an OKF bundle directory (read-only structural check).

    Args:
        path: Workspace-relative path to the bundle, e.g. output/okf-ai
    """
    config = load_config()
    workspace = config.library_dir.parent
    bundle_path = _resolve_okf_bundle_path(workspace, path)
    if bundle_path is None:
        return OkfValidateResult(
            outcome="error",
            reason="error",
            error="path must identify a regular output/okf-* bundle directory.",
        )

    result = validate_okf_bundle(bundle_path, limits=_MCP_OKF_LIMITS)
    return OkfValidateResult(
        outcome="ok" if result.ok else "error",
        reason="ok" if result.ok else "invalid",
        data=OkfValidateData(validation=_agent_visible_validation(workspace, result)),
    )
