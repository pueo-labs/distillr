"""Shared helper for legacy-shape assertions over typed MCP tool results."""

from __future__ import annotations

from typing import Any

from distill.mcp.results import MCPToolEnvelope

_VALID_OUTCOMES = frozenset({"ok", "empty", "refused", "degraded", "error"})


def unwrap_result(result: MCPToolEnvelope) -> dict[str, Any]:
    """Flatten a typed ``MCPToolEnvelope`` into a dict while validating invariants."""
    assert isinstance(result, MCPToolEnvelope)
    assert result.outcome in _VALID_OUTCOMES
    assert isinstance(result.reason, str) and result.reason

    raw = result.model_dump(by_alias=True, exclude_none=True)
    flat: dict[str, Any] = {
        "outcome": result.outcome,
        "reason": result.reason,
        "status": result.reason,
        "retryable": result.retryable,
        "requires_approval": result.requires_approval,
    }
    if result.error is not None:
        flat["error"] = result.error
    if result.message is not None:
        flat["message"] = result.message

    refusal = raw.get("refusal")
    if isinstance(refusal, dict):
        flat["refusal"] = refusal
        for key, value in refusal.items():
            if key == "details" and isinstance(value, dict):
                flat.update(value)
            else:
                flat[key] = value

    data = raw.get("data")
    if isinstance(data, dict):
        flat.update(data)
    return flat
