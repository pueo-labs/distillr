# pyright: strict
"""Fetch GitHub repository, pinned file (blob), and bounded tree evidence via REST API.

Adapter-contract capture: deterministic function of public input, no login
walls, no scraping, no execution of repository scripts or macros. All requests
target the fixed ``https://api.github.com`` base through :func:`safe_urlopen`
(scheme validation, retry/backoff). Unauthenticated works at low rate; a
``GITHUB_TOKEN`` env var lifts the limit when present, and is never required.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, TypeGuard

from distill.ingestors.local.extract import extract_pdf_text_bounded
from distill.ingestors.net import NetworkError, safe_urlopen
from distill.parsing import parse_ascii_uint, strict_json_loads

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

type GitHubTargetKind = Literal["repo", "blob", "tree"]

_API_BASE = "https://api.github.com"
_MAX_README_CHARS = 60_000
_MAX_RELEASE_BODY_CHARS = 2_000
_MAX_RESPONSE_BYTES = 2_000_000
_MAX_BLOB_TEXT_BYTES = 2_000_000
_MAX_BLOB_PDF_BYTES = 10_000_000
_MAX_BLOB_TEXT_CHARS = 120_000
_MAX_PDF_PAGES = 200
_MAX_TREE_ENTRIES = 500
_MAX_GITHUB_PATH_CHARS = 1_024
_MAX_GITHUB_PATH_SEGMENTS = 64
_MAX_GITHUB_REF_CHARS = 256

# github.com/<owner>/<repo>, plus explicit /blob/<ref>/<path> and /tree/<ref>[/<path>].
# Owner/repo segment rules per GitHub: alphanumeric plus - . _ (repo) and
# alphanumeric plus - (owner). Reserved top-level paths are rejected.
_OWNER_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_REPO_RE = r"[A-Za-z0-9._-]+"
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_FORBIDDEN_REF_CHARS = frozenset(" ~^:?*[\\")
_RESERVED_OWNERS = frozenset(
    {"orgs", "topics", "collections", "trending", "marketplace", "sponsors", "settings", "apps"}
)

_TEXT_MEDIA_TYPES: dict[str, str] = {
    ".bib": "application/x-bibtex",
    ".c": "text/x-c",
    ".cfg": "text/plain",
    ".cpp": "text/x-c++",
    ".csv": "text/csv",
    ".go": "text/x-go",
    ".h": "text/x-c",
    ".hpp": "text/x-c++",
    ".html": "text/html",
    ".ini": "text/plain",
    ".java": "text/x-java-source",
    ".js": "text/javascript",
    ".json": "application/json",
    ".lean": "text/x-lean",
    ".markdown": "text/markdown",
    ".md": "text/markdown",
    ".py": "text/x-python",
    ".rs": "text/x-rust",
    ".rst": "text/x-rst",
    ".sh": "text/x-shellscript",
    ".tex": "text/x-tex",
    ".toml": "application/toml",
    ".ts": "text/typescript",
    ".tsv": "text/tab-separated-values",
    ".txt": "text/plain",
    ".xml": "application/xml",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
}
_BINARY_EXTENSIONS = frozenset(
    {
        ".7z",
        ".bin",
        ".bmp",
        ".class",
        ".dll",
        ".dylib",
        ".exe",
        ".gif",
        ".gz",
        ".ico",
        ".jar",
        ".jpeg",
        ".jpg",
        ".mp3",
        ".mp4",
        ".o",
        ".otf",
        ".png",
        ".pyc",
        ".so",
        ".tar",
        ".ttf",
        ".wasm",
        ".wav",
        ".webp",
        ".whl",
        ".woff",
        ".woff2",
        ".zip",
    }
)


class GitHubFetchError(RuntimeError):
    """A GitHub resource could not be fetched (bad URL, missing, ambiguous ref, rate limit)."""


@dataclass(frozen=True)
class GitHubTarget:
    """Parsed GitHub URL preserving exact repo vs blob vs tree intent."""

    owner: str
    repo: str
    kind: GitHubTargetKind = "repo"
    ref: str = ""
    path: str = ""
    is_pinned_commit: bool = False
    canonical_url: str = ""


@dataclass(frozen=True)
class RepoRecord:
    """Everything captured about one repository overview, ready for artifact emission."""

    full_name: str  # "owner/repo"
    url: str  # html_url
    description: str
    stars: int
    forks: int
    open_issues: int
    language: str
    license_name: str
    topics: list[str] = field(default_factory=list[str])
    created_at: str = ""
    pushed_at: str = ""
    archived: bool = False
    default_branch: str = ""
    readme: str = ""
    releases: list[dict[str, str]] = field(
        default_factory=list[dict[str, str]]
    )  # {tag, name, published_at, body}

    def metadata_block(self) -> str:
        """Render the verifiable facts as a compact block for prompts/artifacts."""
        lines = [
            f"- Stars: {self.stars:,} | Forks: {self.forks:,} | Open issues: {self.open_issues:,}",
            f"- Language: {self.language or 'unspecified'} | License: {self.license_name or 'none stated'}",
            f"- Created: {self.created_at[:10]} | Last push: {self.pushed_at[:10]}"
            f" | Archived: {'yes' if self.archived else 'no'}",
        ]
        if self.topics:
            lines.append(f"- Topics: {', '.join(self.topics[:15])}")
        return "\n".join(lines)

    def releases_block(self) -> str:
        lines: list[str] = []
        for r in self.releases:
            head = f"### {r.get('tag', '')} {r.get('name', '')}".strip()
            lines.append(f"{head} ({r.get('published_at', '')[:10]})")
            body = (r.get("body") or "").strip()
            if body:
                lines.append(body)
            lines.append("")
        return "\n".join(lines).strip()


@dataclass(frozen=True)
class RepoBlobRecord:
    """Immutable evidence record for a single GitHub file (blob) at a resolved commit."""

    full_name: str
    url: str
    requested_url: str
    ref: str
    commit_sha: str
    is_pinned_ref: bool
    path: str
    blob_sha: str
    byte_sha256: str
    size_bytes: int
    media_type: str
    license_name: str
    content: str
    raw_bytes: bytes = b""
    supported: bool = True
    truncated: bool = False
    limitations: tuple[str, ...] = ()
    locator: str = ""

    def metadata_block(self) -> str:
        """Render immutable file provenance facts for receipts and prompts."""
        ref_state = "pinned commit" if self.is_pinned_ref else f"mutable ref ({self.ref})"
        lines = [
            f"- Locator: `{self.locator}`",
            f"- Commit SHA: `{self.commit_sha}` ({ref_state})",
            f"- Git blob OID: `{self.blob_sha or 'unspecified'}`",
            f"- Acquired byte SHA-256: `{self.byte_sha256}`",
            f"- Path: `{self.path}` | Size: {self.size_bytes:,} bytes | Media type: `{self.media_type}`",
            f"- License: {self.license_name or 'none stated'} | Supported: {'yes' if self.supported else 'no'}",
        ]
        if self.limitations:
            lines.append(f"- Limitations: {'; '.join(self.limitations)}")
        return "\n".join(lines)


@dataclass(frozen=True)
class RepoTreeEntry:
    """One bounded entry from a GitHub tree/directory preview."""

    path: str
    name: str
    entry_type: str
    size_bytes: int
    git_sha: str
    media_type: str
    supported: bool
    binary_or_unsupported: bool


@dataclass(frozen=True)
class RepoTreeRecord:
    """Read-only bounded collection preview for a GitHub tree path at a resolved commit."""

    full_name: str
    url: str
    requested_url: str
    ref: str
    commit_sha: str
    is_pinned_ref: bool
    path: str
    tree_sha: str
    license_name: str
    entries: tuple[RepoTreeEntry, ...] = ()
    total_entries: int = 0
    total_bytes: int = 0
    truncated: bool = False
    limitations: tuple[str, ...] = ()
    locator: str = ""

    def metadata_block(self) -> str:
        """Render bounded collection metadata for read-only preview receipts."""
        ref_state = "pinned commit" if self.is_pinned_ref else f"mutable ref ({self.ref})"
        unsupported_count = sum(1 for item in self.entries if item.binary_or_unsupported)
        lines = [
            f"- Locator: `{self.locator}`",
            f"- Commit SHA: `{self.commit_sha}` ({ref_state})",
            f"- Tree path: `{self.path or '/'}` | License: {self.license_name or 'none stated'}",
            (
                f"- Entries listed: {len(self.entries):,} of {self.total_entries:,} "
                f"| Listed bytes: {self.total_bytes:,} | Unsupported/binary: {unsupported_count:,}"
            ),
        ]
        if self.limitations:
            lines.append(f"- Limitations: {'; '.join(self.limitations)}")
        return "\n".join(lines)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_ref(raw_ref: str) -> str:
    ref = urllib.parse.unquote(raw_ref)
    if (
        not ref
        or len(ref) > _MAX_GITHUB_REF_CHARS
        or _has_control_chars(ref)
        or ".." in ref
        or "@{" in ref
        or ref.startswith(("/", "."))
        or ref.endswith(("/", ".", ".lock"))
        or any(ch in _FORBIDDEN_REF_CHARS for ch in ref)
        or "/" in ref
    ):
        raise GitHubFetchError(
            f"Invalid or ambiguous GitHub ref {ref!r}. Pin a 40-character commit SHA or simple ref."
        )
    return ref


def _validate_path_segments(raw_segments: list[str]) -> str:
    if len(raw_segments) > _MAX_GITHUB_PATH_SEGMENTS:
        raise GitHubFetchError(
            f"GitHub path exceeds the {_MAX_GITHUB_PATH_SEGMENTS}-segment safety limit."
        )
    decoded: list[str] = []
    for raw in raw_segments:
        segment = urllib.parse.unquote(raw)
        if (
            not segment
            or segment in {".", ".."}
            or "/" in segment
            or "\\" in segment
            or _has_control_chars(segment)
        ):
            raise GitHubFetchError(f"Unsafe or malformed GitHub path segment {segment!r}.")
        decoded.append(segment)
    rel_path = "/".join(decoded)
    if len(rel_path) > _MAX_GITHUB_PATH_CHARS:
        raise GitHubFetchError(
            f"GitHub path exceeds the {_MAX_GITHUB_PATH_CHARS}-character safety limit."
        )
    return rel_path


def _encode_api_path(rel_path: str) -> str:
    return "/".join(urllib.parse.quote(seg, safe="") for seg in rel_path.split("/") if seg)


def _parse_owner_repo(url: str) -> tuple[str, str, list[str]] | None:
    if not url or _has_control_chars(url):
        return None
    parsed = urllib.parse.urlparse(url if "://" in url else f"https://{url}")
    if parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host != "github.com":
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if owner.lower() in _RESERVED_OWNERS:
        return None
    if not re.fullmatch(_OWNER_RE, owner) or not re.fullmatch(_REPO_RE, repo):
        return None
    return owner, repo, parts[2:]


def parse_github_target(url: str) -> GitHubTarget:
    """Parse a github.com URL while preserving exact repo vs blob vs tree intent.

    Raises ``ValueError`` when the URL is not a recognizable ``github.com/<owner>/<repo>``
    URL, and ``GitHubFetchError`` when a deep link is unsupported, malformed,
    traversing, or oversized so deep links are never silently downgraded to a README.
    """
    base = _parse_owner_repo(url)
    if base is None:
        raise ValueError(f"Not a recognizable GitHub repository URL: {url!r}")
    owner, repo, rest = base
    if not rest:
        return GitHubTarget(
            owner=owner,
            repo=repo,
            kind="repo",
            canonical_url=f"https://github.com/{owner}/{repo}",
        )
    kind_seg = rest[0]
    if kind_seg not in {"blob", "tree"}:
        raise GitHubFetchError(
            f"Unsupported GitHub deep link '/{kind_seg}'; expected repository root, "
            "/blob/<ref>/<path>, or /tree/<ref>[/<path>]."
        )
    if len(rest) < 2:
        raise GitHubFetchError(f"GitHub /{kind_seg} URL must include a commit SHA or ref.")
    ref = _validate_ref(rest[1])
    is_pinned = bool(_COMMIT_SHA_RE.fullmatch(ref))
    normalized_ref = ref.lower() if is_pinned else ref
    path_segments = rest[2:]
    if kind_seg == "blob" and not path_segments:
        raise GitHubFetchError("GitHub /blob URL must include a file path after the ref.")
    rel_path = _validate_path_segments(path_segments) if path_segments else ""
    encoded_path = _encode_api_path(rel_path) if rel_path else ""
    suffix = f"/{encoded_path}" if encoded_path else ""
    kind: GitHubTargetKind = "blob" if kind_seg == "blob" else "tree"
    return GitHubTarget(
        owner=owner,
        repo=repo,
        kind=kind,
        ref=normalized_ref,
        path=rel_path,
        is_pinned_commit=is_pinned,
        canonical_url=f"https://github.com/{owner}/{repo}/{kind}/{normalized_ref}{suffix}",
    )


def parse_github_url(url: str) -> tuple[str, str] | None:
    """Extract ``(owner, repo)`` from a github.com URL, or ``None``.

    Accepts plain repo URLs and deep links (``/tree/...``, ``/blob/...``);
    rejects gists, reserved top-level paths, and anything not github.com.
    """
    parsed = _parse_owner_repo(url)
    if parsed is None:
        return None
    return parsed[0], parsed[1]


def _json_uint(value: object) -> int:
    """Parse a non-negative GitHub count without crashing on malformed JSON."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value if value >= 0 else 0
    if isinstance(value, str):
        parsed = parse_ascii_uint(value)
        return parsed if parsed is not None else 0
    return 0


class _JsonDict(Protocol):
    def get(self, key: str, default: object = None, /) -> object: ...
    def __len__(self) -> int: ...


def _is_dict(value: object) -> TypeGuard[_JsonDict]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _get_json(path: str, *, max_bytes: int = _MAX_RESPONSE_BYTES) -> _JsonDict | list[object]:
    """GET an api.github.com path and parse JSON, with optional token auth."""
    request = urllib.request.Request(
        f"{_API_BASE}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "distillr",
            "X-GitHub-Api-Version": "2022-11-28",
            **(
                {"Authorization": f"Bearer {token}"}
                if (token := os.environ.get("GITHUB_TOKEN", "").strip())
                else {}
            ),
        },
    )
    try:
        with safe_urlopen(request, timeout=30) as resp:
            raw = resp.read(max_bytes + 1)
    except NetworkError as exc:
        if exc.status_code == 404:
            raise GitHubFetchError(f"Not found on GitHub: {path}") from exc
        if exc.status_code in {403, 429}:
            raise GitHubFetchError(
                "GitHub API rate limit hit. Set GITHUB_TOKEN to lift it, or retry later."
            ) from exc
        if exc.status_code:
            raise GitHubFetchError(f"GitHub API error {exc.status_code} for {path}") from exc
        raise GitHubFetchError(f"Network error fetching {path}: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GitHubFetchError(f"Network error fetching {path}: {exc}") from exc
    if len(raw) > max_bytes:
        raise GitHubFetchError(
            f"GitHub response for {path} exceeded the {max_bytes:,}-byte safety cap."
        )
    try:
        loaded = strict_json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise GitHubFetchError(f"GitHub returned unparseable JSON for {path}") from exc
    if _is_dict(loaded):
        return loaded
    if _is_list(loaded):
        return loaded
    raise GitHubFetchError(f"GitHub returned unparseable JSON for {path}")


def _get_json_optional(path: str) -> _JsonDict | None:
    try:
        payload = _get_json(path)
    except GitHubFetchError as exc:
        if "Not found on GitHub" in str(exc):
            return None
        raise
    return payload if _is_dict(payload) else None


def _extract_ref_object_sha(payload: _JsonDict | None) -> tuple[str, str]:
    if payload is None:
        return "", ""
    obj = payload.get("object")
    if not _is_dict(obj):
        return "", ""
    return str(obj.get("sha", "") or ""), str(obj.get("type", "") or "")


def _resolve_commit_via_commits_api(owner: str, repo: str, ref: str) -> str:
    quoted = urllib.parse.quote(ref, safe="")
    commit = _get_json(f"/repos/{owner}/{repo}/commits/{quoted}")
    sha = str(commit.get("sha", "") or "") if _is_dict(commit) else ""
    if not _COMMIT_SHA_RE.fullmatch(sha):
        raise GitHubFetchError(f"Could not resolve exact commit SHA for ref {ref!r}.")
    return sha.lower()


def _resolve_commit_sha(owner: str, repo: str, ref: str, *, is_pinned_commit: bool) -> str:
    """Resolve a target ref to an exact 40-char commit SHA, refusing ambiguous refs."""
    if is_pinned_commit:
        return ref.lower()
    quoted = urllib.parse.quote(ref, safe="")
    head_payload = _get_json_optional(f"/repos/{owner}/{repo}/git/ref/heads/{quoted}")
    tag_payload = _get_json_optional(f"/repos/{owner}/{repo}/git/ref/tags/{quoted}")
    if head_payload is not None and tag_payload is not None:
        raise GitHubFetchError(
            f"Ambiguous GitHub ref {ref!r} in {owner}/{repo}: matches both a branch and a tag. "
            "Pin an exact 40-character commit SHA instead."
        )
    if head_payload is not None:
        sha, _obj_type = _extract_ref_object_sha(head_payload)
        if _COMMIT_SHA_RE.fullmatch(sha):
            return sha.lower()
    if tag_payload is not None:
        sha, obj_type = _extract_ref_object_sha(tag_payload)
        if obj_type == "commit" and _COMMIT_SHA_RE.fullmatch(sha):
            return sha.lower()
        return _resolve_commit_via_commits_api(owner, repo, ref)
    return _resolve_commit_via_commits_api(owner, repo, ref)


def _fetch_repo_license(owner: str, repo: str) -> str:
    meta = _get_json(f"/repos/{owner}/{repo}")
    if not _is_dict(meta):
        raise GitHubFetchError(f"Unexpected metadata shape for {owner}/{repo}")
    license_info = meta.get("license")
    return str(license_info.get("spdx_id", "") or "") if _is_dict(license_info) else ""


def _infer_media_type(rel_path: str, raw_bytes: bytes | None = None) -> tuple[str, bool]:
    suffix = Path(rel_path).suffix.lower()
    if suffix == ".pdf" or (raw_bytes is not None and raw_bytes.startswith(b"%PDF-")):
        return "application/pdf", True
    if suffix in _TEXT_MEDIA_TYPES:
        return _TEXT_MEDIA_TYPES[suffix], True
    if suffix in _BINARY_EXTENSIONS:
        return "application/octet-stream", False
    if raw_bytes is None:
        return "text/plain", True
    if b"\x00" in raw_bytes:
        return "application/octet-stream", False
    try:
        raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream", False
    return "text/plain", True


def _decode_base64_payload(encoded: str, path: str) -> bytes:
    try:
        return base64.b64decode(encoded, validate=False)
    except (ValueError, binascii.Error) as exc:
        raise GitHubFetchError(f"GitHub returned invalid base64 content for {path}.") from exc


def _acquire_blob_bytes(
    owner: str,
    repo: str,
    payload: _JsonDict,
    *,
    rel_path: str,
    blob_sha: str,
    max_bytes: int,
) -> bytes:
    declared_size = _json_uint(payload.get("size"))
    if declared_size > max_bytes:
        raise GitHubFetchError(
            f"GitHub file {rel_path!r} ({declared_size:,} bytes) exceeds the "
            f"{max_bytes:,}-byte safety limit."
        )
    raw_content = payload.get("content")
    encoding = str(payload.get("encoding", "") or "")
    if (
        isinstance(raw_content, str)
        and encoding == "base64"
        and (raw_content.strip() or declared_size == 0)
    ):
        raw = _decode_base64_payload(raw_content, rel_path)
    elif blob_sha:
        # Base64 expands payloads by ~4/3 plus line breaks.
        blob_json = _get_json(
            f"/repos/{owner}/{repo}/git/blobs/{blob_sha}",
            max_bytes=(max_bytes * 4) // 3 + 65_536,
        )
        blob_content = blob_json.get("content") if _is_dict(blob_json) else None
        if not isinstance(blob_content, str) or (not blob_content.strip() and declared_size != 0):
            raise GitHubFetchError(f"GitHub blob {blob_sha} for {rel_path!r} had no content.")
        raw = _decode_base64_payload(blob_content, rel_path)
    else:
        raise GitHubFetchError(f"GitHub file {rel_path!r} did not include decodable content.")
    if len(raw) > max_bytes:
        raise GitHubFetchError(
            f"GitHub file {rel_path!r} ({len(raw):,} bytes) exceeds the {max_bytes:,}-byte safety limit."
        )
    return raw


def _extract_blob_content(
    rel_path: str, raw_bytes: bytes, *, media_type: str, is_supported: bool
) -> tuple[str, bool, bool, list[str]]:
    limitations: list[str] = []
    if not is_supported:
        limitations.append("Unsupported binary file; raw bytes were held without text decoding.")
        return "", False, False, limitations
    if media_type == "application/pdf":
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_file = Path(tmpdir) / "source.pdf"
            pdf_file.write_bytes(raw_bytes)
            try:
                text = extract_pdf_text_bounded(
                    pdf_file, max_chars=_MAX_BLOB_TEXT_CHARS + 1, max_pages=_MAX_PDF_PAGES
                )
            except Exception as exc:
                limitations.append(
                    f"PDF text extraction failed ({type(exc).__name__}); held raw PDF."
                )
                return "", False, False, limitations
        truncated = len(text) > _MAX_BLOB_TEXT_CHARS
        if truncated:
            text = text[:_MAX_BLOB_TEXT_CHARS]
            limitations.append(f"Extracted PDF text truncated to {_MAX_BLOB_TEXT_CHARS:,} chars.")
        return text, True, truncated, limitations
    if b"\x00" in raw_bytes:
        limitations.append("Binary NUL bytes detected; raw bytes were held without text decoding.")
        return "", False, False, limitations
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        limitations.append("Non-UTF-8 byte sequence; raw bytes were held without text decoding.")
        return "", False, False, limitations
    truncated = len(text) > _MAX_BLOB_TEXT_CHARS
    if truncated:
        text = text[:_MAX_BLOB_TEXT_CHARS]
        limitations.append(
            f"File text truncated to {_MAX_BLOB_TEXT_CHARS:,} chars from {len(raw_bytes):,} bytes."
        )
    return text, True, truncated, limitations


def fetch_repo_blob(target: GitHubTarget, *, requested_url: str = "") -> RepoBlobRecord:
    """Fetch an exact repository file (blob) at a pinned or unambiguously resolved commit."""
    if target.kind != "blob" or not target.path:
        raise GitHubFetchError("fetch_repo_blob requires a GitHub /blob/<ref>/<path> target.")
    commit_sha = _resolve_commit_sha(
        target.owner, target.repo, target.ref, is_pinned_commit=target.is_pinned_commit
    )
    license_name = _fetch_repo_license(target.owner, target.repo)
    encoded_path = _encode_api_path(target.path)
    payload = _get_json(
        f"/repos/{target.owner}/{target.repo}/contents/{encoded_path}?ref={commit_sha}"
    )
    if not _is_dict(payload):
        raise GitHubFetchError(
            f"GitHub path {target.path!r} is a directory, not a file; use /tree/<ref>/<path>."
        )
    content_type = str(payload.get("type", "") or "")
    if content_type != "file":
        raise GitHubFetchError(
            f"Unsupported GitHub entry type {content_type!r} at {target.path!r}; expected a file."
        )
    # The Contents response binds a path to a Git blob object. Validate that
    # identity before it can become either a fallback API path or a receipt.
    blob_oid = payload.get("sha")
    if not isinstance(blob_oid, str) or not _COMMIT_SHA_RE.fullmatch(blob_oid):
        raise GitHubFetchError(f"GitHub file {target.path!r} lacks a valid Git blob OID.")
    blob_sha = blob_oid.lower()
    size = payload.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise GitHubFetchError(f"GitHub file {target.path!r} lacks a valid declared byte size.")
    is_pdf_path = Path(target.path).suffix.lower() == ".pdf"
    max_bytes = _MAX_BLOB_PDF_BYTES if is_pdf_path else _MAX_BLOB_TEXT_BYTES
    raw_bytes = _acquire_blob_bytes(
        target.owner,
        target.repo,
        payload,
        rel_path=target.path,
        blob_sha=blob_sha,
        max_bytes=max_bytes,
    )
    if len(raw_bytes) != size:
        raise GitHubFetchError(
            f"GitHub file {target.path!r} does not match its declared byte size."
        )
    # GitHub currently supplies SHA-1 Git object IDs, not raw-file SHA-1.
    # Verify the Git object framing separately from the acquired-byte SHA-256.
    # This is a consistency check, not authentication of the remote source.
    framed = f"blob {len(raw_bytes)}\0".encode("ascii") + raw_bytes
    if hashlib.sha1(framed, usedforsecurity=False).hexdigest() != blob_sha:
        raise GitHubFetchError(f"GitHub file {target.path!r} does not match its Git blob OID.")
    byte_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    media_type, inferred_supported = _infer_media_type(target.path, raw_bytes)
    content, supported, truncated, limitations = _extract_blob_content(
        target.path, raw_bytes, media_type=media_type, is_supported=inferred_supported
    )
    if not target.is_pinned_commit:
        limitations.insert(
            0,
            f"Requested ref {target.ref!r} is mutable and was resolved to commit {commit_sha} as of capture.",
        )
    canonical = f"https://github.com/{target.owner}/{target.repo}/blob/{commit_sha}/{encoded_path}"
    return RepoBlobRecord(
        full_name=f"{target.owner}/{target.repo}",
        url=canonical,
        requested_url=requested_url or target.canonical_url,
        ref=target.ref,
        commit_sha=commit_sha,
        is_pinned_ref=target.is_pinned_commit,
        path=target.path,
        blob_sha=blob_sha,
        byte_sha256=byte_sha256,
        size_bytes=len(raw_bytes),
        media_type=media_type,
        license_name=license_name,
        content=content,
        raw_bytes=raw_bytes if media_type == "application/pdf" else b"",
        supported=supported,
        truncated=truncated,
        limitations=tuple(limitations),
        locator=f"github:{target.owner}/{target.repo}@{commit_sha}:{target.path}",
    )


def _tree_entry_from_json(item: _JsonDict) -> RepoTreeEntry:
    entry_path = str(item.get("path", "") or "")
    entry_name = str(item.get("name", "") or Path(entry_path).name)
    entry_type = str(item.get("type", "") or "unknown")
    size_bytes = _json_uint(item.get("size"))
    git_sha = str(item.get("sha", "") or "")
    if entry_type == "dir":
        return RepoTreeEntry(
            path=entry_path,
            name=entry_name,
            entry_type="dir",
            size_bytes=0,
            git_sha=git_sha,
            media_type="inode/directory",
            supported=True,
            binary_or_unsupported=False,
        )
    if entry_type != "file":
        return RepoTreeEntry(
            path=entry_path,
            name=entry_name,
            entry_type=entry_type,
            size_bytes=size_bytes,
            git_sha=git_sha,
            media_type="application/octet-stream",
            supported=False,
            binary_or_unsupported=True,
        )
    media_type, supported = _infer_media_type(entry_path)
    return RepoTreeEntry(
        path=entry_path,
        name=entry_name,
        entry_type="file",
        size_bytes=size_bytes,
        git_sha=git_sha,
        media_type=media_type,
        supported=supported,
        binary_or_unsupported=not supported,
    )


def fetch_repo_tree(target: GitHubTarget, *, requested_url: str = "") -> RepoTreeRecord:
    """Fetch read-only bounded directory metadata at a resolved commit (non-recursive)."""
    if target.kind != "tree":
        raise GitHubFetchError("fetch_repo_tree requires a GitHub /tree/<ref>[/<path>] target.")
    commit_sha = _resolve_commit_sha(
        target.owner, target.repo, target.ref, is_pinned_commit=target.is_pinned_commit
    )
    license_name = _fetch_repo_license(target.owner, target.repo)
    encoded_path = _encode_api_path(target.path) if target.path else ""
    api_path = (
        f"/repos/{target.owner}/{target.repo}/contents/{encoded_path}?ref={commit_sha}"
        if encoded_path
        else f"/repos/{target.owner}/{target.repo}/contents?ref={commit_sha}"
    )
    payload = _get_json(api_path)
    if not _is_list(payload):
        raise GitHubFetchError(
            f"GitHub path {target.path or '/'!r} is a file, not a directory; use /blob/<ref>/<path>."
        )
    parsed_entries = sorted(
        (_tree_entry_from_json(item) for item in payload if _is_dict(item)),
        key=lambda row: row.path,
    )
    total_entries = len(parsed_entries)
    truncated = total_entries > _MAX_TREE_ENTRIES
    bounded = tuple(parsed_entries[:_MAX_TREE_ENTRIES])
    limitations: list[str] = []
    if not target.is_pinned_commit:
        limitations.append(
            f"Requested ref {target.ref!r} is mutable and was resolved to commit {commit_sha} as of capture."
        )
    if truncated:
        limitations.append(
            f"Directory listing capped at {_MAX_TREE_ENTRIES} of {total_entries} entries."
        )
    limitations.append(
        "Read-only single-level collection preview; child files were not downloaded."
    )
    suffix = f"/{encoded_path}" if encoded_path else ""
    canonical = f"https://github.com/{target.owner}/{target.repo}/tree/{commit_sha}{suffix}"
    return RepoTreeRecord(
        full_name=f"{target.owner}/{target.repo}",
        url=canonical,
        requested_url=requested_url or target.canonical_url,
        ref=target.ref,
        commit_sha=commit_sha,
        is_pinned_ref=target.is_pinned_commit,
        path=target.path,
        tree_sha="",
        license_name=license_name,
        entries=bounded,
        total_entries=total_entries,
        total_bytes=sum(item.size_bytes for item in bounded),
        truncated=truncated,
        limitations=tuple(limitations),
        locator=f"github:{target.owner}/{target.repo}@{commit_sha}:{target.path or '/'}",
    )


def _fetch_readme(owner: str, repo: str) -> str:
    try:
        readme_data = _get_json(f"/repos/{owner}/{repo}/readme")
        content = readme_data.get("content") if _is_dict(readme_data) else None
        if isinstance(content, str) and content:
            return base64.b64decode(content).decode("utf-8", errors="replace")
    except GitHubFetchError:
        return ""  # a repo without a README is unusual but legal; capture what exists
    return ""


def _fetch_releases(owner: str, repo: str) -> list[dict[str, str]]:
    try:
        releases_data = _get_json(f"/repos/{owner}/{repo}/releases?per_page=5")
        if _is_list(releases_data):
            return [
                {
                    "tag": str(r.get("tag_name", "")),
                    "name": str(r.get("name", "") or ""),
                    "published_at": str(r.get("published_at", "") or ""),
                    "body": str(r.get("body", "") or "")[:_MAX_RELEASE_BODY_CHARS],
                }
                for r in releases_data
                if _is_dict(r)
            ]
    except GitHubFetchError:
        return []  # releases are optional signal, never fatal
    return []


def fetch_repo(owner: str, repo: str) -> RepoRecord:
    """Fetch metadata + README + recent releases for one repository."""
    meta = _get_json(f"/repos/{owner}/{repo}")
    if not _is_dict(meta):
        raise GitHubFetchError(f"Unexpected metadata shape for {owner}/{repo}")

    readme = _fetch_readme(owner, repo)
    releases = _fetch_releases(owner, repo)

    license_info = meta.get("license")
    raw_topics = meta.get("topics")
    return RepoRecord(
        full_name=str(meta.get("full_name", f"{owner}/{repo}")),
        url=str(meta.get("html_url", f"https://github.com/{owner}/{repo}")),
        description=str(meta.get("description", "") or ""),
        stars=_json_uint(meta.get("stargazers_count")),
        forks=_json_uint(meta.get("forks_count")),
        open_issues=_json_uint(meta.get("open_issues_count")),
        language=str(meta.get("language", "") or ""),
        license_name=str(license_info.get("spdx_id", "") or "") if _is_dict(license_info) else "",
        topics=[t for t in raw_topics if isinstance(t, str)] if _is_list(raw_topics) else [],
        created_at=str(meta.get("created_at", "") or ""),
        pushed_at=str(meta.get("pushed_at", "") or ""),
        archived=bool(meta.get("archived", False)),
        default_branch=str(meta.get("default_branch", "") or ""),
        readme=readme[:_MAX_README_CHARS],
        releases=releases,
    )
