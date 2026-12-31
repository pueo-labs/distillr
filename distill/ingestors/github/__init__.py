"""GitHub repository, blob, and tree ingestion (REST API; token optional)."""

from distill.ingestors.github.fetch import (
    GitHubFetchError,
    GitHubTarget,
    GitHubTargetKind,
    RepoBlobRecord,
    RepoRecord,
    RepoTreeEntry,
    RepoTreeRecord,
    fetch_repo,
    fetch_repo_blob,
    fetch_repo_tree,
    parse_github_target,
    parse_github_url,
)

__all__ = [
    "GitHubFetchError",
    "GitHubTarget",
    "GitHubTargetKind",
    "RepoBlobRecord",
    "RepoRecord",
    "RepoTreeEntry",
    "RepoTreeRecord",
    "fetch_repo",
    "fetch_repo_blob",
    "fetch_repo_tree",
    "parse_github_target",
    "parse_github_url",
]
