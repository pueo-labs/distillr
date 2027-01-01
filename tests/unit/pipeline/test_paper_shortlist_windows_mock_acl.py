"""Generated security descriptor and token API doubles, not native ACL evidence."""

from __future__ import annotations

import ctypes
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from distill.pipeline import _paper_shortlist_windows_acl as acl
from distill.pipeline._paper_shortlist_storage import PaperShortlistError

_USER = bytes.fromhex("010500000000000515000000010000000200000003000000e9030000")


@pytest.fixture
def api_state(monkeypatch: pytest.MonkeyPatch) -> tuple[acl.WindowsAclApi, SimpleNamespace]:
    kernel, adv = Mock(), Mock()
    state = SimpleNamespace(kernel=kernel, adv=adv, error=1008)
    monkeypatch.setattr(acl, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(
        acl.ctypes,
        "WinDLL",
        lambda name, **_kw: kernel if name == "kernel32" else adv,
        raising=False,
    )
    monkeypatch.setattr(acl.ctypes, "get_last_error", lambda: state.error, raising=False)
    api = acl.WindowsAclApi()
    kernel.GetCurrentProcess.return_value = 1
    kernel.GetCurrentThread.return_value = 2
    kernel.CloseHandle.return_value = 1
    kernel.LocalFree.return_value = None
    adv.OpenThreadToken.return_value = 0

    def open_process(_process, _access, out):
        out._obj.value = 505
        return 1

    adv.OpenProcessToken.side_effect = open_process
    state.token_size = ctypes.sizeof(acl._TokenUser) + len(_USER)
    state.token_actual = state.token_size
    state.token_sid_mode = "valid"

    def token_info(_token, kind, buffer, capacity, size):
        assert kind == 1
        if buffer is None:
            size._obj.value = state.token_size
            state.error = 122
            return 0
        size._obj.value = state.token_actual
        user = acl._TokenUser.from_buffer(buffer)
        offset = ctypes.sizeof(acl._TokenUser)
        if state.token_sid_mode == "valid":
            user.sid = ctypes.addressof(buffer) + offset
            ctypes.memmove(user.sid, _USER, len(_USER))
        elif state.token_sid_mode == "outside":
            user.sid = ctypes.addressof(buffer) - 8
        else:
            user.sid = None
        return 1

    adv.GetTokenInformation.side_effect = token_info
    return api, state


def test_token_api_reads_owned_process_sid_and_closes(api_state) -> None:
    api, state = api_state
    assert api.current_user() == _USER
    state.kernel.CloseHandle.assert_called_once()
    assert state.adv.OpenProcessToken.call_args.args[1] == 8
    assert state.adv.GetTokenInformation.call_count == 2


def test_token_api_impersonation_and_unknown_thread_fail_closed(api_state) -> None:
    api, state = api_state
    state.adv.OpenThreadToken.return_value = 1
    with pytest.raises(PaperShortlistError, match="impersonating"):
        api.current_user()
    state.adv.OpenProcessToken.assert_not_called()
    state.kernel.CloseHandle.return_value = 0
    with pytest.raises(PaperShortlistError, match="close thread"):
        api.current_user()
    state.adv.OpenThreadToken.return_value = 0
    state.error = 5
    with pytest.raises(PaperShortlistError, match="thread token state"):
        api.current_user()
    state.error = 1008
    state.adv.OpenProcessToken.side_effect = None
    state.adv.OpenProcessToken.return_value = 0
    with pytest.raises(PaperShortlistError, match="open process token"):
        api.current_user()


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("token_size", 0, "token user size"),
        ("token_size", 65537, "token user size"),
        ("token_actual", 0, "token user extent"),
        ("token_actual", 65537, "token user extent"),
        ("token_sid_mode", "missing", "missing token user SID"),
        ("token_sid_mode", "outside", "outside payload"),
    ],
)
def test_token_api_malformed_native_response_closes(api_state, field, value, reason) -> None:
    api, state = api_state
    setattr(state, field, value)
    with pytest.raises(PaperShortlistError, match=reason):
        api.current_user()
    state.kernel.CloseHandle.assert_called_once()


def test_token_api_probe_and_read_errors_close_token(api_state) -> None:
    api, state = api_state
    state.adv.GetTokenInformation.side_effect = None
    state.adv.GetTokenInformation.return_value = 1
    with pytest.raises(PaperShortlistError, match="unexpected token size"):
        api.current_user()

    def probe_then_failure(_token, _kind, buffer, _size, out):
        if buffer is None:
            out._obj.value = state.token_size
            state.error = 122
        return 0

    state.error = 1008
    state.adv.GetTokenInformation.side_effect = probe_then_failure
    with pytest.raises(PaperShortlistError, match="could not read token"):
        api.current_user()
    state.error = 1008
    state.kernel.CloseHandle.return_value = 0
    with pytest.raises(PaperShortlistError, match="close process token"):
        api.current_user()


def _security_response(
    state: SimpleNamespace, *, raw: bytes, pointer_delta: int = 0, valid: int = 1
) -> None:
    state.sd = ctypes.create_string_buffer(raw)
    owner_at, dacl_at = struct.unpack_from("<L", raw, 4)[0], struct.unpack_from("<L", raw, 16)[0]

    def security(_handle, _kind, flags, owner, _group, dacl, _sacl, descriptor):
        assert flags == 5
        base = ctypes.addressof(state.sd)
        owner._obj.value = base + owner_at + pointer_delta
        dacl._obj.value = base + dacl_at
        descriptor._obj.value = base
        return 0

    state.adv.GetSecurityInfo.side_effect = security
    state.adv.IsValidSecurityDescriptor.return_value = valid
    state.adv.GetSecurityDescriptorLength.return_value = len(raw)


def test_acl_handle_inspection_validates_pointer_and_frees(api_state) -> None:
    api, state = api_state
    api.current_user = lambda: _USER
    raw = acl.make_private_descriptor(_USER, directory=False)
    _security_response(state, raw=raw)
    receipt = api.inspect(12, expected_owner=_USER, required_access=1, require_protected=True)
    assert receipt.protected
    state.kernel.LocalFree.assert_called_once()
    _security_response(state, raw=raw, pointer_delta=4)
    with pytest.raises(PaperShortlistError, match="pointer/offset mismatch"):
        api.inspect(12, expected_owner=_USER, required_access=1)
    assert state.kernel.LocalFree.call_count == 2
    _security_response(state, raw=raw, valid=0)
    with pytest.raises(PaperShortlistError, match="native security descriptor invalid"):
        api.inspect(12, expected_owner=_USER, required_access=1)
    _security_response(state, raw=raw)
    state.adv.GetSecurityDescriptorLength.return_value = 131073
    with pytest.raises(PaperShortlistError, match="size out of bounds"):
        api.inspect(12, expected_owner=_USER, required_access=1)
    _security_response(state, raw=raw)
    state.kernel.LocalFree.return_value = 1
    with pytest.raises(PaperShortlistError, match="free security descriptor"):
        api.inspect(12, expected_owner=_USER, required_access=1)


def test_acl_handle_inspection_rejects_user_change_and_missing_descriptor(api_state) -> None:
    api, state = api_state
    api.current_user = lambda: b"other"
    with pytest.raises(PaperShortlistError, match="user differs"):
        api.inspect(1, expected_owner=_USER, required_access=1)
    api.current_user = lambda: _USER
    state.adv.GetSecurityInfo.return_value = 5
    with pytest.raises(PaperShortlistError, match="non-null"):
        api.inspect(1, expected_owner=_USER, required_access=1)
    state.kernel.LocalFree.assert_not_called()


def test_descriptor_structural_invalid_extents_fail_closed() -> None:
    raw = acl.make_private_descriptor(_USER, directory=False)
    dacl = struct.unpack_from("<L", raw, 16)[0]
    cases: list[tuple[bytes, str]] = []
    bad = bytearray(raw)
    bad[0] = 2
    cases.append((bytes(bad), "self-relative"))
    bad = bytearray(raw)
    struct.pack_into("<L", bad, 12, 20)
    cases.append((bytes(bad), "unexpected SACL"))
    bad = bytearray(raw)
    struct.pack_into("<L", bad, 8, 20)
    cases.append((bytes(bad), "overlapping"))
    bad = bytearray(raw)
    bad[20] = 2
    cases.append((bytes(bad), "SID header"))
    bad = bytearray(raw)
    bad[21] = 16
    cases.append((bytes(bad), "SID header"))
    bad = bytearray(raw)
    struct.pack_into("<L", bad, 16, len(raw) - 4)
    cases.append((bytes(bad), "truncated ACL header"))
    bad = bytearray(raw)
    struct.pack_into("<H", bad, dacl + 4, 65535)
    cases.append((bytes(bad), "truncated ACE"))
    bad = bytearray(raw)
    struct.pack_into("<H", bad, dacl + 10, 16)
    cases.append((bytes(bad), "truncated SID"))
    bad = bytearray(raw)
    struct.pack_into("<H", bad, dacl + 10, 8 + len(_USER) + 4)
    cases.append((bytes(bad), "ACE extent does not match"))
    for candidate, reason in cases:
        with pytest.raises(PaperShortlistError, match=reason):
            acl.assess_private_descriptor(candidate, expected_owner=_USER, required_access=1)


def test_acl_wrong_type_null_dacl_invalid_request_and_short_owner() -> None:
    raw = acl.make_private_descriptor(_USER, directory=False)
    for value, owner, access, match in (
        ("wrong", _USER, 1, "descriptor or owner type"),
        (raw, None, 1, "descriptor or owner type"),
        (raw, _USER, True, "required access"),
        (raw, _USER, -1, "required access"),
        (raw, _USER[:4], 1, "SID header"),
    ):
        with pytest.raises(PaperShortlistError, match=match):
            acl.assess_private_descriptor(value, expected_owner=owner, required_access=access)
    bad = bytearray(raw)
    struct.pack_into("<H", bad, 2, 0x8000)
    with pytest.raises(PaperShortlistError, match="self-relative"):
        acl.assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=1)
    bad = bytearray(raw)
    struct.pack_into("<L", bad, 16, 0)
    with pytest.raises(PaperShortlistError, match="missing owner/DACL"):
        acl.assess_private_descriptor(bytes(bad), expected_owner=_USER, required_access=1)


def test_native_descriptor_with_null_dacl_pointer_frees_returned_buffer(api_state) -> None:
    api, state = api_state
    api.current_user = lambda: _USER
    raw = acl.make_private_descriptor(_USER, directory=False)
    _security_response(state, raw=raw)
    prior = state.adv.GetSecurityInfo.side_effect

    def null_acl(*args):
        assert prior(*args) == 0
        args[5]._obj.value = None
        return 0

    state.adv.GetSecurityInfo.side_effect = null_acl
    with pytest.raises(PaperShortlistError, match="non-null"):
        api.inspect(12, expected_owner=_USER, required_access=1)
    state.kernel.LocalFree.assert_called_once()
