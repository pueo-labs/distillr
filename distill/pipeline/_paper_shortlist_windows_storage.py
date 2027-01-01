# pyright: strict
"""Candidate Windows handle-relative backend. CLI capability remains held.

No path-based operation, platform fallback, or activation is provided here.
"""

from __future__ import annotations

import contextlib
import json
import re
import uuid
from collections.abc import Generator
from dataclasses import dataclass

from distill.parsing import strict_json_loads
from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_native import (
    DELETE,
    READ_DATA,
    SHARE_DELETE,
    SHARE_READ,
    SHARE_WRITE,
    WRITE_DATA,
    FileIdentity,
    WindowsHandles,
    component,
    split_absolute,
)

__all__ = ["WindowsLibrary", "WindowsObservation", "WindowsShortlistBackend"]
_MAX_BYTES = 8_000_000
_LOCK_ACCESS = 0x0012019F  # Concrete GENERIC_READ | GENERIC_WRITE access.


def _hold(reason: str) -> PaperShortlistError:
    return PaperShortlistError(f"Windows shortlist storage held: {reason}")


@dataclass(frozen=True)
class WindowsObservation:
    drive: str
    names: tuple[str, ...]
    prefix: tuple[FileIdentity, ...]


@dataclass
class _Chain:
    native: WindowsHandles
    drive: str
    names: list[str]
    handles: list[int]
    ids: list[FileIdentity]
    private_from: int

    @property
    def handle(self) -> int:
        return self.handles[-1]

    @property
    def volume(self) -> int:
        return self.ids[0].volume

    def verify(self) -> None:
        with self.native.volume_root(self.drive) as (_, identity):
            if identity != self.ids[0]:
                raise _hold("drive root changed")
        for index, handle in enumerate(self.handles):
            if (
                self.native.snapshot(handle, directory=True, volume=self.volume).identity
                != self.ids[index]
            ):
                raise _hold("held directory changed")
            if index >= self.private_from:
                self.native.private(handle, READ_DATA)
            if index:
                with self.native.child(
                    self.handles[index - 1],
                    self.names[index - 1],
                    directory=True,
                    share=SHARE_READ | SHARE_WRITE,
                    private=index >= self.private_from,
                ) as check:
                    if (
                        self.native.snapshot(check, directory=True, volume=self.volume).identity
                        != self.ids[index]
                    ):
                        raise _hold("ancestor name changed")


class WindowsShortlistBackend:
    """Explicit native adapter only; not used by platform selection yet."""

    def __init__(self) -> None:
        self._native = WindowsHandles()

    @staticmethod
    def _validate_observation(
        drive: str,
        names: tuple[str, ...],
        observation: WindowsObservation | None,
        create: bool,
    ) -> None:
        if (
            not re.fullmatch(r"[A-Z]:\\", drive)
            or not names
            or any(component(name) != name for name in names)
        ):
            raise _hold("invalid library path")
        if create and observation is None:
            raise _hold("creation requires pre-discovery observation")
        if observation is not None and (
            observation.drive != drive
            or observation.names != names
            or not observation.prefix
            or len(observation.prefix) > len(names) + 1
        ):
            raise _hold("observation does not match library")

    @contextlib.contextmanager
    def _root(
        self,
        drive: str,
        names: tuple[str, ...],
        *,
        observation: WindowsObservation | None,
        create: bool,
    ) -> Generator[tuple[_Chain, bool], None, None]:
        self._validate_observation(drive, names, observation, create)
        with contextlib.ExitStack() as stack:
            first, identity = stack.enter_context(self._native.volume_root(drive))
            if observation is not None and observation.prefix[0] != identity:
                raise _hold("drive root differs from observation")
            chain = _Chain(self._native, drive, [], [first], [identity], len(names))
            for index, name in enumerate(names, 1):
                chain.verify()
                existing = observation is None or index < len(observation.prefix)
                # All newly created prefix components use private creation.
                # Existing ancestors above the library are identity anchored,
                # not subject to private-library ACL policy.
                private = index >= chain.private_from or not existing
                try:
                    handle = (
                        stack.enter_context(
                            self._native.child(
                                chain.handle,
                                name,
                                directory=True,
                                share=SHARE_READ | SHARE_WRITE,
                                private=private,
                                create=not existing and create,
                            )
                        )
                        if existing or create
                        else None
                    )
                except FileNotFoundError as exc:
                    if observation is not None:
                        raise _hold("observed ancestor disappeared") from exc
                    yield chain, False
                    chain.verify()
                    return
                if handle is None:
                    raise _hold("admitted library not yet created")
                actual = self._native.snapshot(handle, directory=True, volume=chain.volume).identity
                if existing and observation is not None and actual != observation.prefix[index]:
                    raise _hold("observed ancestor replaced")
                if not existing:
                    chain.private_from = min(chain.private_from, index)
                chain.names.append(name)
                chain.handles.append(handle)
                chain.ids.append(actual)
                chain.verify()
            yield chain, True
            chain.verify()

    def observe(self, raw_library: str) -> WindowsObservation:
        drive, names = split_absolute(raw_library)
        with self._root(drive, names, observation=None, create=False) as (chain, _):
            return WindowsObservation(drive, names, tuple(chain.ids))

    @contextlib.contextmanager
    def open_library(
        self,
        observation: WindowsObservation,
        *,
        create: bool = False,
    ) -> Generator[WindowsLibrary, None, None]:
        with self._root(
            observation.drive, observation.names, observation=observation, create=create
        ) as (chain, complete):
            if not complete:
                raise _hold("library incomplete")
            view = WindowsLibrary(chain)
            try:
                yield view
            finally:
                view.close()


class WindowsLibrary:
    """One admitted library with retained handles. Invalid outside its context."""

    def __init__(self, chain: _Chain) -> None:
        self._root = chain
        self._closed = False

    def close(self) -> None:
        self._closed = True

    @property
    def identity(self) -> FileIdentity:
        self._verify()
        return self._root.ids[-1]

    def observation(self) -> WindowsObservation:
        """Freeze the verified current chain while all its handles are retained."""
        self._verify()
        return WindowsObservation(self._root.drive, tuple(self._root.names), tuple(self._root.ids))

    def _verify(self) -> None:
        if self._closed:
            raise _hold("library context closed")
        self._root.verify()

    @contextlib.contextmanager
    def _parent(
        self, path: tuple[str, ...], *, create: bool = False
    ) -> Generator[tuple[_Chain, str], None, None]:
        self._verify()
        if not path:
            raise _hold("missing relative file path")
        names = tuple(component(name) for name in path)
        root = self._root
        chain = _Chain(
            root.native,
            root.drive,
            list(root.names),
            list(root.handles),
            list(root.ids),
            root.private_from,
        )
        with contextlib.ExitStack() as stack:
            for name in names[:-1]:
                chain.verify()
                try:
                    handle = stack.enter_context(
                        root.native.child(
                            chain.handle,
                            name,
                            directory=True,
                            share=SHARE_READ | SHARE_WRITE,
                        )
                    )
                except FileNotFoundError:
                    if not create:
                        raise
                    handle = stack.enter_context(
                        root.native.child(
                            chain.handle,
                            name,
                            directory=True,
                            share=SHARE_READ | SHARE_WRITE,
                            create=True,
                        )
                    )
                the_id = root.native.snapshot(handle, directory=True, volume=chain.volume).identity
                chain.names.append(name)
                chain.handles.append(handle)
                chain.ids.append(the_id)
                chain.verify()
            yield chain, names[-1]
            chain.verify()

    def _read(self, parent: _Chain, name: str, cap: int) -> tuple[bytes, FileIdentity]:
        parent.verify()
        n = parent.native
        with n.child(parent.handle, name, directory=False) as handle:
            before = n.snapshot(handle, directory=False, volume=parent.volume)
            if not 0 <= cap <= _MAX_BYTES or before.size > cap:
                raise _hold("read exceeds cap")
            raw = n.read_bounded(handle, cap)
            with n.child(parent.handle, name, directory=False) as current:
                if n.snapshot(current, directory=False, volume=parent.volume) != before:
                    raise _hold("read named identity/revision changed")
            n.private(handle, READ_DATA)
            if (
                len(raw) != before.size
                or n.snapshot(handle, directory=False, volume=parent.volume) != before
            ):
                raise _hold("read size/revision changed")
            parent.verify()
            return raw, before.identity

    def read(self, path: tuple[str, ...], cap: int) -> bytes:
        with self._parent(path) as (parent, name):
            return self._read(parent, name, cap)[0]

    @staticmethod
    def _pointer_cap(path: tuple[str, ...]) -> int:
        if (
            len(path) == 5
            and path[0] == "topics"
            and path[2:] == (".distill", "shortlists", "latest")
        ):
            return 65
        if path == (".distill", "last-paper-shortlist.json"):
            return 4096
        raise _hold("unapproved mutable pointer path")

    def inspect_pointer(self, path: tuple[str, ...]) -> None:
        cap = self._pointer_cap(path)
        try:
            self.read(path, cap)
        except FileNotFoundError:
            return

    @staticmethod
    def _record_path(path: tuple[str, ...]) -> bool:
        return (
            len(path) == 5
            and path[0] == "topics"
            and path[2:4] == (".distill", "shortlists")
            and re.fullmatch(r"[0-9a-f]{64}\.json", path[-1]) is not None
        )

    def publish_immutable(self, path: tuple[str, ...], raw: bytes) -> None:
        if not self._record_path(path):
            raise _hold("unapproved immutable record path")
        self._publish(path, raw, cap=_MAX_BYTES, replace=False)

    def publish_pointer(self, path: tuple[str, ...], raw: bytes) -> None:
        self._publish(path, raw, cap=self._pointer_cap(path), replace=True)

    def _temp_still_owned(self, parent: _Chain, name: str, identity: FileIdentity) -> bool:
        # Original held handle has WRITE_DATA and DELETE; permit those shares
        # only on our checking read handle, while original deny-delete protects.
        with parent.native.child(
            parent.handle,
            name,
            directory=False,
            share=SHARE_READ | SHARE_WRITE | SHARE_DELETE,
        ) as check:
            return (
                parent.native.snapshot(check, directory=False, volume=parent.volume).identity
                == identity
            )

    def _reuse_immutable(
        self,
        parent: _Chain,
        name: str,
        raw: bytes,
        cap: int,
        replace: bool,
    ) -> FileIdentity:
        if replace:
            raise _hold("mutable pointer collision")
        found, reused = self._read(parent, name, cap)
        if found != raw:
            raise _hold("immutable publication collision")
        return reused

    def _verify_renamed(
        self,
        parent: _Chain,
        name: str,
        handle: int,
        raw: bytes,
        cap: int,
        temp_id: FileIdentity,
    ) -> None:
        n = parent.native
        if not self._temp_still_owned(parent, name, temp_id):
            raise _hold("renamed handle identity changed")
        if n.read_bounded(handle, cap) != raw:
            raise _hold("renamed handle bytes differ")
        n.private(handle, READ_DATA | WRITE_DATA | DELETE, created=True)
        parent.verify()

    def _dispose_temp(self, parent: _Chain, name: str, handle: int, temp_id: FileIdentity) -> None:
        # Do not delete a possibly published handle after an uncertain rename.
        # First verify the temp name identity.
        if not self._temp_still_owned(parent, name, temp_id):
            raise _hold("temporary cleanup identity uncertain")
        parent.native.dispose_owned(handle)

    def _publish(self, path: tuple[str, ...], raw: object, *, cap: int, replace: bool) -> None:
        if not isinstance(raw, bytes) or not 0 < len(raw) <= cap:
            raise _hold("invalid publication bytes")
        with self._parent(path, create=True) as (parent, name):
            n = parent.native
            if replace:
                with contextlib.suppress(FileNotFoundError):
                    self._read(parent, name, cap)
            temp = f".distill-native-{uuid.uuid4().hex}.tmp"
            published = False
            reused_id: FileIdentity | None = None
            with n.child(
                parent.handle,
                temp,
                directory=False,
                access=READ_DATA | WRITE_DATA | DELETE,
                create=True,
            ) as handle:
                temp_id = n.snapshot(handle, directory=False, volume=parent.volume).identity
                try:
                    n.write_all(handle, raw)
                    if n.read_bounded(handle, cap) != raw:
                        raise _hold("staged content differs")
                    n.private(handle, READ_DATA | WRITE_DATA | DELETE, created=True)
                    parent.verify()
                    try:
                        n.rename(handle, parent.handle, name, replace=replace)
                    except FileExistsError as exc:
                        try:
                            reused_id = self._reuse_immutable(parent, name, raw, cap, replace)
                        except PaperShortlistError as collision:
                            raise collision from exc
                    else:
                        published = True
                        self._verify_renamed(parent, name, handle, raw, cap, temp_id)
                finally:
                    if not published:
                        self._dispose_temp(parent, temp, handle, temp_id)
            actual, identity = self._read(parent, name, cap)
            if actual != raw or identity != (reused_id if reused_id is not None else temp_id):
                raise _hold("published content or identity changed")

    @contextlib.contextmanager
    def _open_or_create(
        self,
        parent: _Chain,
        name: str,
        access: int,
        share: int,
    ) -> Generator[int, None, None]:
        with contextlib.ExitStack() as stack:
            try:
                handle = stack.enter_context(
                    parent.native.child(
                        parent.handle,
                        name,
                        directory=False,
                        access=access,
                        share=share,
                    )
                )
            except FileNotFoundError:
                handle = stack.enter_context(
                    parent.native.child(
                        parent.handle,
                        name,
                        directory=False,
                        access=access,
                        share=share,
                        create=True,
                    )
                )
            yield handle

    @staticmethod
    def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise _hold("duplicate ledger key")
            result[key] = value
        return result

    def _legacy_only(self, parent: _Chain) -> None:
        n = parent.native
        try:
            with n.child(parent.handle, "cost_log.jsonl", directory=False):
                return
        except FileNotFoundError:
            pass
        try:
            with n.child(self._root.handle, "cost_log.jsonl", directory=False):
                raise _hold("legacy cost ledger migration required")
        except FileNotFoundError:
            pass

    def _cost_payload(self, serialized: str) -> bytes:
        try:
            payload = (serialized + "\n").encode("utf-8")
            if (
                not serialized
                or "\r" in serialized
                or "\n" in serialized
                or len(payload) > _MAX_BYTES
            ):
                raise _hold("invalid cost row")
            value = strict_json_loads(serialized)
            _ = json.loads(serialized, object_pairs_hook=self._unique)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise _hold("invalid cost row JSON") from exc
        if not isinstance(value, dict):
            raise _hold("expected cost row object")
        return payload

    def _verify_ledger_lock(self, parent: _Chain, locker: int, lock_id: FileIdentity) -> None:
        n = parent.native
        parent.verify()
        with n.child(
            parent.handle,
            ".cost_log.jsonl.lock",
            directory=False,
            share=SHARE_READ | SHARE_WRITE,
        ) as check:
            if n.snapshot(check, directory=False, volume=parent.volume).identity != lock_id:
                raise _hold("ledger lock identity changed")
        lock = n.snapshot(locker, directory=False, volume=parent.volume)
        if lock.size not in (0, 1):
            raise _hold("unexpected lock size")
        if lock.size == 0:
            n.seek(locker, 0, 0)
            n.write_all(locker, b"\0")

    def _append_ledger(self, parent: _Chain, name: str, ledger: int, payload: bytes) -> None:
        n = parent.native
        before = n.snapshot(ledger, directory=False, volume=parent.volume)
        if before.size and n.read_tail(ledger) != b"\n":
            raise _hold("incomplete prior ledger row")
        parent.verify()
        n.private(ledger, READ_DATA | WRITE_DATA)
        n.seek(ledger, 0, 2)
        n.write_all(ledger, payload)
        after = n.snapshot(ledger, directory=False, volume=parent.volume)
        if after.identity != before.identity or after.size != before.size + len(payload):
            raise _hold("ledger append identity/length changed")
        if n.read_exact_at(ledger, before.size, len(payload)) != payload:
            raise _hold("ledger append readback differs")
        with n.child(
            parent.handle,
            name,
            directory=False,
            share=SHARE_READ | SHARE_WRITE,
        ) as current:
            if n.snapshot(current, directory=False, volume=parent.volume) != after:
                raise _hold("named ledger changed")
        n.private(ledger, READ_DATA | WRITE_DATA)
        parent.verify()

    def append_cost_row(self, serialized: str) -> None:
        """Existing .distill ledger and byte-zero protocol, no uncertain retry."""
        payload = self._cost_payload(serialized)
        with self._parent((".distill", "cost_log.jsonl"), create=True) as (parent, name):
            n = parent.native
            with self._open_or_create(
                parent,
                ".cost_log.jsonl.lock",
                _LOCK_ACCESS,
                SHARE_READ | SHARE_WRITE,
            ) as locker:
                lock_id = n.snapshot(locker, directory=False, volume=parent.volume).identity
                with n.lock_zero(locker):
                    self._verify_ledger_lock(parent, locker, lock_id)
                    self._legacy_only(parent)
                    with self._open_or_create(
                        parent,
                        name,
                        READ_DATA | WRITE_DATA,
                        SHARE_READ,
                    ) as ledger:
                        self._append_ledger(parent, name, ledger, payload)
