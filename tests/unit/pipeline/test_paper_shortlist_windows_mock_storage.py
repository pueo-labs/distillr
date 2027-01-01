"""Generated in-memory native-handle doubles for actual storage logic.

No filesystem, Win32 API, network, or private data is used here.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from distill.pipeline import _paper_shortlist_windows_storage as storage
from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_native import FileIdentity, FileSnapshot

_RECORD = ("topics", "topic", ".distill", "shortlists", "a" * 64 + ".json")
_LATEST = (*_RECORD[:-1], "latest")
_LAST = (".distill", "last-paper-shortlist.json")
_LEDGER = (".distill", "cost_log.jsonl")


@dataclass
class _Object:
    identity: int
    directory: bool
    raw: bytes = b""
    pos: int = 0
    revision: int = 0


class FakeNative:
    """Deliberately model identities, explicit create, raw bytes and lock scopes."""

    def __init__(self) -> None:
        self.entries = {(0, "root"): 1, (1, "home"): 2}
        self.objects = {1: _Object(1, True), 2: _Object(2, True)}
        self.next_id = 2
        self.created: list[str] = []
        self.locked = False
        self.volume = 1
        self.fail_readback = False
        self.rename_effect: str | None = None
        self.write_effect: str | None = None
        self.disposed: list[int] = []
        self.swap_lock = False
        self.swap_read = False

    def identity(self, handle: int) -> FileIdentity:
        return FileIdentity(self.volume, handle.to_bytes(16, "little"))

    @contextmanager
    def volume_root(self, drive: str) -> Generator[tuple[int, FileIdentity], None, None]:
        assert drive == "C:\\"
        yield 1, self.identity(1)

    @contextmanager
    def child(
        self,
        parent: int,
        name: str,
        *,
        directory: bool,
        access: int = 1,
        share: int = 1,
        create: bool = False,
        private: bool = True,
    ) -> Generator[int, None, None]:
        key = (parent, name)
        if create:
            assert private
            if key in self.entries:
                raise FileExistsError(name)
            self.next_id += 1
            self.entries[key] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, directory)
            self.created.append(name)
        if key not in self.entries:
            raise FileNotFoundError(name)
        handle = self.entries[key]
        if directory != self.objects[handle].directory:
            raise PaperShortlistError("unexpected fake object kind")
        yield handle

    def snapshot(self, handle: int, *, directory: bool, volume: int | None = None) -> FileSnapshot:
        obj = self.objects[handle]
        assert obj.directory == directory
        if volume is not None and volume != self.volume:
            raise PaperShortlistError("fake volume changed")
        return FileSnapshot(
            self.identity(handle),
            len(obj.raw),
            obj.revision,
            obj.revision,
            1,
            16 if directory else 0,
        )

    def private(self, handle: int, access: int, *, created: bool = False) -> None:
        assert handle in self.objects and access > 0
        if created:
            assert handle in self.entries.values()

    def read_bounded(self, handle: int, cap: int) -> bytes:
        raw = self.objects[handle].raw
        if len(raw) > cap:
            raise PaperShortlistError("fake cap")
        if self.swap_read:
            self.swap_read = False
            old_name = next(k for k, v in self.entries.items() if v == handle)
            self.next_id += 1
            self.entries[old_name] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, False, raw)
        return raw + b"x" if self.fail_readback else raw

    def write_all(self, handle: int, raw: bytes) -> None:
        obj = self.objects[handle]
        obj.raw = obj.raw[: obj.pos] + raw + obj.raw[obj.pos + len(raw) :]
        obj.pos += len(raw)
        obj.revision += 1
        if self.write_effect == "short":
            obj.raw = obj.raw[:-1]
        elif self.write_effect == "corrupt":
            obj.raw = obj.raw[:-1] + b"x"
        elif self.write_effect == "swap":
            key = next(k for k, v in self.entries.items() if v == handle)
            self.next_id += 1
            self.entries[key] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, False, obj.raw)

    def seek(self, handle: int, offset: int, origin: int) -> None:
        obj = self.objects[handle]
        obj.pos = (len(obj.raw) if origin == 2 else 0) + offset

    def read_tail(self, handle: int) -> bytes:
        return self.objects[handle].raw[-1:]

    def read_exact_at(self, handle: int, offset: int, size: int) -> bytes:
        return self.objects[handle].raw[offset : offset + size]

    def rename(self, handle: int, parent: int, name: str, *, replace: bool) -> None:
        target = (parent, name)
        if (target in self.entries and not replace) or self.rename_effect == "collision":
            raise FileExistsError(name)
        old = next(k for k, v in self.entries.items() if v == handle)
        if self.rename_effect == "swap-temp":
            self.next_id += 1
            self.entries[old] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, False, b"foreign temp")
            raise PaperShortlistError("fake changed temp")
        del self.entries[old]
        self.entries[target] = handle
        if self.rename_effect == "swap-target":
            self.next_id += 1
            self.entries[target] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, False, b"foreign target")
        if self.rename_effect == "uncertain":
            raise PaperShortlistError("fake uncertain rename")
        if self.rename_effect == "corrupt":
            self.objects[handle].raw += b"x"

    def dispose_owned(self, handle: int) -> None:
        old = next(k for k, v in self.entries.items() if v == handle)
        del self.entries[old]
        self.disposed.append(handle)

    @contextmanager
    def lock_zero(self, handle: int) -> Generator[None, None, None]:
        assert not self.locked and handle in self.objects
        self.locked = True
        if self.swap_lock:
            key = next(k for k, v in self.entries.items() if v == handle)
            self.next_id += 1
            self.entries[key] = self.next_id
            self.objects[self.next_id] = _Object(self.next_id, False, b"\0")
        try:
            yield
        finally:
            self.locked = False

    def resolve(self, start: int, path: tuple[str, ...]) -> int:
        for part in path:
            start = self.entries[start, part]
        return start


@pytest.fixture
def backend() -> tuple[storage.WindowsShortlistBackend, FakeNative]:
    fake = FakeNative()
    with patch.object(storage, "WindowsHandles", return_value=fake):
        actual = storage.WindowsShortlistBackend()
    return actual, fake


def test_storage_first_run_replay_conflict_and_guarded_ledger(backend) -> None:
    actual, fake = backend
    admission = actual.observe(r"C:\home\library")
    assert len(admission.prefix) == 2 and fake.created == []
    with (
        pytest.raises(PaperShortlistError, match="not yet created"),
        actual.open_library(admission),
    ):
        pass
    with actual.open_library(admission, create=True) as library:
        identity = library.identity
        library.inspect_pointer(_LATEST)
        library.publish_immutable(_RECORD, b"raw record")
        library.publish_immutable(_RECORD, b"raw record")
        with pytest.raises(PaperShortlistError, match="collision"):
            library.publish_immutable(_RECORD, b"other")
        library.publish_pointer(_LATEST, b"a" * 64 + b"\n")
        library.publish_pointer(_LATEST, b"b" * 64 + b"\n")
        library.publish_pointer(_LAST, b'{"id":"candidate"}')
        library.inspect_pointer(_LAST)
        with pytest.raises(PaperShortlistError, match="pointer path"):
            library.publish_pointer((".distill", "latest.json"), b"x")
        with pytest.raises(PaperShortlistError, match="publication bytes"):
            library.publish_pointer(_LATEST, b"x" * 66)
        with pytest.raises(PaperShortlistError, match="immutable record path"):
            library.publish_immutable((".distill", "unrelated.json"), b"x")
        with pytest.raises(PaperShortlistError, match="read exceeds cap"):
            library.read(_RECORD, 1)
        with pytest.raises(PaperShortlistError, match="missing relative"):
            library.read((), 1)
        library.append_cost_row('{"actual_cost":0}')
        library.append_cost_row('{"actual_cost":1}')
        for raw in ('{"x":1,"x":2}', '{"x":NaN}', "[]", "{}\n"):
            with pytest.raises(PaperShortlistError):
                library.append_cost_row(raw)
    assert not fake.locked and not any(name.endswith(".tmp") for _, name in fake.entries)
    with pytest.raises(PaperShortlistError, match="context closed"):
        library.read(_RECORD, 10)
    with actual.open_library(actual.observe(r"C:\home\library")) as replay:
        assert replay.identity == identity
        assert replay.read(_RECORD, 100) == b"raw record"
        assert replay.read(_LATEST, 65) == b"b" * 64 + b"\n"
        assert replay.read(_LEDGER, 100) == b'{"actual_cost":0}\n{"actual_cost":1}\n'
    with pytest.raises(FileExistsError), actual.open_library(admission, create=True):
        pytest.fail("missing first-run admission reused")


def test_storage_root_observation_changed_prefix_and_volume(backend) -> None:
    actual, fake = backend
    admission = actual.observe(r"C:\home\library")
    bad = storage.WindowsObservation("D:\\", admission.names, ())
    with pytest.raises(PaperShortlistError, match="observation"), actual.open_library(bad):
        pass
    fake.volume = 2
    with (
        pytest.raises(PaperShortlistError, match="drive root differs"),
        actual.open_library(admission),
    ):
        pass
    fake.volume = 1
    old = fake.entries.pop((1, "home"))
    with (
        pytest.raises(PaperShortlistError, match="ancestor disappeared"),
        actual.open_library(admission),
    ):
        pass
    fake.next_id += 1
    fake.entries[1, "home"] = fake.next_id
    fake.objects[fake.next_id] = _Object(fake.next_id, True)
    with (
        pytest.raises(PaperShortlistError, match="ancestor replaced"),
        actual.open_library(admission, create=True),
    ):
        pass
    assert (fake.next_id, "library") not in fake.entries and old == 2


def test_storage_uncertain_rename_preserves_published_identity(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        fake.rename_effect = "uncertain"
        with pytest.raises((PaperShortlistError, FileNotFoundError)):
            library.publish_immutable(_RECORD, b"raw record")
        fake.rename_effect = None
        assert library.read(_RECORD, 100) == b"raw record"
        assert fake.disposed == []
        library.publish_immutable(_RECORD, b"raw record")
        assert len(fake.disposed) == 1


def test_storage_stage_and_renamed_readback_failures(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        fake.fail_readback = True
        with pytest.raises(PaperShortlistError, match="staged content"):
            library.publish_immutable(_RECORD, b"raw")
        fake.fail_readback = False
        with pytest.raises(FileNotFoundError):
            library.read(_RECORD, 100)
        fake.rename_effect = "corrupt"
        with pytest.raises(PaperShortlistError, match="renamed handle bytes"):
            library.publish_immutable(_RECORD, b"raw")
        fake.rename_effect = None
        assert library.read(_RECORD, 100) == b"rawx"
        with pytest.raises(PaperShortlistError, match="collision"):
            library.publish_immutable(_RECORD, b"raw")
        assert not any(name.endswith(".tmp") for _, name in fake.entries)


def test_storage_legacy_log_incomplete_tail_and_uncertain_append(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        root = int.from_bytes(library.identity.file_id, "little")
        with fake.child(root, "cost_log.jsonl", directory=False, create=True) as legacy:
            fake.write_all(legacy, b'{"actual_cost":0}\n')
        with pytest.raises(PaperShortlistError, match="legacy"):
            library.append_cost_row('{"actual_cost":1}')
        assert fake.objects[legacy].raw == b'{"actual_cost":0}\n'
        fake.dispose_owned(legacy)
        library.append_cost_row('{"actual_cost":1}')
        ledger = fake.resolve(root, _LEDGER)
        fake.objects[ledger].raw = b"partial"
        with pytest.raises(PaperShortlistError, match="incomplete"):
            library.append_cost_row('{"actual_cost":2}')
        fake.objects[ledger].raw = b'{"actual_cost":1}\n'
        fake.write_effect = "short"
        with pytest.raises(PaperShortlistError, match="identity/length"):
            library.append_cost_row('{"actual_cost":2}')
        assert not fake.locked
        fake.objects[ledger].raw = b'{"actual_cost":1}\n'
        fake.write_effect = "corrupt"
        with pytest.raises(PaperShortlistError, match="readback"):
            library.append_cost_row('{"actual_cost":2}')
        assert not fake.locked


def test_storage_invalid_admission_and_retained_ancestor_replacement(backend) -> None:
    actual, fake = backend
    admission = actual.observe(r"C:\home\library")
    for invalid in (
        storage.WindowsObservation("C:\\", (), admission.prefix),
        storage.WindowsObservation("C:\\", admission.names, admission.prefix * 3),
    ):
        with pytest.raises(PaperShortlistError), actual.open_library(invalid):
            pass
    with (
        pytest.raises(PaperShortlistError, match="observation"),
        actual._root(admission.drive, admission.names, observation=None, create=True),
    ):
        pass
    # Explicitly end the context so its final recheck also sees the change.
    with (
        pytest.raises(PaperShortlistError, match="ancestor name changed"),
        actual.open_library(admission, create=True) as library,
    ):
        fake.next_id += 1
        fake.entries[1, "home"] = fake.next_id
        fake.objects[fake.next_id] = _Object(fake.next_id, True)
        library.read(_RECORD, 100)


def test_storage_mutable_collision_and_temp_identity_uncertainty(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        library.publish_pointer(_LATEST, b"a" * 64 + b"\n")
        fake.rename_effect = "collision"
        with pytest.raises(PaperShortlistError, match="mutable pointer collision"):
            library.publish_pointer(_LATEST, b"b" * 64 + b"\n")
        assert library.read(_LATEST, 65) == b"a" * 64 + b"\n"
        fake.rename_effect = "swap-temp"
        old_disposed = list(fake.disposed)
        with pytest.raises(PaperShortlistError, match="cleanup identity uncertain"):
            library.publish_immutable(_RECORD, b"ours")
        assert list(fake.disposed) == old_disposed
        assert any(obj.raw == b"foreign temp" for obj in fake.objects.values())
        fake.rename_effect = "swap-target"
        with pytest.raises(PaperShortlistError, match="renamed handle identity"):
            library.publish_immutable(_RECORD, b"ours")
        assert list(fake.disposed) == old_disposed
        assert library.read(_RECORD, 100) == b"foreign target"


def test_storage_named_revision_and_byte_count_rechecked(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        library.publish_immutable(_RECORD, b"ours")
        fake.fail_readback = True
        with pytest.raises(PaperShortlistError, match="read size/revision"):
            library.read(_RECORD, 100)
        fake.fail_readback = False
        fake.swap_read = True
        with pytest.raises(PaperShortlistError, match="named identity"):
            library.read(_RECORD, 100)
        with pytest.raises(PaperShortlistError, match="read exceeds cap"):
            library.read(_RECORD, -1)
        assert library.read(_RECORD, 100) == b"ours"


def test_storage_lock_identity_size_and_named_ledger_readback(backend) -> None:
    actual, fake = backend
    with actual.open_library(actual.observe(r"C:\home\library"), create=True) as library:
        library.append_cost_row('{"actual_cost":1}')
        root = int.from_bytes(library.identity.file_id, "little")
        lock_path = (".distill", ".cost_log.jsonl.lock")
        lock = fake.resolve(root, lock_path)
        fake.objects[lock].raw = b"unsafe"
        with pytest.raises(PaperShortlistError, match="lock size"):
            library.append_cost_row('{"actual_cost":2}')
        fake.objects[lock].raw = b"\0"
        fake.swap_lock = True
        with pytest.raises(PaperShortlistError, match="lock identity"):
            library.append_cost_row('{"actual_cost":2}')
        fake.swap_lock = False
        fake.write_effect = "swap"
        with pytest.raises(PaperShortlistError, match="named ledger changed"):
            library.append_cost_row('{"actual_cost":2}')
        assert not fake.locked


def test_windows_facade_uses_native_admission_and_shared_replay(backend, tmp_path) -> None:
    from pathlib import PureWindowsPath

    from distill.config import DistillConfig
    from distill.ingestors.papers.arxiv import PaperRecord
    from distill.pipeline import _paper_shortlist_windows_facade as facade
    from distill.pipeline import paper_shortlist as shortlist
    from distill.pipeline.ranking import RankedPaper

    actual, fake = backend
    config = DistillConfig(distill_output_dir=tmp_path / "unused")
    library = PureWindowsPath(r"C:\home\library")
    paper = PaperRecord(paper_id="2607.00001v1", title="First", abstract="Synthetic paper")
    ranked = RankedPaper(
        paper=paper,
        final_score=0.9,
        relevance_score=0.9,
        depth_score=0.1,
        novelty_score=0.1,
        credibility_score=0.1,
        rationale="fixture",
        selected_by="llm",
    )
    with (
        patch.object(facade, "_backend", return_value=actual),
        patch.object(shortlist, "_SAFE_WINDOWS", True),
        patch.object(shortlist, "_library_path", return_value=library),
    ):
        with pytest.raises(PaperShortlistError, match="No shortlist library"):
            shortlist.load_topic_shortlist(config, "tkg", "a" * 64)
        admission = shortlist.preflight_shortlist_storage(config, "tkg")
        assert fake.created == []
        with pytest.raises(PaperShortlistError, match="No admitted library"):
            shortlist.append_preview_cost_log(admission, '{"actual_cost":0}')
        assert fake.created == []
        saved = shortlist.save_paper_shortlist(
            config,
            topic="tkg",
            query="temporal",
            expansion_queries=["temporal"],
            model="local",
            ranked=[ranked],
            cost_mode="no-metered",
            storage_admission=admission,
        )
        assert saved.storage_admission is not None
        shortlist.append_preview_cost_log(saved.storage_admission, '{"actual_cost":0}')
        for replay in (
            shortlist.load_topic_shortlist(config, "tkg", saved.id),
            shortlist.load_topic_latest(config, "tkg"),
            shortlist.load_library_last(config),
        ):
            assert replay.id == saved.id and replay.cost_mode == "no-metered"
            assert replay.papers[0].paper_id == paper.paper_id
        identity = saved.storage_admission.library_identity
        assert isinstance(identity, storage.WindowsObservation)
        with pytest.raises(PaperShortlistError, match="configured library"):
            facade.read(PureWindowsPath(r"C:\home\other"), identity, library / "x", 1)
        with pytest.raises(PaperShortlistError, match="escapes"):
            facade.read(library, identity, library.parent / "x", 1)
        with pytest.raises(PaperShortlistError, match="library root"):
            facade.read(library, identity, library, 1)
        root_id = int.from_bytes(identity.prefix[-1].file_id, "little")
        ledger = fake.resolve(root_id, _LEDGER)
        assert fake.objects[ledger].raw == b'{"actual_cost":0}\n'
        pointer = fake.resolve(root_id, _LAST)
        fake.objects[pointer].raw = b'{"id":"one","id":"two","topic":"tkg"}'
        with pytest.raises(PaperShortlistError, match="duplicate"):
            shortlist.load_library_last(config)
