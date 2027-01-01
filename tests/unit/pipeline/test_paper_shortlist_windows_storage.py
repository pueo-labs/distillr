"""Direct tests for held production Windows backend; never enable CLI."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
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
    assert receipt["native_x64"] is True and receipt["production_enabled"] is False, diagnostic
    if proc.returncode == 77:
        assert receipt["holds"], diagnostic
        pytest.skip("Windows storage fixture incomplete: " + "; ".join(receipt["holds"]))
    assert proc.returncode == 0 and receipt["holds"] == [], diagnostic
    assert receipt["groups"] == 4, diagnostic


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
    holds: list[str] = []
    _native_link_negatives(target, holds)
    _native_lock_contention(target)
    print(
        json.dumps(
            {
                "native_x64": True,
                "groups": 4,
                "holds": holds,
                "production_enabled": False,
            }
        ),
        flush=True,
    )
    raise SystemExit(77 if holds else 0)
