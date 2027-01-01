# pyright: strict
"""Persist a previewed paper shortlist and reload that exact set."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from distill.config import DistillConfig
from distill.ingestors.papers.arxiv import PaperRecord
from distill.ingestors.papers.search_receipts import SearchReceipt
from distill.library.locking import exclusive_file_lock
from distill.library.paper_revisions import parse_revision_status
from distill.llm.cost_policy import CostMode
from distill.parsing import strict_json_loads
from distill.pipeline.ranking import RankedPaper

__all__ = [
    "DEFAULT_SHORTLIST_MAX_AGE_HOURS",
    "PaperShortlist",
    "PaperShortlistError",
    "ShortlistStorageAdmission",
    "append_preview_cost_log",
    "load_library_last",
    "load_topic_latest",
    "load_topic_shortlist",
    "preflight_shortlist_storage",
    "require_shortlist_storage",
    "save_paper_shortlist",
]

DEFAULT_SHORTLIST_MAX_AGE_HOURS = 168.0
_SCHEMA = 2
_ID_RE = re.compile(r"^[0-9a-f]{64}$")
_LEGACY_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_VERSION_RE = re.compile(r"v(\d+)$")
_MAX_FILE_BYTES = 8_000_000
_MAX_PAPERS = 200
_MAX_POINTER_BYTES = 4096
_SAFE_READ = (
    os.name == "posix"
    and all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_DIRECTORY"))
    and os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and os.stat in os.supports_follow_symlinks
)
_SAFE_PUBLISH = (
    _SAFE_READ
    and os.link in os.supports_dir_fd
    and os.link in os.supports_follow_symlinks
    and os.unlink in os.supports_dir_fd
    and os.mkdir in os.supports_dir_fd
    and os.rename in os.supports_dir_fd
    and hasattr(os, "pread")
)


class PaperShortlistError(Exception):
    """A saved paper shortlist is missing, stale, or unreadable."""


@dataclass(frozen=True)
class PaperShortlist:
    """One previewed paper set, in the order the operator saw."""

    id: str
    topic: str
    query: str
    expansion_queries: tuple[str, ...]
    model: str
    created_at: str
    papers: tuple[PaperRecord, ...]
    scores: tuple[float, ...]
    search_receipts: tuple[SearchReceipt, ...] = ()
    cost_mode: CostMode = "no-metered"
    storage_admission: ShortlistStorageAdmission | None = field(
        default=None, repr=False, compare=False
    )


@dataclass(frozen=True)
class ShortlistStorageAdmission:
    """One preview's configured path, normalized topic and observed root identity."""

    library: Path
    topic_name: str
    library_identity: tuple[int, int] | None


def _absolute_direct_path(path: Path) -> Path:
    # abspath collapses '..' lexically, which is not equivalent to OS traversal
    # through a symlink. Reject before any normalization or descriptor I/O.
    if ".." in path.parts:
        raise PaperShortlistError("Shortlist paths must not contain '..' components")
    return path.absolute()


def _library_path(config: DistillConfig) -> Path:
    _absolute_direct_path(config.distill_output_dir)
    return _absolute_direct_path(config.library_dir)


def _topic_name(config: DistillConfig, topic: str) -> str:
    return config.topic_dir(topic).name


def _shortlist_dir(library: Path, topic_name: str) -> Path:
    return library / "topics" / topic_name / ".distill" / "shortlists"


def _pointer_path(library: Path) -> Path:
    return library / ".distill" / "last-paper-shortlist.json"


def _shortlist_id(payload: dict[str, object]) -> str:
    """Full content identity includes the saved policy, selection and provenance."""
    try:
        content = json.dumps(
            {key: value for key, value in payload.items() if key != "id"},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise PaperShortlistError("Shortlist identity cannot be encoded") from exc
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _policy(value: object) -> CostMode:
    if not isinstance(value, str) or value not in {"no-metered", "auto", "paid-ok"}:
        raise PaperShortlistError("Shortlist cost policy is invalid; preview again")
    return cast(CostMode, value)


def _version_of(paper_id: str) -> str:
    match = _VERSION_RE.search(paper_id)
    return match.group(1) if match else ""


def _max_age() -> timedelta:
    raw = os.environ.get("DISTILL_SHORTLIST_MAX_AGE_HOURS", "").strip()
    try:
        hours = float(raw) if raw else DEFAULT_SHORTLIST_MAX_AGE_HOURS
    except ValueError:
        hours = DEFAULT_SHORTLIST_MAX_AGE_HOURS
    if hours < 0:
        hours = DEFAULT_SHORTLIST_MAX_AGE_HOURS
    return timedelta(hours=hours)


def _allow_stale() -> bool:
    return os.environ.get("DISTILL_SHORTLIST_ALLOW_STALE", "").strip() == "1"


def _parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _string(row: dict[str, object], key: str, default: str = "") -> str:
    value = row.get(key, default)
    if not isinstance(value, str):
        raise PaperShortlistError(f"shortlist field {key} must be a string")
    return value


def _string_list(value: object, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PaperShortlistError(f"shortlist field {field_name} must be a list")
    items = cast(list[object], value)
    result: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise PaperShortlistError(f"shortlist field {field_name} must contain strings")
        result.append(item)
    return result


def _score(row: dict[str, object]) -> float:
    value = row.get("score", 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _paper_from_row(row: object) -> tuple[PaperRecord, float]:
    if not isinstance(row, dict):
        raise PaperShortlistError("shortlist paper must be an object")
    typed = cast(dict[str, object], row)
    paper_id = _string(typed, "paper_id")
    title = _string(typed, "title")
    if not paper_id or not title:
        raise PaperShortlistError("shortlist paper is missing an id or title")
    return PaperRecord(
        paper_id=paper_id,
        title=title,
        abstract=_string(typed, "abstract"),
        authors=_string_list(typed.get("authors"), "authors"),
        published_at=_string(typed, "published_at"),
        updated_at=_string(typed, "updated_at"),
        categories=_string_list(typed.get("categories"), "categories"),
        doi=_string(typed, "doi"),
        abs_url=_string(typed, "abs_url"),
        pdf_url=_string(typed, "pdf_url"),
        source=_string(typed, "source") or "arxiv",
        revision_status=parse_revision_status(_string(typed, "revision_status") or "new"),
        captured_revisions=tuple(
            _string_list(typed.get("captured_revisions"), "captured_revisions")
        ),
    ), _score(typed)


def _paper_row(item: RankedPaper) -> dict[str, object]:
    paper = item.paper
    return {
        "paper_id": paper.paper_id,
        "version": _version_of(paper.paper_id),
        "title": paper.title,
        "abstract": paper.abstract,
        "authors": list(paper.authors),
        "published_at": paper.published_at,
        "updated_at": paper.updated_at,
        "categories": list(paper.categories),
        "doi": paper.doi,
        "abs_url": paper.abs_url,
        "pdf_url": paper.pdf_url,
        "source": paper.source,
        "score": item.final_score,
        "rationale": item.rationale,
        "selected_by": item.selected_by,
        "revision_status": paper.revision_status,
        "captured_revisions": list(paper.captured_revisions),
    }


def require_shortlist_storage(*, publish: bool = False) -> None:
    if not (_SAFE_PUBLISH if publish else _SAFE_READ):
        raise PaperShortlistError(
            "Safe shortlist descriptor/no-replace I/O is unavailable on this platform; "
            "saved preview/replay is held"
        )


def _revision(info: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _node(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


@dataclass
class _DirectoryAnchor:
    descriptors: list[int]
    names: list[str]
    identities: list[tuple[int, int]]
    filesystem_root: Path = Path("/")

    @property
    def fd(self) -> int:
        return self.descriptors[-1]

    def verify(self) -> None:
        root = self.filesystem_root.lstat()
        if not stat.S_ISDIR(root.st_mode) or _node(root) != self.identities[0]:
            raise PaperShortlistError("Shortlist filesystem root changed")
        for index, descriptor in enumerate(self.descriptors):
            opened = os.fstat(descriptor)
            if not stat.S_ISDIR(opened.st_mode) or _node(opened) != self.identities[index]:
                raise PaperShortlistError("Shortlist directory descriptor changed")
            if index:
                current = os.stat(
                    self.names[index - 1], dir_fd=self.descriptors[index - 1], follow_symlinks=False
                )
                if not stat.S_ISDIR(current.st_mode) or _node(current) != self.identities[index]:
                    raise PaperShortlistError("Shortlist ancestor changed during I/O")


_DIRECTORY_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


def _directory_entry_stat(
    anchor: _DirectoryAnchor,
    name: str,
    *,
    create: bool,
    may_create: bool,
    exclusive_final: bool,
) -> os.stat_result:
    """Resolve one anchored child or exclusively create an allowed missing component."""
    try:
        initial = os.stat(name, dir_fd=anchor.fd, follow_symlinks=False)
    except FileNotFoundError as exc:
        if not create:
            raise
        if not may_create:
            raise PaperShortlistError(
                "Shortlist library ancestry disappeared before mutation"
            ) from exc
        try:
            os.mkdir(name, 0o700, dir_fd=anchor.fd)
        except FileExistsError as collision:
            if exclusive_final:
                raise PaperShortlistError(
                    "Shortlist library appeared after preview preflight"
                ) from collision
        return os.stat(name, dir_fd=anchor.fd, follow_symlinks=False)
    if exclusive_final:
        raise PaperShortlistError("Shortlist library appeared after preview preflight")
    return initial


@contextlib.contextmanager
def _directory_anchor(
    path: Path,
    *,
    create: bool = False,
    library: Path | None = None,
    library_identity: tuple[int, int] | None = None,
    exclusive_final: bool = False,
) -> Iterator[_DirectoryAnchor]:
    """Traverse each absolute component through a directory fd, never a link."""
    require_shortlist_storage(publish=create)
    absolute = _absolute_direct_path(path)
    filesystem_root = Path(absolute.anchor)
    library_index = len(library.parts) - 1 if library is not None else None
    first = os.open(filesystem_root, _DIRECTORY_FLAGS)
    descriptors = [first]
    try:
        anchor = _DirectoryAnchor(descriptors, [], [_node(os.fstat(first))], filesystem_root)
        if library_index == 0 and anchor.identities[0] != library_identity:
            raise PaperShortlistError("Shortlist library root changed")
        for index, name in enumerate(absolute.parts[1:], 1):
            anchor.verify()
            initial = _directory_entry_stat(
                anchor,
                name,
                create=create,
                may_create=library_index is None or index > library_index,
                exclusive_final=exclusive_final and index == len(absolute.parts) - 1,
            )
            if not stat.S_ISDIR(initial.st_mode):
                raise PaperShortlistError("Shortlist ancestor must be a real directory")
            child = os.open(name, _DIRECTORY_FLAGS, dir_fd=anchor.fd)
            descriptors.append(child)
            anchor.names.append(name)
            anchor.identities.append(_node(initial))
            anchor.verify()
            if index == library_index and anchor.identities[index] != library_identity:
                raise PaperShortlistError("Shortlist library root changed before I/O")
        yield anchor
        anchor.verify()
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


@contextlib.contextmanager
def _parent_descriptor(
    path: Path,
    *,
    create: bool = False,
    library: Path | None = None,
    library_identity: tuple[int, int] | None = None,
) -> Iterator[_DirectoryAnchor]:
    absolute = _absolute_direct_path(path)
    if library is not None:
        library = _absolute_direct_path(library)
        if not absolute.is_relative_to(library) or absolute == library:
            raise PaperShortlistError("Shortlist path escapes the library root")
    with _directory_anchor(
        absolute.parent, create=create, library=library, library_identity=library_identity
    ) as parent:
        yield parent


def _library_node(
    library: Path,
    *,
    create: bool = False,
    exclusive_final: bool = False,
) -> tuple[int, int]:
    try:
        with _directory_anchor(library, create=create, exclusive_final=exclusive_final) as anchor:
            return anchor.identities[-1]
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PaperShortlistError("Could not securely open shortlist library root") from exc


def _read_at(path: Path, parent: _DirectoryAnchor, max_bytes: int) -> bytes:
    """Bounded regular-file read anchored to the observed ancestor chain."""
    parent.verify()
    initial = os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
    if not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1:
        raise PaperShortlistError("Shortlist must be a private regular file")
    if initial.st_size > max_bytes:
        raise PaperShortlistError(f"Shortlist {path.name} is too large")
    descriptor = os.open(
        path.name,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0),
        dir_fd=parent.fd,
    )
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or _revision(opened) != _revision(initial):
            raise PaperShortlistError("Shortlist file changed during open")
        parent.verify()
        raw = bytearray()
        while len(raw) <= max_bytes:
            chunk = os.read(descriptor, min(65536, max_bytes + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) > max_bytes:
            raise PaperShortlistError(f"Shortlist {path.name} is too large")
        final = os.fstat(descriptor)
        if (
            not stat.S_ISREG(final.st_mode)
            or len(raw) != initial.st_size
            or _revision(final) != _revision(initial)
            or _revision(os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False))
            != _revision(initial)
        ):
            raise PaperShortlistError("Shortlist file changed during read")
        parent.verify()
        return bytes(raw)
    finally:
        os.close(descriptor)


def _read_regular(
    path: Path,
    max_bytes: int,
    *,
    library: Path | None = None,
    library_identity: tuple[int, int] | None = None,
) -> bytes:
    try:
        with _parent_descriptor(path, library=library, library_identity=library_identity) as parent:
            return _read_at(path, parent, max_bytes)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PaperShortlistError(f"Could not securely read shortlist {path.name}") from exc


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise PaperShortlistError("Shortlist JSON contains duplicate object keys")
        fields[key] = value
    return fields


def _read_json(
    path: Path,
    *,
    max_bytes: int | None = None,
    library: Path | None = None,
    library_identity: tuple[int, int] | None = None,
) -> dict[str, object]:
    try:
        raw = _read_regular(
            path,
            _MAX_FILE_BYTES if max_bytes is None else max_bytes,
            library=library,
            library_identity=library_identity,
        )
        decoded = raw.decode("utf-8")
        payload = strict_json_loads(decoded)
        # Existing parser bounds numbers; a shortlist-specific second parse
        # rejects duplicate fields at every depth without changing global JSON.
        _ = json.loads(decoded, object_pairs_hook=_unique_object)
    except FileNotFoundError:
        raise
    except (UnicodeDecodeError, ValueError) as exc:
        raise PaperShortlistError(f"Shortlist {path.name} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise PaperShortlistError(f"Shortlist {path.name} is not an object")
    return cast(dict[str, object], payload)


@contextlib.contextmanager
def _staged_file(
    parent: _DirectoryAnchor,
    content: bytes,
    *,
    allow_consumed: bool = False,
) -> Iterator[tuple[str, tuple[int, int]]]:
    """Write a random exclusive complete private file beneath an anchored parent."""
    parent.verify()
    temporary = f".shortlist-{uuid.uuid4().hex}.tmp"
    descriptor = os.open(
        temporary,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
        | getattr(os, "O_CLOEXEC", 0),
        0o600,
        dir_fd=parent.fd,
    )
    identity: tuple[int, int] | None = None
    try:
        identity = _node(os.fstat(descriptor))
        remaining = memoryview(content)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise PaperShortlistError("Incomplete shortlist staging write")
            remaining = remaining[written:]
        os.fsync(descriptor)
        complete = os.fstat(descriptor)
        if (
            not stat.S_ISREG(complete.st_mode)
            or complete.st_nlink != 1
            or complete.st_size != len(content)
            or _node(complete) != identity
            or _revision(os.stat(temporary, dir_fd=parent.fd, follow_symlinks=False))
            != _revision(complete)
        ):
            raise PaperShortlistError("Shortlist staging file changed")
        parent.verify()
        yield temporary, identity
    finally:
        os.close(descriptor)
        if identity is not None:
            try:
                current = os.stat(temporary, dir_fd=parent.fd, follow_symlinks=False)
            except FileNotFoundError as exc:
                # Atomic pointer rename consumes the staging name. Destination
                # identity/readback is separately required by the caller.
                if not allow_consumed:
                    raise PaperShortlistError(
                        "Immutable shortlist staging path disappeared"
                    ) from exc
            else:
                if _node(current) != identity:
                    raise PaperShortlistError("Shortlist staging path was replaced")
                os.unlink(temporary, dir_fd=parent.fd)


def _publish_immutable(
    path: Path,
    content: bytes,
    *,
    library: Path | None = None,
    library_identity: tuple[int, int] | None = None,
) -> None:
    """Publish complete bytes with atomic no-replace semantics; no path-based lock."""
    require_shortlist_storage(publish=True)
    if len(content) > _MAX_FILE_BYTES:
        raise PaperShortlistError("Shortlist is too large")
    try:
        with _parent_descriptor(
            path, create=True, library=library, library_identity=library_identity
        ) as parent:
            with _staged_file(parent, content) as (temporary, identity):
                parent.verify()
                try:
                    os.link(
                        temporary,
                        path.name,
                        src_dir_fd=parent.fd,
                        dst_dir_fd=parent.fd,
                        follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    if _read_at(path, parent, _MAX_FILE_BYTES) != content:
                        raise PaperShortlistError(
                            "Existing shortlist conflicts with its immutable identity"
                        ) from exc
                else:
                    published = os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
                    if not stat.S_ISREG(published.st_mode) or _node(published) != identity:
                        raise PaperShortlistError(
                            "Immutable shortlist publication changed identity"
                        )
            if _read_at(path, parent, _MAX_FILE_BYTES) != content:
                raise PaperShortlistError("Published shortlist content does not match")
            os.fsync(parent.fd)
    except OSError as exc:
        raise PaperShortlistError("Could not publish immutable shortlist safely") from exc


def _check_pointer_target(path: Path, parent: _DirectoryAnchor, max_bytes: int) -> None:
    parent.verify()
    try:
        previous = os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(previous.st_mode) or previous.st_nlink != 1 or previous.st_size > max_bytes:
        raise PaperShortlistError("Existing shortlist pointer is unsafe")


def preflight_shortlist_storage(config: DistillConfig, topic: str) -> ShortlistStorageAdmission:
    """Refuse unsafe existing ancestry/pointers and pin the observed library before discovery."""
    require_shortlist_storage(publish=True)
    library = _library_path(config)
    topic_name = _topic_name(config, topic)
    try:
        identity = _library_node(library)
    except FileNotFoundError:
        return ShortlistStorageAdmission(library, topic_name, None)
    for path, cap in (
        (_shortlist_dir(library, topic_name) / "latest", 65),
        (_pointer_path(library), _MAX_POINTER_BYTES),
    ):
        try:
            with _parent_descriptor(path, library=library, library_identity=identity) as parent:
                _check_pointer_target(path, parent, cap)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PaperShortlistError(
                "Could not securely inspect shortlist pointer ancestry"
            ) from exc
    return ShortlistStorageAdmission(library, topic_name, identity)


def _publish_pointer(
    path: Path,
    content: bytes,
    *,
    max_bytes: int,
    library: Path,
    library_identity: tuple[int, int],
) -> None:
    """Atomic last-writer-wins pointer replacement at a verified anchored name."""
    require_shortlist_storage(publish=True)
    if len(content) > max_bytes:
        raise PaperShortlistError("Shortlist pointer is too large")
    try:
        with _parent_descriptor(
            path, create=True, library=library, library_identity=library_identity
        ) as parent:
            with _staged_file(parent, content, allow_consumed=True) as (temporary, identity):
                _check_pointer_target(path, parent, max_bytes)
                parent.verify()
                # Only this intentionally mutable basename is replaceable;
                # an intervening symlink is replaced, never followed.
                os.rename(temporary, path.name, src_dir_fd=parent.fd, dst_dir_fd=parent.fd)
                published = os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
                if not stat.S_ISREG(published.st_mode) or _node(published) != identity:
                    raise PaperShortlistError("Shortlist pointer changed identity")
            if _read_at(path, parent, max_bytes) != content:
                raise PaperShortlistError("Shortlist pointer publication changed")
            os.fsync(parent.fd)
    except OSError as exc:
        raise PaperShortlistError("Could not publish shortlist pointer safely") from exc


def _open_anchored_regular(parent: _DirectoryAnchor, name: str, *, append: bool) -> int:
    """Open/create a regular single-link file under this exact directory fd."""
    parent.verify()
    flags = (
        os.O_RDWR
        | (os.O_APPEND if append else 0)
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        before = os.stat(name, dir_fd=parent.fd, follow_symlinks=False)
    except FileNotFoundError:
        before = None
        flags |= os.O_CREAT | os.O_EXCL
    if before is not None and (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1):
        raise PaperShortlistError("Preview cost ledger or lock is not a private regular file")
    descriptor = os.open(name, flags, 0o600, dir_fd=parent.fd)
    try:
        opened = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent.fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or not stat.S_ISREG(current.st_mode)
            or current.st_nlink != 1
            or _node(opened) != _node(current)
            or (before is not None and _node(opened) != _node(before))
        ):
            raise PaperShortlistError("Preview cost ledger or lock changed during open")
        parent.verify()
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _refuse_parallel_legacy_log(
    path: Path,
    parent: _DirectoryAnchor,
    library: Path,
    library_identity: tuple[int, int],
) -> None:
    """Hold an anchored append when an unmigrated legacy-only ledger exists."""
    try:
        os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
    except FileNotFoundError:
        with _parent_descriptor(
            library / "cost_log.jsonl",
            library=library,
            library_identity=library_identity,
        ) as root:
            try:
                os.stat("cost_log.jsonl", dir_fd=root.fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise PaperShortlistError(
                    "Legacy cost ledger migration is required before recording this preview"
                )


def _append_anchored_cost_row(path: Path, parent: _DirectoryAnchor, payload: bytes) -> None:
    """Append under the caller's held lock, verify exact inode and synced length."""
    descriptor = _open_anchored_regular(parent, path.name, append=True)
    try:
        initial = os.fstat(descriptor)
        if initial.st_size and os.pread(descriptor, 1, initial.st_size - 1) != b"\n":
            raise PaperShortlistError("Preview cost ledger has an incomplete final row")
        parent.verify()
        if _node(os.fstat(descriptor)) != _node(
            os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)
        ):
            raise PaperShortlistError("Preview cost ledger changed before append")
        remaining = memoryview(payload)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise PaperShortlistError("Preview cost ledger append was incomplete")
            remaining = remaining[written:]
        os.fsync(descriptor)
        final = os.fstat(descriptor)
        if (
            not stat.S_ISREG(final.st_mode)
            or final.st_nlink != 1
            or _node(final) != _node(initial)
            or final.st_size != initial.st_size + len(payload)
            or _node(os.stat(path.name, dir_fd=parent.fd, follow_symlinks=False)) != _node(final)
        ):
            raise PaperShortlistError("Preview cost ledger identity changed after append")
        parent.verify()
        os.fsync(parent.fd)
    finally:
        os.close(descriptor)


def append_preview_cost_log(admission: ShortlistStorageAdmission, serialized: str) -> None:
    """Append an existing cost-log-format row via the originally admitted root."""
    if admission.library_identity is None:
        raise PaperShortlistError("No admitted library root for the preview cost ledger")
    if not hasattr(os, "pread"):
        raise PaperShortlistError("Safe preview cost ledger tail inspection is unavailable")
    payload = (serialized + "\n").encode("utf-8")
    if not serialized or "\n" in serialized or "\r" in serialized or len(payload) > _MAX_FILE_BYTES:
        raise PaperShortlistError("Preview cost ledger row is invalid or too large")
    try:
        value = strict_json_loads(serialized)
        _ = json.loads(serialized, object_pairs_hook=_unique_object)
    except ValueError as exc:
        raise PaperShortlistError("Preview cost ledger row must be valid JSON") from exc
    if not isinstance(value, dict):
        raise PaperShortlistError("Preview cost ledger row must be a JSON object")
    library = _absolute_direct_path(admission.library)
    path = library / ".distill" / "cost_log.jsonl"
    try:
        with _parent_descriptor(
            path,
            create=True,
            library=library,
            library_identity=admission.library_identity,
        ) as parent:
            # Same lock basename and locking protocol as jsonl_append_lock.
            lock_name = ".cost_log.jsonl.lock"
            lock_descriptor = _open_anchored_regular(parent, lock_name, append=False)
            try:
                lock_file = os.fdopen(lock_descriptor, "r+b")
            except BaseException:
                os.close(lock_descriptor)
                raise
            with (
                lock_file,
                exclusive_file_lock(
                    lock_file,
                    timeout_seconds=30.0,
                    timeout_message="Timed out waiting for preview cost ledger",
                ),
            ):
                parent.verify()
                if _node(os.fstat(lock_file.fileno())) != _node(
                    os.stat(lock_name, dir_fd=parent.fd, follow_symlinks=False)
                ):
                    raise PaperShortlistError("Preview cost ledger lock changed")
                # Legacy migration is a separate standard operation. Never
                # create a parallel ledger while a legacy-only history exists.
                _refuse_parallel_legacy_log(path, parent, library, admission.library_identity)
                _append_anchored_cost_row(path, parent, payload)
    except (OSError, TimeoutError) as exc:
        raise PaperShortlistError("Could not safely record preview cost ledger") from exc


def _check_age(created_at: str) -> None:
    try:
        created = _parse_time(created_at)
    except ValueError as exc:
        raise PaperShortlistError("Shortlist timestamp is invalid") from exc
    if _allow_stale():
        return
    age = datetime.now(UTC) - created
    if age > _max_age():
        raise PaperShortlistError(
            "Shortlist is older than DISTILL_SHORTLIST_MAX_AGE_HOURS. "
            "Preview again, or set DISTILL_SHORTLIST_ALLOW_STALE=1 to ingest it anyway."
        )


def _from_payload(payload: dict[str, object], *, expected_id: str) -> PaperShortlist:
    schema = payload.get("schema")
    if type(schema) is int and schema == 1:
        raise PaperShortlistError(
            "Legacy shortlist has no verified cost policy or identity; preview again"
        )
    if type(schema) is not int or schema != _SCHEMA:
        raise PaperShortlistError("Shortlist schema is not supported")
    shortlist_id = _string(payload, "id")
    if not _ID_RE.fullmatch(shortlist_id) or shortlist_id != expected_id:
        raise PaperShortlistError("Shortlist id does not match the file")
    papers_raw = payload.get("papers")
    if not isinstance(papers_raw, list):
        raise PaperShortlistError("Shortlist papers are missing or too long")
    papers_list = cast(list[object], papers_raw)
    if len(papers_list) > _MAX_PAPERS:
        raise PaperShortlistError("Shortlist papers are missing or too long")
    decoded = [_paper_from_row(row) for row in papers_list]
    papers = tuple(paper for paper, _score_value in decoded)
    scores = tuple(score for _paper, score in decoded)
    created_at = _string(payload, "created_at")
    _check_age(created_at)
    cost_mode = _policy(payload.get("cost_mode"))
    raw_receipts = payload.get("search_receipts", [])
    if not isinstance(raw_receipts, list):
        raise PaperShortlistError("Shortlist search receipts must be an array")
    try:
        receipts = tuple(SearchReceipt.from_row(row) for row in cast(list[object], raw_receipts))
    except ValueError as exc:
        raise PaperShortlistError(f"Invalid shortlist search receipt: {exc}") from exc
    result = PaperShortlist(
        id=shortlist_id,
        topic=_string(payload, "topic"),
        query=_string(payload, "query"),
        expansion_queries=tuple(
            _string_list(payload.get("expansion_queries"), "expansion_queries")
        ),
        model=_string(payload, "model"),
        created_at=created_at,
        papers=papers,
        scores=scores,
        search_receipts=receipts,
        cost_mode=cost_mode,
    )
    if len({paper.paper_id for paper in papers}) != len(papers):
        raise PaperShortlistError("Shortlist contains duplicate paper identities")
    if _shortlist_id(payload) != expected_id:
        raise PaperShortlistError("Shortlist content identity does not match the file")
    return result


def save_paper_shortlist(
    config: DistillConfig,
    *,
    topic: str,
    query: str,
    expansion_queries: list[str],
    model: str,
    ranked: list[RankedPaper],
    search_receipts: tuple[SearchReceipt, ...] = (),
    cost_mode: CostMode | None = None,
    storage_admission: ShortlistStorageAdmission | None = None,
) -> PaperShortlist:
    """Write the previewed set within its pre-discovery storage admission."""

    require_shortlist_storage(publish=True)
    admission = (
        storage_admission
        if storage_admission is not None
        else preflight_shortlist_storage(config, topic)
    )
    topic_name = _topic_name(config, topic)
    library = _library_path(config)
    if admission.library != library or admission.topic_name != topic_name:
        raise PaperShortlistError("Shortlist storage admission no longer matches library and topic")
    created_at = datetime.now(UTC).replace(microsecond=0).isoformat()
    mode = _policy(config.distill_cost_mode if cost_mode is None else cost_mode)
    payload: dict[str, object] = {
        "schema": _SCHEMA,
        "cost_mode": mode,
        "topic": topic_name,
        "query": query,
        "expansion_queries": expansion_queries,
        "model": model,
        "created_at": created_at,
        "papers": [_paper_row(item) for item in ranked],
        "search_receipts": [receipt.to_row() for receipt in search_receipts],
    }
    shortlist_id = _shortlist_id(payload)
    payload["id"] = shortlist_id
    result = _from_payload(payload, expected_id=shortlist_id)
    directory = _shortlist_dir(library, topic_name)
    text = json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if len(text.encode("utf-8")) > _MAX_FILE_BYTES:
        raise PaperShortlistError("Shortlist is too large")
    if admission.library_identity is None:
        library_identity = _library_node(library, create=True, exclusive_final=True)
    else:
        library_identity = admission.library_identity
        try:
            if _library_node(library) != library_identity:
                raise PaperShortlistError("Shortlist library root changed after preview preflight")
        except FileNotFoundError as exc:
            raise PaperShortlistError(
                "Shortlist library root disappeared after preview preflight"
            ) from exc
    path = directory / f"{shortlist_id}.json"
    _publish_immutable(
        path, text.encode("utf-8"), library=library, library_identity=library_identity
    )
    _publish_pointer(
        directory / "latest",
        (shortlist_id + "\n").encode("ascii"),
        max_bytes=65,
        library=library,
        library_identity=library_identity,
    )
    pointer = _pointer_path(library)
    _publish_pointer(
        pointer,
        (json.dumps({"id": shortlist_id, "topic": topic_name}, sort_keys=True) + "\n").encode(
            "utf-8"
        ),
        max_bytes=_MAX_POINTER_BYTES,
        library=library,
        library_identity=library_identity,
    )
    return replace(
        result, storage_admission=ShortlistStorageAdmission(library, topic_name, library_identity)
    )


def _load_topic_shortlist(
    library: Path,
    library_identity: tuple[int, int],
    topic_name: str,
    shortlist_id: str,
) -> PaperShortlist:
    if not (_ID_RE.fullmatch(shortlist_id) or _LEGACY_ID_RE.fullmatch(shortlist_id)):
        raise PaperShortlistError(
            "Shortlist id must be 64 hex characters (legacy 12 hex requires a fresh preview)"
        )
    path = _shortlist_dir(library, topic_name) / f"{shortlist_id}.json"
    try:
        result = _from_payload(
            _read_json(path, library=library, library_identity=library_identity),
            expected_id=shortlist_id,
        )
    except FileNotFoundError as exc:
        raise PaperShortlistError(
            f"No shortlist {shortlist_id} for this topic. Pass the topic used at preview time."
        ) from exc
    if result.topic != topic_name:
        raise PaperShortlistError("Shortlist topic does not match the requested topic")
    return result


def load_topic_shortlist(config: DistillConfig, topic: str, shortlist_id: str) -> PaperShortlist:
    """Load one topic shortlist by id."""
    library = _library_path(config)
    try:
        return _load_topic_shortlist(
            library, _library_node(library), _topic_name(config, topic), shortlist_id
        )
    except FileNotFoundError as exc:
        raise PaperShortlistError("No shortlist library exists. Preview a query first.") from exc


def load_topic_latest(config: DistillConfig, topic: str) -> PaperShortlist:
    """Load the topic's latest preview pointer."""
    library = _library_path(config)
    topic_name = _topic_name(config, topic)
    pointer = _shortlist_dir(library, topic_name) / "latest"
    try:
        identity = _library_node(library)
        raw = _read_regular(pointer, 65, library=library, library_identity=identity)
    except FileNotFoundError as exc:
        raise PaperShortlistError("This topic has no saved paper preview.") from exc
    if not re.fullmatch(rb"(?:[0-9a-f]{64}|[0-9a-f]{12})\n", raw):
        raise PaperShortlistError("Latest paper shortlist pointer is malformed")
    return _load_topic_shortlist(library, identity, topic_name, raw[:-1].decode("ascii"))


def load_library_last(config: DistillConfig) -> PaperShortlist:
    """Load the library-level last paper preview."""
    library = _library_path(config)
    path = _pointer_path(library)
    try:
        identity = _library_node(library)
        payload = _read_json(
            path, max_bytes=_MAX_POINTER_BYTES, library=library, library_identity=identity
        )
    except FileNotFoundError as exc:
        raise PaperShortlistError(
            "No saved paper preview. Pass --topic, or preview a query first."
        ) from exc
    topic = _string(payload, "topic")
    shortlist_id = _string(payload, "id")
    if (
        set(payload) != {"id", "topic"}
        or not topic
        or _topic_name(config, topic) != topic
        or not (_ID_RE.fullmatch(shortlist_id) or _LEGACY_ID_RE.fullmatch(shortlist_id))
    ):
        raise PaperShortlistError("The last paper preview pointer is incomplete or malformed.")
    return _load_topic_shortlist(library, identity, topic, shortlist_id)
