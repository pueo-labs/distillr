"""Production ACL helper tests; native tests use generated temporary objects only."""

from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from distill.pipeline._paper_shortlist_storage import PaperShortlistError
from distill.pipeline._paper_shortlist_windows_acl import (
    WindowsAclApi,
    assess_private_descriptor,
    make_private_descriptor,
)

_USER = bytes.fromhex("010500000000000515000000010000000200000003000000e9030000")
_SYSTEM = bytes.fromhex("010100000000000512000000")
_EVERYONE = bytes.fromhex("010100000000000100000000")
_FULL = 0x001F01FF


def test_private_descriptor_roundtrip_and_directory_inheritance() -> None:
    for directory in (False, True):
        raw = make_private_descriptor(_USER, directory=directory)
        receipt = assess_private_descriptor(
            raw, expected_owner=_USER, required_access=_FULL, require_protected=True
        )
        assert receipt.protected and receipt.owner_allow_mask == _FULL
        assert receipt.descriptor_sha256 == hashlib.sha256(raw).hexdigest()
        acl_at = struct.unpack_from("<L", raw, 16)[0]
        assert raw[acl_at + 9] == (3 if directory else 0)


def test_descriptor_refuses_untrusted_grant_and_wrong_owner() -> None:
    raw = make_private_descriptor(_USER, directory=False)
    with pytest.raises(PaperShortlistError, match="principal"):
        assess_private_descriptor(
            raw.replace(_SYSTEM, _EVERYONE), expected_owner=_USER, required_access=_FULL
        )
    with pytest.raises(PaperShortlistError, match="owner differs"):
        assess_private_descriptor(raw, expected_owner=_SYSTEM, required_access=_FULL)


def test_descriptor_holds_inherit_only_and_unknown_ace() -> None:
    raw = make_private_descriptor(_USER, directory=True)
    acl_at = struct.unpack_from("<L", raw, 16)[0]
    for offset, value in ((acl_at + 8, 1), (acl_at + 9, 0x80), (acl_at + 9, 0x0B)):
        bad = bytearray(raw)
        bad[offset] = value
        with pytest.raises(PaperShortlistError):
            assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=_FULL)


def test_descriptor_refuses_offsets_null_dacl_truncation_and_unprotected_creation() -> None:
    raw = make_private_descriptor(_USER, directory=False)
    for offset, value in ((4, 16), (8, 20), (16, 0), (16, 20), (16, 0xFFFFFFFC)):
        bad = bytearray(raw)
        struct.pack_into("<L", bad, offset, value)
        with pytest.raises(PaperShortlistError):
            assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=_FULL)
    for length in (0, 19, len(raw) - 1):
        with pytest.raises(PaperShortlistError):
            assess_private_descriptor(raw[:length], expected_owner=_USER, required_access=_FULL)
    bad = bytearray(raw)
    struct.pack_into("<H", bad, 2, 0x8004)
    with pytest.raises(PaperShortlistError, match="not protected"):
        assess_private_descriptor(
            bytes(bad), expected_owner=_USER, required_access=_FULL, require_protected=True
        )


def test_effective_mask_and_acl_reserved_bytes_hold() -> None:
    raw = make_private_descriptor(_USER, directory=False)
    acl_at = struct.unpack_from("<L", raw, 16)[0]
    for mask in (0x10000000, 0x80000000, 0x02000000, 0x01000000, 0x00200000):
        bad = bytearray(raw)
        struct.pack_into("<L", bad, acl_at + 12, _FULL | mask)
        with pytest.raises(PaperShortlistError, match="access mask"):
            assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=_FULL)
    for offset in (acl_at + 1, acl_at + 6, acl_at + 2):
        bad = bytearray(raw)
        bad[offset] ^= 1
        with pytest.raises(PaperShortlistError, match="ACL extent"):
            assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=_FULL)


def test_invalid_native_handle_and_access_hold_before_native_security() -> None:
    api = object.__new__(WindowsAclApi)
    api.current_user = lambda: _USER
    for handle, access in (
        (-1, _FULL),
        (0, _FULL),
        (1 << 80, _FULL),
        (1, -1),
        (1, 0),
        (1, 0x02000000),
    ):
        with pytest.raises(PaperShortlistError):
            api.inspect(handle, expected_owner=_USER, required_access=access)


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("descriptor", ctypes.c_void_p),
        ("inherit", ctypes.c_int),
    ]


def _native_file(path: Path, raw: bytes, *, directory: bool = False) -> tuple[int, Any]:
    """Actual CreateFileW/CreateDirectoryW test fixture with explicit descriptor."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(_SecurityAttributes),
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    create.restype = ctypes.c_void_p
    close = kernel.CloseHandle
    close.argtypes, close.restype = [ctypes.c_void_p], ctypes.c_int
    buffer = ctypes.create_string_buffer(raw)
    attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), ctypes.addressof(buffer), 0)
    if directory:
        mkdir = kernel.CreateDirectoryW
        mkdir.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(_SecurityAttributes)]
        mkdir.restype = ctypes.c_int
        assert mkdir(str(path), ctypes.byref(attrs)), "Native private directory creation failed"
        handle = create(str(path), _FULL, 3, None, 3, 0x02200000, None)
    else:
        handle = create(str(path), _FULL, 3, ctypes.byref(attrs), 1, 0x00200000, None)
    assert handle and handle != ctypes.c_void_p(-1).value, "Native fixture open failed"
    return int(handle), close


def _actual_private_windows_acl_handle_and_untrusted_grant(tmp_path: Path) -> None:
    api = WindowsAclApi()
    owner = api.current_user()
    for directory in (False, True):
        path = tmp_path / ("private-dir" if directory else "private-file")
        raw = make_private_descriptor(owner, directory=directory)
        handle, close = _native_file(path, raw, directory=directory)
        try:
            receipt = api.inspect(
                handle, expected_owner=owner, required_access=_FULL, require_protected=True
            )
            assert receipt.protected and receipt.owner_allow_mask & _FULL == _FULL
        finally:
            assert close(handle)
    raw = bytearray(make_private_descriptor(owner, directory=False))
    acl_at = struct.unpack_from("<L", raw, 16)[0]
    size, count = struct.unpack_from("<HH", raw, acl_at + 2)
    ace = struct.pack("<BBHL", 0, 0, 8 + len(_EVERYONE), _FULL) + _EVERYONE
    struct.pack_into("<HH", raw, acl_at + 2, size + len(ace), count + 1)
    unsafe = bytes(raw) + ace
    handle, close = _native_file(tmp_path / "untrusted-empty-fixture", unsafe)
    try:
        with pytest.raises(PaperShortlistError, match="principal"):
            api.inspect(handle, expected_owner=owner, required_access=_FULL)
    finally:
        assert close(handle)


@pytest.mark.skipif(
    os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"},
    reason="Native x64 Windows private ACL test; other platforms unqualified",
)
def test_actual_private_windows_acl_subprocess(tmp_path: Path) -> None:
    root = tmp_path / "generated-acl"
    root.mkdir()
    system_root = os.environ["SYSTEMROOT"]
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--native-acl", str(root)],
        cwd=root,
        env={
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "TEMP": str(root),
            "TMP": str(root),
            "TMPDIR": str(root),
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0 and result.stdout.strip() == "native-x64-acl-fixture-pass", (
        f"{result.stdout}\n{result.stderr}"
    )


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 3 or sys.argv[1] != "--native-acl":
        raise SystemExit("Native x64 ACL fixture only")
    from distill.pipeline._paper_shortlist_windows_native import WindowsHandles

    # Actual process/OS architecture and ABI qualification, no model or provider.
    WindowsHandles()
    target = Path(sys.argv[2])
    assert target.name == "generated-acl" and target.is_dir() and not target.is_symlink()
    assert not any(target.iterdir())
    _actual_private_windows_acl_handle_and_untrusted_grant(target)
    print("native-x64-acl-fixture-pass")
