"""Generated Win32 API doubles for held production Windows operations.

These tests exercise Python ABI marshalling and failure handling on any
64-bit platform. They are not evidence of native Windows filesystem behavior.
"""

from __future__ import annotations

import ctypes
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from distill.pipeline import _paper_shortlist_windows_native as native
from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_acl import make_private_descriptor

_USER = bytes.fromhex("010100000000000512000000")


def _arch(process: object, process_machine: Any, machine: Any) -> int:
    process_machine._obj.value = 0
    machine._obj.value = 0x8664
    return 1


@pytest.fixture
def handles(monkeypatch: pytest.MonkeyPatch) -> tuple[native.WindowsHandles, SimpleNamespace]:
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("ABI doubles use the production 64-bit structure layouts")
    kernel, nt = Mock(), Mock()
    kernel.GetCurrentProcess.return_value = 1
    kernel.IsWow64Process2.side_effect = _arch
    acl = Mock()
    acl.current_user.return_value = _USER
    state = SimpleNamespace(
        kernel=kernel,
        nt=nt,
        acl=acl,
        error=0,
        attrs=0,
        tag=0,
        directory=0,
        delete=0,
        size=3,
        links=1,
        volume=7,
        file_type=1,
        count=0,
    )
    monkeypatch.setattr(native, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(
        native.C, "WinDLL", lambda dll, **_kw: kernel if dll == "kernel32" else nt, raising=False
    )
    monkeypatch.setattr(native.C, "get_last_error", lambda: state.error, raising=False)
    monkeypatch.setattr(native, "WindowsAclApi", lambda: acl)
    api = native.WindowsHandles()
    kernel.CloseHandle.return_value = 1
    kernel.GetFileType.side_effect = lambda _handle: state.file_type

    def query(_handle: int, kind: int, target: Any, size: int) -> int:
        info = target._obj
        assert ctypes.sizeof(info) == size
        if kind == 9:
            info.FileAttributes, info.ReparseTag = state.attrs, state.tag
        elif kind == 18:
            info.VolumeSerialNumber = state.volume
            info.FileId[0] = 3
        elif kind == 0:
            info.LastWriteTime, info.ChangeTime = 11, 12
        elif kind == 1:
            info.EndOfFile, info.NumberOfLinks = state.size, state.links
            info.DeletePending, info.Directory = state.delete, state.directory
        else:
            raise AssertionError(kind)
        return 1

    kernel.GetFileInformationByHandleEx.side_effect = query
    return api, state


def test_native_construction_requires_platform_and_abi(handles) -> None:
    api, state = handles
    assert api.owner == _USER
    assert state.kernel.CreateFileW.restype is ctypes.c_void_p
    with (
        patch.object(native, "os", SimpleNamespace(name="posix")),
        pytest.raises(PaperShortlistError, match="Windows required"),
    ):
        native.WindowsHandles()
    with (
        patch.object(native.C, "sizeof", return_value=4),
        pytest.raises(PaperShortlistError, match="ABI"),
    ):
        native.WindowsHandles()
    state.kernel.IsWow64Process2.side_effect = None
    state.kernel.IsWow64Process2.return_value = 0
    with pytest.raises(PaperShortlistError, match="x64"):
        native.WindowsHandles()


def test_native_status_and_handle_cleanup(handles) -> None:
    api, state = handles
    native.WindowsHandles._ntcheck(0, "success")
    for status, error in (
        (0xC0000034, FileNotFoundError),
        (0xC0000035, FileExistsError),
        (0xC0000022, PaperShortlistError),
    ):
        with pytest.raises(error):
            native.WindowsHandles._ntcheck(status, "native operation")
    with api.owned(123) as handle:
        assert handle == 123
    state.kernel.CloseHandle.assert_called_with(123)
    for value in (0, ctypes.c_void_p(-1).value):
        with pytest.raises(PaperShortlistError), api.owned(value):
            pytest.fail("invalid handle yielded")
    state.kernel.CloseHandle.return_value = 0
    with pytest.raises(PaperShortlistError, match="close handle"), api.owned(123):
        pass
    api.private(456, native.WRITE_DATA, created=True)
    state.acl.inspect.assert_called_with(
        456,
        expected_owner=_USER,
        required_access=native.WRITE_DATA | native.READ_ATTRIBUTES | native.READ_CONTROL,
        require_protected=True,
    )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("file_type", 2, "disk handle"),
        ("attrs", 0x400, "reparse"),
        ("tag", 123, "reparse"),
        ("attrs", 0x10, "object kind"),
        ("directory", 1, "object kind"),
        ("delete", 1, "links"),
        ("size", -1, "links"),
        ("links", 2, "links"),
        ("volume", 8, "cross-volume"),
    ],
)
def test_snapshot_rejects_unsafe_native_metadata(handles, field, value, message) -> None:
    api, state = handles
    assert api.snapshot(123, directory=False, volume=7).size == 3
    setattr(state, field, value)
    with pytest.raises(PaperShortlistError, match=message):
        api.snapshot(123, directory=False, volume=7)


def test_relative_child_uses_private_descriptor_and_exact_disposition(handles) -> None:
    api, state = handles

    def opened(
        out, access, attrs, ios, _allocation, _attributes, share, disposition, options, _ea, _ea_len
    ):
        attributes = attrs._obj
        name = attributes.ObjectName.contents
        assert attributes.RootDirectory == 55
        assert ctypes.string_at(name.Buffer, name.Length).decode("utf-16-le") == "child"
        assert attributes.Attributes & native._DONT_REPARSE
        assert options & native._OPEN_REPARSE
        assert not share & native.SHARE_DELETE
        if disposition == 2:
            descriptor = make_private_descriptor(_USER, directory=False)
            assert ctypes.string_at(attributes.SecurityDescriptor, len(descriptor)) == descriptor
            assert access & native.READ_CONTROL
        else:
            assert not attributes.SecurityDescriptor
        out._obj.value = 123
        ios._obj.Information = disposition
        return 0

    state.nt.NtCreateFile.side_effect = opened
    with api.child(55, "child", directory=False, create=True) as handle:
        assert handle == 123
    assert state.acl.inspect.call_args.kwargs["require_protected"] is True
    with api.child(55, "child", directory=False, private=False) as handle:
        assert handle == 123
    with (
        pytest.raises(PaperShortlistError, match="private descriptor"),
        api.child(55, "child", directory=False, create=True, private=False),
    ):
        pass
    state.acl.current_user.return_value = b"changed"
    with (
        pytest.raises(PaperShortlistError, match="current user changed"),
        api.child(55, "child", directory=False),
    ):
        pass
    state.acl.current_user.return_value = _USER
    state.nt.NtCreateFile.side_effect = None
    state.nt.NtCreateFile.return_value = 0
    with (
        pytest.raises(PaperShortlistError, match="missing native"),
        api.child(55, "child", directory=False),
    ):
        pass

    def not_created(out, *_args):
        out._obj.value = 123
        return 0

    state.nt.NtCreateFile.side_effect = not_created
    with (
        pytest.raises(PaperShortlistError, match="exclusive create"),
        api.child(55, "child", directory=False, create=True),
    ):
        pass
    state.kernel.CloseHandle.assert_called_with(123)


def test_volume_root_checks_native_mapping_and_filesystem(handles) -> None:
    api, state = handles
    state.directory, state.attrs = 1, 0x10
    state.kernel.GetDriveTypeW.return_value = 3
    state.kernel.CreateFileW.return_value = 123

    def volume(_drive, buf, _size):
        buf.value = "\\\\?\\Volume{12345678-1234-1234-1234-123456789abc}\\"
        return 1

    def fs(_handle, _name, _size, _serial, _component, _flags, buf, _len):
        buf.value = "NTFS"
        return 1

    state.kernel.GetVolumeNameForVolumeMountPointW.side_effect = volume
    state.kernel.GetVolumeInformationByHandleW.side_effect = fs
    with api.volume_root("C:\\") as (handle, identity):
        assert handle == 123 and identity.volume == 7
    state.kernel.GetDriveTypeW.return_value = 4
    with pytest.raises(PaperShortlistError, match="fixed local drive"), api.volume_root("C:\\"):
        pass
    state.kernel.GetDriveTypeW.return_value = 3
    with (
        patch.object(api, "snapshot", side_effect=[Mock(identity=1), Mock(identity=2)]),
        pytest.raises(PaperShortlistError, match="mapping changed"),
        api.volume_root("C:\\"),
    ):
        pass

    def unsupported(*args):
        args[-2].value = "FAT32"
        return 1

    state.kernel.GetVolumeInformationByHandleW.side_effect = unsupported
    with pytest.raises(PaperShortlistError, match="NTFS"), api.volume_root("C:\\"):
        pass
    state.kernel.GetVolumeNameForVolumeMountPointW.side_effect = lambda *_: 1
    with pytest.raises(PaperShortlistError, match="volume identity"), api.volume_root("C:\\"):
        pass


def _read_chunks(state, chunks: list[bytes | int]) -> None:
    items = iter(chunks)

    def read(_handle, buffer, count, got, _overlap):
        value = next(items)
        if isinstance(value, bytes):
            assert len(value) <= count
            ctypes.memmove(buffer, value, len(value))
            got._obj.value = len(value)
        else:
            got._obj.value = value
        return 1

    state.kernel.ReadFile.side_effect = read
    state.kernel.SetFilePointerEx.return_value = 1


def test_native_read_limits_tail_and_exact_extent(handles) -> None:
    api, state = handles
    _read_chunks(state, [b"ab", b""])
    assert api.read_bounded(1, 2) == b"ab"
    _read_chunks(state, [b"abc"])
    with pytest.raises(PaperShortlistError, match="exceeds cap"):
        api.read_bounded(1, 2)
    _read_chunks(state, [4])
    with pytest.raises(PaperShortlistError, match="read count"):
        api.read_bounded(1, 2)
    with pytest.raises(PaperShortlistError, match="read cap"):
        api.read_bounded(1, -1)
    _read_chunks(state, [b"a", b"b"])
    assert api.read_exact_at(1, 17, 2) == b"ab"
    _read_chunks(state, [b""])
    with pytest.raises(PaperShortlistError, match="extent read"):
        api.read_exact_at(1, 0, 2)
    with pytest.raises(PaperShortlistError, match="read extent"):
        api.read_exact_at(1, -1, 1)
    _read_chunks(state, [b"\n"])
    assert api.read_tail(1) == b"\n"
    _read_chunks(state, [b""])
    with pytest.raises(PaperShortlistError, match="tail missing"):
        api.read_tail(1)


def test_native_write_requires_exact_count_flush_and_owned_disposition(handles) -> None:
    api, state = handles
    state.kernel.FlushFileBuffers.return_value = 1

    def write(_handle, buffer, count, wrote, _overlap):
        assert ctypes.string_at(buffer, count) == b"abc"
        wrote._obj.value = count
        return 1

    state.kernel.WriteFile.side_effect = write
    api.write_all(1, b"abc")
    state.kernel.FlushFileBuffers.assert_called_with(1)
    with pytest.raises(PaperShortlistError, match="write size"):
        api.write_all(1, b"")
    state.kernel.WriteFile.side_effect = lambda *_: 1
    with pytest.raises(PaperShortlistError, match="partial"):
        api.write_all(1, b"abc")
    state.kernel.WriteFile.side_effect = write
    state.kernel.FlushFileBuffers.return_value = 0
    with pytest.raises(PaperShortlistError, match="flush"):
        api.write_all(1, b"abc")
    state.nt.NtSetInformationFile.return_value = 0
    api.dispose_owned(123)
    assert state.nt.NtSetInformationFile.call_args.args[-1] == 13


def test_native_lock_retry_timeout_and_unlock_failure(
    handles, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, state = handles
    clock = Mock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr(native, "time", clock)
    state.error = 33
    state.kernel.LockFileEx.side_effect = [0, 1]
    state.kernel.UnlockFileEx.return_value = 1
    with api.lock_zero(1):
        pass
    clock.sleep.assert_called_once_with(0.05)
    state.kernel.LockFileEx.side_effect = None
    state.kernel.LockFileEx.return_value = 0
    clock.monotonic.side_effect = [0, 1]
    with pytest.raises(TimeoutError), api.lock_zero(1, 0.5):
        pass
    clock.monotonic.side_effect = None
    state.error = 5
    with pytest.raises(PaperShortlistError, match="lock unavailable"), api.lock_zero(1):
        pass
    state.kernel.LockFileEx.return_value = 1
    state.kernel.UnlockFileEx.return_value = 0
    with pytest.raises(PaperShortlistError, match="unlock byte zero"), api.lock_zero(1):
        pass


def test_native_architecture_and_directory_creation_controls(handles) -> None:
    api, state = handles

    def emulated(_pid, process, machine):
        process._obj.value = 0x8664
        machine._obj.value = 0xAA64
        return 1

    state.kernel.IsWow64Process2.side_effect = emulated
    with pytest.raises(PaperShortlistError, match="x64"):
        native.WindowsHandles()

    def non_x64(_pid, process, machine):
        process._obj.value = 0
        machine._obj.value = 0xAA64
        return 1

    state.kernel.IsWow64Process2.side_effect = non_x64
    with pytest.raises(PaperShortlistError, match="x64"):
        native.WindowsHandles()
    state.directory, state.attrs = 1, 0x10

    def opened(out, access, attrs, ios, _alloc, _attr, _share, disposition, options, *_):
        assert options & native._DIRECTORY and access & native.TRAVERSE
        if disposition == 2:
            raw = make_private_descriptor(_USER, directory=True)
            assert ctypes.string_at(attrs._obj.SecurityDescriptor, len(raw)) == raw
        else:
            assert not attrs._obj.SecurityDescriptor
        out._obj.value = 99
        ios._obj.Information = disposition
        return 0

    state.nt.NtCreateFile.side_effect = opened
    with api.child(55, "directory", directory=True, create=True) as made:
        assert made == 99
    with api.child(55, "directory", directory=True) as existing:
        assert existing == 99


def test_native_ingress_wrong_types_and_win32_failures(handles) -> None:
    api, state = handles
    with pytest.raises(PaperShortlistError, match="component type"):
        native.component(None)
    with pytest.raises(PaperShortlistError, match="path type"):
        native.split_absolute(17)
    state.kernel.GetFileInformationByHandleEx.side_effect = None
    state.kernel.GetFileInformationByHandleEx.return_value = 0
    with pytest.raises(PaperShortlistError, match="query handle"):
        api.snapshot(1, directory=False)
    state.kernel.SetFilePointerEx.return_value = 0
    with pytest.raises(PaperShortlistError, match="seek"):
        api.read_bounded(1, 1)
