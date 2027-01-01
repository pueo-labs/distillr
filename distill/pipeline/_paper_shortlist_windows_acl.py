# pyright: strict
"""Private ACL admission for prospective native Windows shortlist storage.

This module does not enable Windows shortlist storage. The caller must retain
verified directory/file handles and supply READ_CONTROL for inspected objects.
A valid ACL receipt is not a path, file-identity, or atomic publication proof.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from distill.pipeline._paper_shortlist_storage import PaperShortlistError

__all__ = [
    "PrivateAclReceipt",
    "WindowsAclApi",
    "assess_private_descriptor",
    "make_private_descriptor",
]

_FILE_ALL = 0x001F01FF
_SYSTEM = bytes.fromhex("010100000000000512000000")
_ADMINISTRATORS = bytes.fromhex("01020000000000052000000020020000")
_OWNER_DACL_SECURITY_INFORMATION = 0x00000005
_SELF_RELATIVE = 0x8000
_DACL_PRESENT = 0x0004
_DACL_PROTECTED = 0x1000
_MAX_SD = 131072
_MAX_TOKEN = 65536
_TOKEN_QUERY = 0x0008
_READ_CONTROL = 0x00020000


@dataclass(frozen=True)
class PrivateAclReceipt:
    descriptor_sha256: str
    protected: bool
    owner_allow_mask: int


def _fail(reason: str) -> PaperShortlistError:
    return PaperShortlistError(f"Windows shortlist ACL held: {reason}")


def _sid_at(data: bytes, offset: int, limit: int) -> tuple[bytes, int]:
    if offset < 0 or offset + 8 > limit or data[offset] != 1 or data[offset + 1] > 15:
        raise _fail("invalid SID header")
    end = offset + 8 + 4 * data[offset + 1]
    if end > limit:
        raise _fail("truncated SID")
    return data[offset:end], end


def _valid_sid(value: bytes) -> None:
    _, end = _sid_at(value, 0, len(value))
    if end != len(value):
        raise _fail("invalid SID extent")


def _acl_extent(raw: bytes, dacl_at: int) -> tuple[int, int]:
    if dacl_at + 8 > len(raw):
        raise _fail("truncated ACL header")
    acl_revision, sbz1, acl_size, ace_count, sbz2 = struct.unpack_from("<BBHHH", raw, dacl_at)
    acl_end = dacl_at + acl_size
    if (
        acl_revision not in (2, 4)
        or sbz1
        or sbz2
        or acl_size < 8
        or acl_size % 4
        or acl_end > len(raw)
    ):
        raise _fail("invalid ACL extent or revision")
    return acl_end, ace_count


def _descriptor_layout(
    raw: bytes,
    expected_owner: bytes,
    require_protected: bool,
) -> tuple[bool, int, int, int]:
    if not 20 <= len(raw) <= _MAX_SD:
        raise _fail("invalid security descriptor size")
    revision, _, control, owner_at, group_at, sacl_at, dacl_at = struct.unpack_from("<BBHLLLL", raw)
    if revision != 1 or not control & _SELF_RELATIVE or not control & _DACL_PRESENT:
        raise _fail("expected self-relative descriptor with DACL")
    if not owner_at or not dacl_at or sacl_at:
        raise _fail("missing owner/DACL or unexpected SACL")
    protected = bool(control & _DACL_PROTECTED)
    if require_protected and not protected:
        raise _fail("creation DACL is not protected")
    positions = [owner_at, dacl_at] + ([group_at] if group_at else [])
    if any(p < 20 or p % 4 or p >= len(raw) for p in positions):
        raise _fail("invalid descriptor offset")
    owner, owner_end = _sid_at(raw, owner_at, len(raw))
    if owner != expected_owner:
        raise _fail("owner differs from current user")
    extents = [(owner_at, owner_end)]
    if group_at:
        _, group_end = _sid_at(raw, group_at, len(raw))
        extents.append((group_at, group_end))
    acl_end, ace_count = _acl_extent(raw, dacl_at)
    extents.append((dacl_at, acl_end))
    ordered = sorted(extents)
    if any(a[1] > b[0] for a, b in pairwise(ordered)):
        raise _fail("overlapping security descriptor components")
    return protected, dacl_at, acl_end, ace_count


def _owner_allow_mask(
    raw: bytes, expected_owner: bytes, dacl_at: int, acl_end: int, ace_count: int
) -> int:
    cursor = dacl_at + 8
    owner_allow_mask = 0
    trusted = {expected_owner, _SYSTEM, _ADMINISTRATORS}
    for _ in range(ace_count):
        if cursor + 8 > acl_end:
            raise _fail("truncated ACE")
        ace_type, flags, size, mask = struct.unpack_from("<BBHL", raw, cursor)
        end = cursor + size
        if ace_type != 0 or flags & ~0x1F or size < 16 or size % 4 or end > acl_end:
            raise _fail("unsupported ACE type, flags or extent")
        sid, sid_end = _sid_at(raw, cursor + 8, end)
        if sid_end != end:
            raise _fail("ACE extent does not match SID")
        if sid not in trusted:
            raise _fail("DACL contains principal outside private policy")
        # Inherit-only entries must never contribute current-object access.
        if not flags & 0x08:
            if mask & ~_FILE_ALL:
                raise _fail("unsupported effective ACE access mask")
            if sid == expected_owner:
                owner_allow_mask |= mask
        cursor = end
    return owner_allow_mask


def assess_private_descriptor(
    raw: object,
    *,
    expected_owner: object,
    required_access: int,
    require_protected: bool = False,
) -> PrivateAclReceipt:
    """Fail closed on unsupported ACL forms and non-private grants.

    This initial policy trusts only the exact current user, local SYSTEM and
    local Administrators; privileged administrators are not a sandbox threat
    excluded by this policy. Deny, callback, object and unknown ACE forms are
    held instead of attempting to emulate Windows effective-access evaluation.
    """
    if not isinstance(raw, bytes) or not isinstance(expected_owner, bytes):
        raise _fail("invalid descriptor or owner type")
    _valid_sid(expected_owner)
    if (
        type(required_access) is not int
        or not 0 < required_access <= _FILE_ALL
        or required_access & ~_FILE_ALL
    ):
        raise _fail("invalid required access")
    protected, dacl_at, acl_end, ace_count = _descriptor_layout(
        raw, expected_owner, require_protected
    )
    owner_allow_mask = _owner_allow_mask(raw, expected_owner, dacl_at, acl_end, ace_count)
    if owner_allow_mask & required_access != required_access:
        raise _fail("owner does not have required explicit access")
    return PrivateAclReceipt(hashlib.sha256(raw).hexdigest(), protected, owner_allow_mask)


def make_private_descriptor(owner: bytes, *, directory: bool) -> bytes:
    """Produce an explicit protected, self-relative creation descriptor.

    Pass bytes through a live ctypes buffer in OBJECT_ATTRIBUTES before the
    exclusive NtCreateFile call, never apply security via a later path lookup.
    Each newly created handle must also be independently inspected.
    """
    _valid_sid(owner)
    flags = 0x03 if directory else 0
    principals = tuple(dict.fromkeys((owner, _SYSTEM, _ADMINISTRATORS)))
    aces = b"".join(
        struct.pack("<BBHL", 0, flags, 8 + len(sid), _FILE_ALL) + sid for sid in principals
    )
    acl = struct.pack("<BBHHH", 2, 0, 8 + len(aces), len(principals), 0) + aces
    raw = (
        struct.pack(
            "<BBHLLLL",
            1,
            0,
            _SELF_RELATIVE | _DACL_PRESENT | _DACL_PROTECTED,
            20,
            0,
            0,
            20 + len(owner),
        )
        + owner
        + acl
    )
    assess_private_descriptor(
        raw, expected_owner=owner, required_access=_FILE_ALL, require_protected=True
    )
    return raw


class _TokenUser(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attributes", ctypes.c_uint32)]


class WindowsAclApi:
    """Deliberately lazy native ABI; no Windows calls on other platforms."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise _fail("native Windows required")
        loader = ctypes.WinDLL
        self._kernel: Any = loader("kernel32", use_last_error=True)
        self._advapi: Any = loader("advapi32", use_last_error=True)
        self._current_process = self._bind(self._kernel, "GetCurrentProcess", [], ctypes.c_void_p)
        self._current_thread = self._bind(self._kernel, "GetCurrentThread", [], ctypes.c_void_p)
        self._close = self._bind(self._kernel, "CloseHandle", [ctypes.c_void_p], ctypes.c_int)
        self._free = self._bind(self._kernel, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p)
        self._open_thread = self._bind(
            self._advapi,
            "OpenThreadToken",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        )
        self._open_process = self._bind(
            self._advapi,
            "OpenProcessToken",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        )
        self._token_info = self._bind(
            self._advapi,
            "GetTokenInformation",
            [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
            ],
            ctypes.c_int,
        )
        self._security = self._bind(
            self._advapi,
            "GetSecurityInfo",
            [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ],
            ctypes.c_uint32,
        )
        self._valid = self._bind(
            self._advapi, "IsValidSecurityDescriptor", [ctypes.c_void_p], ctypes.c_int
        )
        self._length = self._bind(
            self._advapi, "GetSecurityDescriptorLength", [ctypes.c_void_p], ctypes.c_uint32
        )

    @staticmethod
    def _bind(dll: Any, name: str, args: list[Any], result: Any) -> Any:
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
        return fn

    @staticmethod
    def _last_error() -> int:
        return int(ctypes.get_last_error())

    def _reject_impersonation(self) -> None:
        token = ctypes.c_void_p()
        if self._open_thread(self._current_thread(), _TOKEN_QUERY, 1, ctypes.byref(token)):
            if not self._close(token):
                raise _fail("could not close thread token")
            raise _fail("impersonating thread")
        if self._last_error() != 1008:  # ERROR_NO_TOKEN
            raise _fail("could not establish thread token state")

    def _read_token_user(self, token: ctypes.c_void_p) -> bytes:
        size = ctypes.c_uint32()
        if self._token_info(token, 1, None, 0, ctypes.byref(size)):
            raise _fail("unexpected token size probe")
        if self._last_error() != 122 or not ctypes.sizeof(_TokenUser) <= size.value <= _MAX_TOKEN:
            raise _fail("invalid token user size")
        buffer = ctypes.create_string_buffer(size.value)
        actual = ctypes.c_uint32()
        if not self._token_info(token, 1, buffer, size.value, ctypes.byref(actual)):
            raise _fail("could not read token user")
        if not ctypes.sizeof(_TokenUser) <= actual.value <= size.value:
            raise _fail("invalid token user extent")
        info = _TokenUser.from_buffer(buffer)
        if not info.sid:
            raise _fail("missing token user SID")
        offset = int(info.sid) - ctypes.addressof(buffer)
        if offset < ctypes.sizeof(_TokenUser):
            raise _fail("token user SID outside payload")
        return _sid_at(buffer.raw, offset, actual.value)[0]

    def current_user(self) -> bytes:
        """Read exact process TokenUser, refusing an impersonating thread."""
        self._reject_impersonation()
        token = ctypes.c_void_p()
        if not self._open_process(self._current_process(), _TOKEN_QUERY, ctypes.byref(token)):
            raise _fail("could not open process token")
        try:
            return self._read_token_user(token)
        finally:
            if not self._close(token):
                raise _fail("could not close process token")

    def inspect(
        self,
        handle: int,
        *,
        expected_owner: bytes,
        required_access: int,
        require_protected: bool = False,
    ) -> PrivateAclReceipt:
        """Inspect the actual held handle; caller must request READ_CONTROL."""
        if self.current_user() != expected_owner:
            raise _fail("process user differs from admission")
        if (
            type(required_access) is not int
            or not 0 < required_access <= _FILE_ALL
            or required_access & ~_FILE_ALL
        ):
            raise _fail("invalid required access before READ_CONTROL")
        if (
            type(handle) is not int
            or not 0 < handle < (1 << (8 * ctypes.sizeof(ctypes.c_void_p))) - 1
        ):
            raise _fail("invalid object handle")
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            error = self._security(
                handle,
                1,
                _OWNER_DACL_SECURITY_INFORMATION,
                ctypes.byref(owner),
                None,
                ctypes.byref(dacl),
                None,
                ctypes.byref(descriptor),
            )
            if error or not descriptor.value or not owner.value or not dacl.value:
                raise _fail("could not obtain non-null owner and DACL")
            if not self._valid(descriptor):
                raise _fail("native security descriptor invalid")
            size = int(self._length(descriptor))
            if not 20 <= size <= _MAX_SD:
                raise _fail("native security descriptor size out of bounds")
            raw = ctypes.string_at(descriptor, size)
            _, _, _, owner_at, _, _, dacl_at = struct.unpack_from("<BBHLLLL", raw)
            if (
                owner.value != descriptor.value + owner_at
                or dacl.value != descriptor.value + dacl_at
            ):
                raise _fail("native security descriptor pointer/offset mismatch")
            return assess_private_descriptor(
                raw,
                expected_owner=expected_owner,
                required_access=required_access | _READ_CONTROL,
                require_protected=require_protected,
            )
        finally:
            if descriptor.value and self._free(descriptor):
                raise _fail("could not free security descriptor")
