# pyright: strict
"""Low-level held Windows shortlist backend ABI; not selected by the CLI."""

from __future__ import annotations

import contextlib
import ctypes as C
import os
import re
import time
from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_acl import WindowsAclApi, make_private_descriptor

__all__ = [
    "DELETE",
    "READ_DATA",
    "SHARE_DELETE",
    "SHARE_READ",
    "SHARE_WRITE",
    "WRITE_DATA",
    "FileIdentity",
    "FileSnapshot",
    "WindowsHandles",
    "component",
    "split_absolute",
]

U8, U16, U32, U64, I64, P = C.c_ubyte, C.c_uint16, C.c_uint32, C.c_uint64, C.c_int64, C.c_void_p
READ_DATA, WRITE_DATA = 1, 2
DELETE, READ_CONTROL, SYNCHRONIZE, READ_ATTRIBUTES, TRAVERSE = (
    0x10000,
    0x20000,
    0x100000,
    0x80,
    0x20,
)
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
_FILE_OPEN, _FILE_CREATE = 1, 2
_DIRECTORY, _SYNC, _NON_DIRECTORY, _OPEN_REPARSE = 1, 0x20, 0x40, 0x200000
_CASE_INSENSITIVE, _DONT_REPARSE = 0x40, 0x1000
_MAX_BYTES = 8_000_000


class _UnicodeString(C.Structure):
    _fields_ = [("Length", U16), ("MaximumLength", U16), ("Buffer", P)]


class _ObjectAttributes(C.Structure):
    _fields_ = [
        ("Length", U32),
        ("RootDirectory", P),
        ("ObjectName", C.POINTER(_UnicodeString)),
        ("Attributes", U32),
        ("SecurityDescriptor", P),
        ("SecurityQualityOfService", P),
    ]


class _IoStatus(C.Structure):
    _fields_ = [("StatusOrPointer", P), ("Information", C.c_size_t)]


class _FileId(C.Structure):
    _fields_ = [("VolumeSerialNumber", U64), ("FileId", U8 * 16)]


class _FileBasic(C.Structure):
    _fields_ = [
        ("CreationTime", I64),
        ("LastAccessTime", I64),
        ("LastWriteTime", I64),
        ("ChangeTime", I64),
        ("FileAttributes", U32),
    ]


class _FileStandard(C.Structure):
    _fields_ = [
        ("AllocationSize", I64),
        ("EndOfFile", I64),
        ("NumberOfLinks", U32),
        ("DeletePending", U8),
        ("Directory", U8),
    ]


class _AttributeTag(C.Structure):
    _fields_ = [("FileAttributes", U32), ("ReparseTag", U32)]


class _RenameInfo(C.Structure):
    _fields_ = [
        ("ReplaceIfExists", U8),
        ("RootDirectory", P),
        ("FileNameLength", U32),
        ("FileName", U16 * 1),
    ]


class _DispositionInfo(C.Structure):
    _fields_ = [("DeleteFile", U8)]


class _Overlapped(C.Structure):
    _fields_ = [
        ("Internal", C.c_size_t),
        ("InternalHigh", C.c_size_t),
        ("Offset", U32),
        ("OffsetHigh", U32),
        ("hEvent", P),
    ]


@dataclass(frozen=True)
class FileIdentity:
    volume: int
    file_id: bytes


@dataclass(frozen=True)
class FileSnapshot:
    identity: FileIdentity
    size: int
    write_time: int
    change_time: int
    links: int
    attributes: int


def _hold(reason: str) -> PaperShortlistError:
    return PaperShortlistError(f"Windows shortlist storage held: {reason}")


def component(name: object) -> str:
    if not isinstance(name, str):
        raise _hold("invalid component type")
    try:
        size = len(name.encode("utf-16-le"))
    except UnicodeError as exc:
        raise _hold("invalid Unicode component") from exc
    if not name or size > 510 or name in {".", ".."} or name[-1] in {".", " "}:
        raise _hold("invalid component")
    if any(ord(c) < 32 or c in '\\/:*?"<>|' for c in name) or "~" in name:
        raise _hold("unsafe component")
    stem = name.split(".", 1)[0].rstrip(" ").upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} or re.fullmatch(
        r"(COM|LPT)[1-9¹²³]", stem
    ):
        raise _hold("reserved component")
    return name


def split_absolute(raw: object) -> tuple[str, tuple[str, ...]]:
    if not isinstance(raw, str):
        raise _hold("invalid path type")
    # Reject raw traversal before pathlib can normalize '.' or separators.
    if not re.fullmatch(r"[A-Za-z]:\\[^\\/]+(?:\\[^\\/]+)*", raw):
        raise _hold("require canonical local drive-absolute path")
    return raw[:3].upper(), tuple(component(part) for part in raw[3:].split("\\"))


class WindowsHandles:
    """Native x64 local NTFS handles, private ACL, exact raw byte operations."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise _hold("native Windows required")
        if (
            C.sizeof(P),
            C.sizeof(_UnicodeString),
            _UnicodeString.Buffer.offset,
            C.sizeof(_ObjectAttributes),
            _ObjectAttributes.RootDirectory.offset,
            C.sizeof(_IoStatus),
            _IoStatus.Information.offset,
            C.sizeof(_RenameInfo),
            _RenameInfo.FileName.offset,
            C.sizeof(_FileId),
            C.sizeof(_FileBasic),
            C.sizeof(_FileStandard),
            C.sizeof(_Overlapped),
        ) != (8, 16, 8, 48, 8, 16, 8, 24, 20, 24, 40, 24, 32):
            raise _hold("unqualified native ABI")
        loader = C.WinDLL
        k: Any = loader("kernel32", use_last_error=True)
        n: Any = loader("ntdll")
        bind = self._bind
        self._close = bind(k, "CloseHandle", [P], C.c_int)
        self._create = bind(k, "CreateFileW", [C.c_wchar_p, U32, U32, P, U32, U32, P], P)
        self._nt_create = bind(
            n,
            "NtCreateFile",
            [
                C.POINTER(P),
                U32,
                C.POINTER(_ObjectAttributes),
                C.POINTER(_IoStatus),
                P,
                U32,
                U32,
                U32,
                U32,
                P,
                U32,
            ],
            C.c_int32,
        )
        self._set = bind(
            n, "NtSetInformationFile", [P, C.POINTER(_IoStatus), P, U32, U32], C.c_int32
        )
        self._type = bind(k, "GetFileType", [P], U32)
        self._query = bind(k, "GetFileInformationByHandleEx", [P, C.c_int, P, U32], C.c_int)
        self._drive = bind(k, "GetDriveTypeW", [C.c_wchar_p], U32)
        self._volume = bind(
            k, "GetVolumeNameForVolumeMountPointW", [C.c_wchar_p, C.c_wchar_p, U32], C.c_int
        )
        self._volume_info = bind(
            k,
            "GetVolumeInformationByHandleW",
            [
                P,
                P,
                U32,
                P,
                P,
                P,
                C.c_wchar_p,
                U32,
            ],
            C.c_int,
        )
        self._read = bind(k, "ReadFile", [P, P, U32, C.POINTER(U32), P], C.c_int)
        self._write = bind(k, "WriteFile", [P, P, U32, C.POINTER(U32), P], C.c_int)
        self._flush = bind(k, "FlushFileBuffers", [P], C.c_int)
        self._seek = bind(k, "SetFilePointerEx", [P, I64, P, U32], C.c_int)
        self._lock = bind(k, "LockFileEx", [P, U32, U32, U32, U32, C.POINTER(_Overlapped)], C.c_int)
        self._unlock = bind(k, "UnlockFileEx", [P, U32, U32, U32, C.POINTER(_Overlapped)], C.c_int)
        current = bind(k, "GetCurrentProcess", [], P)
        arch = bind(k, "IsWow64Process2", [P, C.POINTER(U16), C.POINTER(U16)], C.c_int)
        process, machine = U16(), U16()
        if (
            not arch(current(), C.byref(process), C.byref(machine))
            or process.value
            or machine.value != 0x8664
        ):
            raise _hold("only native x64 Windows is pending qualification")
        self.acl = WindowsAclApi()
        self.owner = self.acl.current_user()

    @staticmethod
    def _bind(dll: Any, name: str, args: list[Any], result: Any) -> Any:
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
        return fn

    @staticmethod
    def _error() -> int:
        return int(C.get_last_error())

    def _check(self, ok: object, stage: str) -> None:
        if not ok:
            raise _hold(f"{stage} (Win32 {self._error()})")

    @staticmethod
    def _ntcheck(status: int, stage: str) -> None:
        if status == 0:
            return
        code = status & 0xFFFFFFFF
        if code == 0xC0000034:
            raise FileNotFoundError(stage)
        if code == 0xC0000035:
            raise FileExistsError(stage)
        raise _hold(f"{stage} (NTSTATUS {code:08x})")

    @contextlib.contextmanager
    def owned(self, handle: int) -> Generator[int, None, None]:
        if not handle or handle == P(-1).value:
            raise _hold("invalid native handle")
        try:
            yield handle
        finally:
            self._check(self._close(handle), "close handle")

    def private(self, handle: int, access: int, *, created: bool = False) -> None:
        self.acl.inspect(
            handle,
            expected_owner=self.owner,
            required_access=access | READ_ATTRIBUTES | READ_CONTROL,
            require_protected=created,
        )

    def _info(self, handle: int, kind: int, value: Any) -> Any:
        self._check(self._query(handle, kind, C.byref(value), C.sizeof(value)), "query handle")
        return value

    def snapshot(self, handle: int, *, directory: bool, volume: int | None = None) -> FileSnapshot:
        if self._type(handle) != 1:
            raise _hold("require disk handle")
        tag: Any = self._info(handle, 9, _AttributeTag())
        ident: Any = self._info(handle, 18, _FileId())
        basic: Any = self._info(handle, 0, _FileBasic())
        std: Any = self._info(handle, 1, _FileStandard())
        if tag.FileAttributes & 0x440 or tag.ReparseTag:
            raise _hold("reparse or device handle")
        if bool(tag.FileAttributes & 0x10) != directory or bool(std.Directory) != directory:
            raise _hold("unexpected object kind")
        if std.DeletePending or std.EndOfFile < 0 or (not directory and std.NumberOfLinks != 1):
            raise _hold("unsafe file links/delete/size")
        identity = FileIdentity(int(ident.VolumeSerialNumber), bytes(ident.FileId))
        if volume is not None and identity.volume != volume:
            raise _hold("cross-volume object")
        return FileSnapshot(
            identity,
            int(std.EndOfFile),
            int(basic.LastWriteTime),
            int(basic.ChangeTime),
            int(std.NumberOfLinks),
            int(tag.FileAttributes),
        )

    @contextlib.contextmanager
    def volume_root(self, root: str) -> Generator[tuple[int, FileIdentity], None, None]:
        if self._drive(root) != 3:
            raise _hold("not fixed local drive")
        guid = C.create_unicode_buffer(64)
        self._check(self._volume(root, guid, len(guid)), "resolve volume root")
        if not re.fullmatch(r"\\\\\?\\Volume\{[0-9A-Fa-f-]{36}\}\\", guid.value):
            raise _hold("invalid volume identity")
        args = (
            READ_DATA | TRAVERSE | READ_ATTRIBUTES | SYNCHRONIZE,
            SHARE_READ | SHARE_WRITE,
            None,
            3,
            0x02200000,
            None,
        )
        with (
            self.owned(self._create(root, *args)) as drive,
            self.owned(self._create(guid.value, *args)) as exact,
        ):
            a = self.snapshot(drive, directory=True).identity
            b = self.snapshot(exact, directory=True).identity
            if a != b:
                raise _hold("drive mapping changed")
            fs = C.create_unicode_buffer(32)
            self._check(
                self._volume_info(exact, None, 0, None, None, None, fs, len(fs)),
                "volume filesystem",
            )
            if fs.value != "NTFS":
                raise _hold("only local NTFS is pending qualification")
            yield exact, b

    @contextlib.contextmanager
    def child(
        self,
        parent: int,
        name: str,
        *,
        directory: bool,
        access: int = READ_DATA,
        share: int = SHARE_READ,
        create: bool = False,
        private: bool = True,
    ) -> Generator[int, None, None]:
        text = component(name).encode("utf-16-le")
        name_buffer = C.create_string_buffer(text + b"\0\0")
        us = _UnicodeString(len(text), len(text) + 2, C.cast(name_buffer, P))
        if create and not private:
            raise _hold("all creation requires private descriptor")
        sd = (
            C.create_string_buffer(make_private_descriptor(self.owner, directory=directory))
            if create
            else None
        )
        if private and self.acl.current_user() != self.owner:
            raise _hold("current user changed")
        attrs = _ObjectAttributes(
            C.sizeof(_ObjectAttributes),
            parent,
            C.pointer(us),
            _CASE_INSENSITIVE | _DONT_REPARSE,
            C.addressof(sd) if sd is not None else None,
            None,
        )
        out, ios = P(), _IoStatus()
        desired = access | SYNCHRONIZE | READ_ATTRIBUTES | (TRAVERSE if directory else 0)
        if private:
            desired |= READ_CONTROL
        self._ntcheck(
            self._nt_create(
                C.byref(out),
                desired,
                C.byref(attrs),
                C.byref(ios),
                None,
                0,
                share,
                _FILE_CREATE if create else _FILE_OPEN,
                _SYNC | _OPEN_REPARSE | (_DIRECTORY if directory else _NON_DIRECTORY),
                None,
                0,
            ),
            "relative child open",
        )
        if not out.value:
            raise _hold("missing native child handle")
        with self.owned(out.value) as handle:
            if create and ios.Information != 2:  # FILE_CREATED
                raise _hold("exclusive create did not create")
            self.snapshot(handle, directory=directory)
            if private:
                self.private(handle, desired, created=create)
            yield handle

    def seek(self, handle: int, offset: int, origin: int) -> None:
        self._check(self._seek(handle, offset, None, origin), "seek")

    def read_bounded(self, handle: int, cap: int) -> bytes:
        if not 0 <= cap <= _MAX_BYTES:
            raise _hold("invalid read cap")
        self.seek(handle, 0, 0)
        raw = bytearray()
        while len(raw) <= cap:
            n = min(65536, cap + 1 - len(raw))
            buf, got = C.create_string_buffer(n), U32()
            self._check(self._read(handle, buf, n, C.byref(got), None), "read")
            if got.value > n:
                raise _hold("invalid native read count")
            if not got.value:
                return bytes(raw)
            raw.extend(buf.raw[: got.value])
        raise _hold("file exceeds cap")

    def read_exact_at(self, handle: int, offset: int, size: int) -> bytes:
        if offset < 0 or not 0 < size <= _MAX_BYTES:
            raise _hold("invalid read extent")
        self.seek(handle, offset, 0)
        raw = bytearray()
        while len(raw) < size:
            count = min(65536, size - len(raw))
            buf, got = C.create_string_buffer(count), U32()
            self._check(self._read(handle, buf, count, C.byref(got), None), "read extent")
            if not 0 < got.value <= count:
                raise _hold("short or invalid extent read")
            raw.extend(buf.raw[: got.value])
        return bytes(raw)

    def read_tail(self, handle: int) -> bytes:
        self.seek(handle, -1, 2)
        buf, got = C.create_string_buffer(1), U32()
        self._check(self._read(handle, buf, 1, C.byref(got), None), "read ledger tail")
        if got.value != 1:
            raise _hold("ledger tail missing")
        return buf.raw

    def write_all(self, handle: int, raw: bytes) -> None:
        if not 0 < len(raw) <= _MAX_BYTES:
            raise _hold("invalid write size")
        for offset in range(0, len(raw), 65536):
            part = raw[offset : offset + 65536]
            buf, wrote = C.create_string_buffer(part), U32()
            self._check(self._write(handle, buf, len(part), C.byref(wrote), None), "write")
            if wrote.value != len(part):
                raise _hold("partial native write")
        self._check(self._flush(handle), "flush file buffers")

    def rename(self, handle: int, parent: int, name: str, *, replace: bool) -> None:
        raw = component(name).encode("utf-16-le")
        # FILE_RENAME_INFORMATION requires the structure size plus name bytes;
        # leave trailing alignment padding after writing at FileName.offset.
        size = C.sizeof(_RenameInfo) + len(raw)
        buf = C.create_string_buffer(size)
        info = _RenameInfo.from_buffer(buf)
        info.ReplaceIfExists, info.RootDirectory, info.FileNameLength = (
            int(replace),
            parent,
            len(raw),
        )
        C.memmove(C.addressof(buf) + _RenameInfo.FileName.offset, raw, len(raw))
        ios = _IoStatus()
        self._ntcheck(self._set(handle, C.byref(ios), buf, size, 10), "relative handle rename")

    def dispose_owned(self, handle: int) -> None:
        ios, info = _IoStatus(), _DispositionInfo(1)
        self._ntcheck(
            self._set(handle, C.byref(ios), C.byref(info), C.sizeof(info), 13),
            "owned temp disposition",
        )

    @contextlib.contextmanager
    def lock_zero(self, handle: int, timeout: float = 30.0) -> Generator[None, None, None]:
        overlap = _Overlapped()
        deadline = time.monotonic() + timeout
        while not self._lock(handle, 3, 0, 1, 0, C.byref(overlap)):
            if self._error() != 33:
                raise _hold("byte-zero lock unavailable")
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for preview cost ledger")
            time.sleep(0.05)
        try:
            yield
        finally:
            self._check(self._unlock(handle, 0, 1, 0, C.byref(overlap)), "unlock byte zero")
