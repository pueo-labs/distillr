"""Native Windows storage and draft facade qualification on generated files."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import struct
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from distill.pipeline import _paper_shortlist_windows_native as native_abi
from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_native import (
    READ_DATA,
    SHARE_READ,
    SHARE_WRITE,
    WRITE_DATA,
    WindowsHandles,
    component,
    split_absolute,
)
from distill.pipeline._paper_shortlist_windows_storage import (
    WindowsLibrary,
    WindowsShortlistBackend,
)

_ID = "a" * 64
_RECORD = ("topics", "topic", ".distill", "shortlists", _ID + ".json")
_LATEST = ("topics", "topic", ".distill", "shortlists", "latest")
_LAST = (".distill", "last-paper-shortlist.json")


def test_native_path_parser_no_device_traversal_or_stream() -> None:
    assert split_absolute(r"C:\home\library") == ("C:\\", ("home", "library"))
    for path in (r"C:library", r"C:\a\..\b", r"\\host\share\x", r"\\.\pipe\x", "C:/x"):
        with pytest.raises(PaperShortlistError):
            split_absolute(path)
    for bad in (
        "",
        ".",
        "..",
        "a:b",
        "NUL.txt",
        "COM1",
        "LPT²",
        "a~1",
        "a.",
        "a ",
        "a/b",
        "a\\b",
        "\ud800",
    ):
        with pytest.raises(PaperShortlistError):
            component(bad)


def test_native_rename_buffer_includes_struct_size_plus_name() -> None:
    handle = object.__new__(WindowsHandles)
    calls: list[tuple[int, int, bytes]] = []

    def fake_set(_source: int, _io: object, buffer: object, size: int, info_class: int) -> int:
        calls.append((size, info_class, ctypes.string_at(buffer, size)))
        return 0

    handle._set = fake_set
    handle.rename(123, 456, "latest", replace=True)
    size, info_class, raw = calls[0]
    name = "latest".encode("utf-16-le")
    assert size == ctypes.sizeof(native_abi._RenameInfo) + len(name)
    assert info_class == 10
    info = native_abi._RenameInfo.from_buffer_copy(raw)
    assert (
        info.ReplaceIfExists == 1 and info.RootDirectory == 456 and info.FileNameLength == len(name)
    )
    offset = native_abi._RenameInfo.FileName.offset
    assert raw[offset : offset + len(name)] == name
    assert not any(raw[offset + len(name) :])


def _native_first_run_publish_replay_no_replace_and_cost(tmp_path: Path) -> None:
    path = tmp_path / "actual-backend"
    backend = WindowsShortlistBackend()
    admission = backend.observe(str(path))
    assert not path.exists()
    with backend.open_library(admission, create=True) as library:
        first = library.identity
        raw = b'{"schema":2,"id":"candidate"}\n'
        library.publish_immutable(_RECORD, raw)
        library.publish_immutable(_RECORD, raw)
        with pytest.raises(PaperShortlistError):
            library.publish_immutable(_RECORD, b"different")
        library.publish_pointer(_LATEST, b"b" * 64 + b"\n")
        library.publish_pointer(_LATEST, _ID.encode("ascii") + b"\n")
        library.publish_pointer(_LAST, b'{"id":"first","topic":"topic"}\n')
        library.publish_pointer(_LAST, b'{"id":"candidate","topic":"topic"}\n')
        with pytest.raises(PaperShortlistError):
            library.publish_pointer(_LATEST, b"x" * 66)
        with pytest.raises(PaperShortlistError):
            library.publish_pointer((".distill", "latest.json"), b"x")
        library.append_cost_row('{"actual_cost":0}')
        library.append_cost_row('{"actual_cost":1}')
        for row in ('{"x":1,"x":2}', '{"x":NaN}', "[]", "{}\n"):
            with pytest.raises(PaperShortlistError):
                library.append_cost_row(row)
    with pytest.raises(PaperShortlistError, match="context closed"):
        library.read(_RECORD, 8_000_000)
    current = backend.observe(str(path))
    with backend.open_library(current) as replay:
        assert replay.identity == first
        assert replay.read(_RECORD, 8_000_000) == raw
        assert replay.read(_LATEST, 65) == _ID.encode("ascii") + b"\n"
        assert replay.read(_LAST, 4096) == b'{"id":"candidate","topic":"topic"}\n'
        assert replay.read((".distill", "cost_log.jsonl"), 8_000_000) == (
            b'{"actual_cost":0}\n{"actual_cost":1}\n'
        )
    assert not list(path.rglob("*.tmp"))


def _create_private_fixture_file(library: WindowsLibrary, name: str, raw: bytes) -> None:
    """Use actual native exclusive creation, not the runner's default owner."""
    with (
        library._parent((name,)) as (parent, basename),
        parent.native.child(
            parent.handle,
            basename,
            directory=False,
            access=READ_DATA | WRITE_DATA,
            create=True,
        ) as handle,
    ):
        parent.native.write_all(handle, raw)
        parent.native.private(handle, READ_DATA | WRITE_DATA, created=True)
        assert parent.native.read_bounded(handle, len(raw)) == raw
    assert library.read((name,), len(raw)) == raw


def _native_preflight_parent_replacement_and_legacy_hold(tmp_path: Path) -> None:
    backend = WindowsShortlistBackend()
    corridor = tmp_path / "corridor"
    corridor.mkdir()
    missing = corridor / "new"
    observed = backend.observe(str(missing))
    corridor.rename(tmp_path / "prior")
    corridor.mkdir()
    with pytest.raises(PaperShortlistError), backend.open_library(observed, create=True):
        pytest.fail("replaced ancestor was admitted")
    assert not missing.exists()
    admission = backend.observe(str(missing))
    with backend.open_library(admission, create=True) as new_library:
        _create_private_fixture_file(new_library, "cost_log.jsonl", b'{"actual_cost":0}\n')
    legacy = missing / "cost_log.jsonl"
    current = backend.observe(str(missing))
    with (
        backend.open_library(current) as library,
        pytest.raises(PaperShortlistError, match="legacy"),
    ):
        library.append_cost_row('{"actual_cost":1}')
    assert legacy.read_bytes() == b'{"actual_cost":0}\n'
    assert not (missing / ".distill" / "cost_log.jsonl").exists()


def _native_link_negatives(tmp_path: Path, holds: list[str]) -> None:
    backend = WindowsShortlistBackend()
    path = tmp_path / "links-library"
    outside = tmp_path / "outside"
    with backend.open_library(backend.observe(str(outside)), create=True) as outside_library:
        _create_private_fixture_file(outside_library, "sentinel", b"unchanged synthetic sentinel")
    sentinel = outside / "sentinel"
    with backend.open_library(backend.observe(str(path)), create=True) as library:
        library.publish_immutable(_RECORD, b"own synthetic data")
        library.publish_pointer(_LATEST, _ID.encode("ascii") + b"\n")
    pointer = path.joinpath(*_LATEST)
    pointer.unlink()
    os.link(sentinel, pointer)
    try:
        with backend.open_library(backend.observe(str(path))) as library:
            with pytest.raises(PaperShortlistError, match="unsafe file links"):
                library.publish_pointer(_LATEST, b"b" * 64 + b"\n")
            with pytest.raises(PaperShortlistError, match="unsafe file links"):
                library.read(_LATEST, 65)
        assert sentinel.read_bytes() == b"unchanged synthetic sentinel"
    finally:
        pointer.unlink()
    try:
        pointer.symlink_to(sentinel)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        holds.append("native symlink privilege unavailable")
    else:
        try:
            assert pointer.is_symlink()
            with backend.open_library(backend.observe(str(path))) as library:
                with pytest.raises(PaperShortlistError):
                    library.publish_pointer(_LATEST, b"b" * 64 + b"\n")
                with pytest.raises(PaperShortlistError):
                    library.read(_LATEST, 65)
        finally:
            pointer.unlink()
    assert sentinel.read_bytes() == b"unchanged synthetic sentinel"
    junction = tmp_path / "junction"
    cmd = Path(os.environ["SYSTEMROOT"]) / "System32" / "cmd.exe"
    made = subprocess.run(
        [str(cmd), "/d", "/c", "mklink", "/J", "junction", "outside"],
        cwd=tmp_path,
        capture_output=True,
        timeout=8,
        check=False,
    )
    if made.returncode:
        assert not os.path.lexists(junction)
        holds.append("native junction fixture unavailable")
    else:
        try:
            assert junction.is_junction()
            with pytest.raises(PaperShortlistError):
                backend.observe(str(junction))
        finally:
            junction.rmdir()
    assert sentinel.read_bytes() == b"unchanged synthetic sentinel"


def _native_facade_roundtrip(tmp_path: Path, *, precreated: bool = False) -> None:
    from distill.config import DistillConfig
    from distill.ingestors.papers.arxiv import PaperRecord
    from distill.pipeline.paper_shortlist import (
        ShortlistStorageAdmission,
        append_preview_cost_log,
        load_library_last,
        load_topic_latest,
        load_topic_shortlist,
        preflight_shortlist_storage,
        save_paper_shortlist,
    )
    from distill.pipeline.ranking import RankedPaper

    config = DistillConfig(
        distill_output_dir=tmp_path / ("precreated-library" if precreated else "facade-library")
    )
    if precreated:
        from distill.pipeline._paper_shortlist_windows_acl import (
            WindowsAclApi,
            make_private_descriptor,
        )

        descriptor = make_private_descriptor(WindowsAclApi().current_user(), directory=True)
        for relative in (
            (),
            ("topics",),
            ("topics", "tkg"),
            ("topics", "tkg", ".distill"),
            ("topics", "tkg", ".distill", "shortlists"),
            (".distill",),
        ):
            _create_independent_directory(config.library_dir.joinpath(*relative), descriptor)
        before = sorted(config.library_dir.rglob("*"))
        admission = preflight_shortlist_storage(config, "tkg")
        assert sorted(config.library_dir.rglob("*")) == before
    else:
        admission = preflight_shortlist_storage(config, "tkg")
        assert not config.library_dir.exists()
        with pytest.raises(PaperShortlistError, match="No admitted library"):
            append_preview_cost_log(admission, '{"actual_cost":0}')
        assert not config.library_dir.exists()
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

    def save(observed: ShortlistStorageAdmission):
        return save_paper_shortlist(
            config,
            topic="tkg",
            query="temporal",
            expansion_queries=["temporal"],
            model="local-fixture",
            ranked=[ranked],
            cost_mode="no-metered",
            storage_admission=observed,
        )

    saved = save(admission)
    assert saved.storage_admission is not None
    append_preview_cost_log(saved.storage_admission, '{"actual_cost":0}')
    loaded = (
        load_topic_shortlist(config, "tkg", saved.id),
        load_topic_latest(config, "tkg"),
        load_library_last(config),
    )
    assert all(item.id == saved.id and item.cost_mode == "no-metered" for item in loaded)
    assert all(item.papers[0].paper_id == paper.paper_id for item in loaded)
    assert (
        config.library_dir / ".distill" / "cost_log.jsonl"
    ).read_bytes() == b'{"actual_cost":0}\n'

    stale = preflight_shortlist_storage(config, "tkg")
    config.library_dir.rename(tmp_path / ("prior-precreated" if precreated else "prior-facade"))
    backend = WindowsShortlistBackend()
    with backend.open_library(backend.observe(str(config.library_dir)), create=True):
        pass
    with pytest.raises(PaperShortlistError):
        save(stale)
    assert not list(config.library_dir.iterdir())


def _create_independent_directory(path: Path, descriptor: bytes) -> None:
    """Create a generated fixture via Win32, independent of the storage backend."""

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", ctypes.c_ulong),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", ctypes.c_int),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateDirectoryW
    create.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(SecurityAttributes)]
    create.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(descriptor)
    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), ctypes.addressof(buffer), 0)
    if not create(str(path), ctypes.byref(attributes)):
        raise ctypes.WinError(ctypes.get_last_error())


def _fixture_everyone_aces(path: Path, owner: bytes) -> tuple[bool, int, list[tuple[int, int]]]:
    """Independent named-object readback of the generated fixture, not backend admission."""
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    pp = ctypes.POINTER(pointer)
    get = advapi.GetNamedSecurityInfoW
    get.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_ulong, pp, pp, pp, pp, pp]
    get.restype = ctypes.c_ulong
    control = advapi.GetSecurityDescriptorControl
    control.argtypes = [pointer, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ulong)]
    control.restype = ctypes.c_int
    get_ace = advapi.GetAce
    get_ace.argtypes = [pointer, ctypes.c_ulong, pp]
    get_ace.restype = ctypes.c_int
    sid_length = advapi.GetLengthSid
    sid_length.argtypes = [pointer]
    sid_length.restype = ctypes.c_ulong
    free = kernel.LocalFree
    free.argtypes = [pointer]
    free.restype = pointer
    actual_owner, dacl, descriptor = pointer(), pointer(), pointer()
    status = get(
        str(path),
        1,
        5,
        ctypes.byref(actual_owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if status:
        raise ctypes.WinError(status)
    try:
        assert actual_owner.value and dacl.value and descriptor.value
        flags, revision = ctypes.c_ushort(), ctypes.c_ulong()
        if not control(descriptor, ctypes.byref(flags), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        assert revision.value == 1
        expected = ctypes.string_at(actual_owner, sid_length(actual_owner)) == owner
        _, _, acl_size, count, _ = struct.unpack("<BBHHH", ctypes.string_at(dacl, 8))
        assert 8 <= acl_size <= 65535
        everyone = bytes.fromhex("010100000000000100000000")
        entries = []
        for index in range(count):
            ace = pointer()
            if not get_ace(dacl, index, ctypes.byref(ace)):
                raise ctypes.WinError(ctypes.get_last_error())
            assert ace.value
            kind, ace_flags, size = struct.unpack("<BBH", ctypes.string_at(ace, 4))
            assert 4 <= size <= acl_size
            if kind == 0 and size == 8 + len(everyone):
                raw = ctypes.string_at(ace, size)
                if raw[8:] == everyone:
                    entries.append((ace_flags, struct.unpack_from("<L", raw, 4)[0]))
        return expected, flags.value, entries
    finally:
        assert not free(descriptor)


def _fixture_propagate_dacl(path: Path, descriptor: bytes) -> None:
    """Ask the kernel to propagate inheritable ACEs to existing generated children."""
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    pointer = ctypes.c_void_p
    set_acl = advapi.SetNamedSecurityInfoW
    set_acl.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_int,
        ctypes.c_ulong,
        pointer,
        pointer,
        pointer,
        pointer,
    ]
    set_acl.restype = ctypes.c_ulong
    offset = struct.unpack_from("<L", descriptor, 16)[0]
    buffer = ctypes.create_string_buffer(descriptor)
    # SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION.
    # The parent remains protected, and the existing unprotected child is eligible
    # for the OS's documented automatic propagation.
    status = set_acl(str(path), 1, 0x80000004, None, None, ctypes.addressof(buffer) + offset, None)
    if status:
        raise ctypes.WinError(status)


def _native_ordinary_and_inherited_preflight(tmp_path: Path) -> tuple[str, str]:
    from distill.config import DistillConfig
    from distill.pipeline._paper_shortlist_windows_acl import (
        WindowsAclApi,
        make_private_descriptor,
    )
    from distill.pipeline.paper_shortlist import preflight_shortlist_storage

    ordinary = DistillConfig(distill_output_dir=tmp_path / "ordinary-library")
    (ordinary.library_dir / "topics" / "tkg" / ".distill" / "shortlists").mkdir(parents=True)
    (ordinary.library_dir / ".distill").mkdir()
    before = sorted(ordinary.library_dir.rglob("*"))
    try:
        preflight_shortlist_storage(ordinary, "tkg")
    except PaperShortlistError as exc:
        # The runner's default token owner and inherited ACL are not controlled.
        # Record a precise policy hold, not a successful existing-library admission.
        assert str(exc).startswith("Windows shortlist ACL held:"), str(exc)
        ordinary_outcome = str(exc)
    else:
        ordinary_outcome = "admitted"
    assert sorted(ordinary.library_dir.rglob("*")) == before

    # Supply the current owner explicitly, so a default elevated owner cannot
    # mask this negative. Only the generated parent grants inheritable Everyone
    # rights; its child's DACL is intentionally not protected.
    owner = WindowsAclApi().current_user()
    private = make_private_descriptor(owner, directory=True)
    unsafe = bytearray(private)
    dacl = struct.unpack_from("<L", unsafe, 16)[0]
    everyone = bytes.fromhex("010100000000000100000000")  # S-1-1-0
    ace = struct.pack("<BBHL", 0, 0x03, 8 + len(everyone), 0x00120089) + everyone
    acl_size, count = struct.unpack_from("<HH", unsafe, dacl + 2)
    assert dacl + acl_size == len(unsafe)
    struct.pack_into("<HH", unsafe, dacl + 2, acl_size + len(ace), count + 1)
    unsafe.extend(ace)
    # Direct unsafe object control: prove the real ACE is present and effective,
    # independently of whether this OS/volume permits automatic inheritance.
    direct = DistillConfig(distill_output_dir=tmp_path / "unsafe-direct-library")
    _create_independent_directory(direct.library_dir, bytes(unsafe))
    direct_owner, direct_flags, direct_aces = _fixture_everyone_aces(direct.library_dir, owner)
    assert direct_owner and direct_flags & 0x1000
    assert any(not flags & 0x18 and mask & 1 for flags, mask in direct_aces), direct_aces
    with pytest.raises(PaperShortlistError, match="DACL contains principal outside private policy"):
        preflight_shortlist_storage(direct, "tkg")
    assert not list(direct.library_dir.iterdir())

    parent = tmp_path / "unsafe-inherited-parent"
    _create_independent_directory(parent, private)
    config = DistillConfig(distill_output_dir=parent / "library")
    child = bytearray(private)
    control = struct.unpack_from("<H", child, 2)[0]
    struct.pack_into("<H", child, 2, (control & ~0x1000) | 0x0100)
    _create_independent_directory(config.library_dir, bytes(child))
    assert not list(config.library_dir.iterdir())
    _fixture_propagate_dacl(parent, bytes(unsafe))
    parent_owner, parent_flags, parent_aces = _fixture_everyone_aces(parent, owner)
    assert parent_owner and parent_flags & 0x1000
    assert any(flags & 0x02 and mask & 1 for flags, mask in parent_aces), parent_aces
    child_owner, child_flags, child_aces = _fixture_everyone_aces(config.library_dir, owner)
    assert child_owner
    print(
        json.dumps(
            {
                "unsafe_fixture_readback": {
                    "direct_aces": direct_aces,
                    "direct_control": direct_flags,
                    "parent_aces": parent_aces,
                    "parent_control": parent_flags,
                    "child_aces": child_aces,
                    "child_control": child_flags,
                }
            }
        ),
        flush=True,
    )
    effective = [(flags, mask) for flags, mask in child_aces if not flags & 0x08 and mask & 1]
    # Never call an absent fixture a product rejection. If an effective unsafe
    # grant actually exists, demand rejection even if its inherited flag is absent.
    if effective:
        with pytest.raises(
            PaperShortlistError, match="DACL contains principal outside private policy"
        ):
            preflight_shortlist_storage(config, "tkg")
    assert not list(config.library_dir.iterdir())
    inherited_outcome = (
        "rejected-confirmed-inherited-everyone"
        if any(flags & 0x10 for flags, _ in effective)
        else "fixture-hold-no-confirmed-inherited-everyone"
    )
    return ordinary_outcome, inherited_outcome


def _native_probe(tmp_path: Path, mode: str) -> subprocess.CompletedProcess[bytes]:
    token = (tmp_path / ".generated-fixture").read_text(encoding="ascii")
    return subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), mode, str(tmp_path), token],
        capture_output=True,
        timeout=8,
        check=False,
    )


def _native_lock_probe(tmp_path: Path, *, crt: bool) -> int:
    path = tmp_path / "lock-library"
    if crt:
        import msvcrt

        with (path / ".distill" / ".cost_log.jsonl.lock").open("r+b", buffering=0) as lock:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno != errno.EACCES:
                    raise
                return 73
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        return 0
    backend = WindowsShortlistBackend()
    with (
        backend.open_library(backend.observe(str(path))) as library,
        library._parent((".distill", ".cost_log.jsonl.lock")) as (parent, name),
        parent.native.child(
            parent.handle,
            name,
            directory=False,
            access=0x0012019F,
            share=SHARE_READ | SHARE_WRITE,
        ) as lock,
    ):
        try:
            with parent.native.lock_zero(lock, timeout=0.25):
                return 0
        except TimeoutError:
            return 73


def _native_lock_contention(tmp_path: Path) -> None:
    import msvcrt

    backend = WindowsShortlistBackend()
    path = tmp_path / "lock-library"
    with backend.open_library(backend.observe(str(path)), create=True) as library:
        library.append_cost_row('{"actual_cost":0}')
        for mode in ("--crt-lock-probe", "--native-lock-probe"):
            free = _native_probe(tmp_path, mode)
            assert free.returncode == 0, free.stderr
        with (
            library._parent((".distill", ".cost_log.jsonl.lock")) as (parent, name),
            parent.native.child(
                parent.handle,
                name,
                directory=False,
                access=0x0012019F,
                share=SHARE_READ | SHARE_WRITE,
            ) as lock,
            parent.native.lock_zero(lock, timeout=0.25),
        ):
            proc = _native_probe(tmp_path, "--crt-lock-probe")
            assert proc.returncode == 73, proc.stderr
        with (path / ".distill" / ".cost_log.jsonl.lock").open("r+b", buffering=0) as crt:
            msvcrt.locking(crt.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                proc = _native_probe(tmp_path, "--native-lock-probe")
                assert proc.returncode == 73, proc.stderr
            finally:
                crt.seek(0)
                msvcrt.locking(crt.fileno(), msvcrt.LK_UNLCK, 1)
        for mode in ("--crt-lock-probe", "--native-lock-probe"):
            free = _native_probe(tmp_path, mode)
            assert free.returncode == 0, free.stderr
        library.append_cost_row('{"actual_cost":1}')
        assert library.read((".distill", "cost_log.jsonl"), 1000) == (
            b'{"actual_cost":0}\n{"actual_cost":1}\n'
        )


@pytest.mark.skipif(
    os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"},
    reason="Native x64 Windows storage handle test; other platforms not qualified",
)
def test_native_windows_storage_subprocess(tmp_path: Path) -> None:
    root = tmp_path / "generated-storage"
    root.mkdir()
    system_root = os.environ["SYSTEMROOT"]
    token = uuid.uuid4().hex
    (root / ".generated-fixture").write_text(token, encoding="ascii")
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "--native-suite",
            str(root),
            token,
        ],
        env={
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "TEMP": str(root),
            "TMP": str(root),
            "TMPDIR": str(root),
        },
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    diagnostic = f"{proc.stdout}\n{proc.stderr}"
    lines = proc.stdout.splitlines()
    assert lines, diagnostic
    receipt = json.loads(lines[-1])
    assert receipt["native_x64"] is True and receipt["facade_enabled"] is True, diagnostic
    assert receipt["unsafe_inherited_library"] == "rejected-confirmed-inherited-everyone", (
        diagnostic
    )
    if proc.returncode == 77:
        assert receipt["holds"], diagnostic
        pytest.skip("Windows storage fixture incomplete: " + "; ".join(receipt["holds"]))
    assert proc.returncode == 0 and receipt["holds"] == [], diagnostic
    assert receipt["groups"] == 8, diagnostic
    ordinary = receipt["ordinary_precreated_library"]
    assert ordinary == "admitted" or ordinary.startswith("Windows shortlist ACL held:"), diagnostic
    print(f"Windows ordinary precreated library: {ordinary}")
    print(proc.stdout.strip())


if __name__ == "__main__":
    if (
        os.name != "nt"
        or len(sys.argv) != 4
        or sys.argv[1]
        not in {
            "--native-suite",
            "--crt-lock-probe",
            "--native-lock-probe",
        }
    ):
        raise SystemExit("Native suite requires generated fixture path and explicit mode")
    # Constructor verifies actual non-emulated x64 process using IsWow64Process2,
    # not merely platform.machine() metadata.
    WindowsHandles()
    target = Path(sys.argv[2])
    token = sys.argv[3]
    assert target.name == "generated-storage" and target.is_dir() and len(token) == 32
    marker = target / ".generated-fixture"
    assert (
        marker.is_file() and not marker.is_symlink() and marker.read_text(encoding="ascii") == token
    )
    if sys.argv[1] != "--native-suite":
        raise SystemExit(_native_lock_probe(target, crt=sys.argv[1] == "--crt-lock-probe"))
    assert list(target.iterdir()) == [marker]
    _native_first_run_publish_replay_no_replace_and_cost(target)
    _native_preflight_parent_replacement_and_legacy_hold(target)
    _native_facade_roundtrip(target)
    _native_facade_roundtrip(target, precreated=True)
    ordinary_outcome, inherited_outcome = _native_ordinary_and_inherited_preflight(target)
    holds: list[str] = []
    _native_link_negatives(target, holds)
    _native_lock_contention(target)
    from distill.pipeline.paper_shortlist import _SAFE_WINDOWS

    print(
        json.dumps(
            {
                "native_x64": True,
                "groups": 8,
                "unsafe_inherited_library": inherited_outcome,
                "ordinary_precreated_library": ordinary_outcome,
                "holds": holds,
                "facade_enabled": _SAFE_WINDOWS,
            }
        ),
        flush=True,
    )
    raise SystemExit(77 if holds else 0)
