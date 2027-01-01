# pyright: strict
"""Private descriptor-relative shortlist storage primitives."""

from __future__ import annotations

import contextlib
import os
import stat
import uuid
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path


class PaperShortlistError(Exception):
    """A saved paper shortlist is missing, stale, or unreadable."""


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


@contextlib.contextmanager
def _staged_file(
    parent: _DirectoryAnchor,
    content: bytes,
    *,
    allow_consumed: bool = False,
) -> Generator[tuple[str, tuple[int, int]], None, None]:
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
