"""Surface contested concepts for ``distill health`` and ``distill audit``.

A concept is flagged ``contested`` when both credal upper bounds are positive
(``helpful_evidence.upper > 0 and harmful_evidence.upper > 0``). That includes
both confirmed disagreement (both lower bounds >= 1) and possible disagreement
arising from neutral/ambiguous mentions. This module reads ``concepts.jsonl``
and ``entities.jsonl`` and preserves both lower and upper bounds so downstream
surfaces can separate confirmed disagreement from neutral-only ambiguity.
"""

# pyright: strict

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

from distill.concepts.exports import concepts_jsonl_path, entities_jsonl_path

__all__ = ["ContestedConcept", "find_contested", "format_contested_health_line"]


@dataclass(frozen=True, slots=True)
class ContestedConcept:
    """View of a contested concept carrying both credal bounds for health and audit."""

    name: str
    slug: str
    kind: str
    topic: str
    source_count: int
    helpful_count: int
    harmful_count: int
    helpful_lower: int = 0
    harmful_lower: int = 0
    neutral_count: int = 0

    @property
    def is_entity(self) -> bool:
        return self.kind in {"person", "organization", "vendor"}

    @property
    def confirmed_disagreement(self) -> bool:
        """True when at least one source is explicitly helpful and one explicitly harmful."""
        return self.helpful_lower >= 1 and self.harmful_lower >= 1

    def format_bounds(self) -> str:
        """Format credal bounds honestly, naming neutral ambiguity when present."""
        if self.helpful_lower == self.helpful_count and self.harmful_lower == self.harmful_count:
            return f"{self.helpful_count} helpful / {self.harmful_count} harmful"
        return (
            f"helpful {self.helpful_lower}..{self.helpful_count}, "
            f"harmful {self.harmful_lower}..{self.harmful_count} "
            f"({self.neutral_count} neutral)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "slug": self.slug,
            "kind": self.kind,
            "topic": self.topic,
            "source_count": self.source_count,
            "helpful_count": self.helpful_count,
            "harmful_count": self.harmful_count,
            "helpful_lower": self.helpful_lower,
            "harmful_lower": self.harmful_lower,
            "neutral_count": self.neutral_count,
            "confirmed_disagreement": self.confirmed_disagreement,
            "is_entity": self.is_entity,
        }


class _ContestedSummary(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def is_entity(self) -> bool: ...
    @property
    def source_count(self) -> int: ...
    @property
    def helpful_count(self) -> int: ...
    @property
    def harmful_count(self) -> int: ...


def format_contested_health_line(concept: _ContestedSummary) -> str:
    """Format one contested concept line for ``distill health`` console output."""
    label = "entity" if concept.is_entity else "concept"
    helpful_lo = int(getattr(concept, "helpful_lower", concept.helpful_count))
    harmful_lo = int(getattr(concept, "harmful_lower", concept.harmful_count))
    confirmed = bool(
        getattr(concept, "confirmed_disagreement", helpful_lo >= 1 and harmful_lo >= 1)
    )
    format_bounds = getattr(concept, "format_bounds", None)
    bounds_text = (
        str(format_bounds())
        if callable(format_bounds)
        else f"{concept.helpful_count} helpful / {concept.harmful_count} harmful"
    )
    status = "confirmed disagreement" if confirmed else "possible disagreement"
    return (
        f"{concept.name} ({label}, {bounds_text} across {concept.source_count} sources; {status})"
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return []
    rows: list[dict[str, Any]] = []
    from distill.parsing import strict_json_loads

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = strict_json_loads(line)
        except (RecursionError, ValueError):
            continue
        # Keep only object rows. A hand-edited or corrupted export line that is
        # valid JSON but a list/scalar (``[]``, ``true``) would otherwise crash
        # find_contested's ``r.get(...)`` with AttributeError.
        if isinstance(obj, dict):
            rows.append(cast("dict[str, Any]", obj))
    return rows


def _extract_bounds(row: dict[str, Any], interval_key: str, scalar_key: str) -> tuple[int, int]:
    """Return ``(lower, upper)`` from an interval array or legacy scalar count."""
    upper = _as_int(row.get(scalar_key))
    raw_interval = row.get(interval_key)
    if isinstance(raw_interval, list):
        items = cast("list[object]", raw_interval)
        if len(items) == 2:
            lower = _as_int(items[0])
            hi = _as_int(items[1])
            return max(0, min(lower, hi)), max(0, hi)
    return max(0, upper), max(0, upper)


def find_contested(topic_dir: Path) -> list[ContestedConcept]:
    """Return every contested concept and entity for the topic.

    Includes concepts where both credal upper bounds are positive (confirmed
    disagreement and neutral/ambiguous mentions). Sort order: source_count
    descending, then alphabetically by slug for ties.
    """
    rows = _read_jsonl(concepts_jsonl_path(topic_dir)) + _read_jsonl(entities_jsonl_path(topic_dir))
    contested = [r for r in rows if r.get("contested")]
    # Sort defensively: a malformed row with a non-numeric ``source_count`` must
    # not raise a TypeError from the unary-negate sort key.
    contested.sort(key=lambda r: (-_as_int(r.get("source_count")), str(r.get("slug", ""))))
    results: list[ContestedConcept] = []
    for r in contested:
        helpful_lower, helpful_upper = _extract_bounds(r, "helpful_evidence", "helpful_count")
        harmful_lower, harmful_upper = _extract_bounds(r, "harmful_evidence", "harmful_count")
        neutral_count = max(0, helpful_upper - helpful_lower, harmful_upper - harmful_lower)
        results.append(
            ContestedConcept(
                name=str(r.get("name", "")),
                slug=str(r.get("slug", "")),
                kind=str(r.get("kind", "")),
                topic=str(r.get("topic", "")),
                source_count=_as_int(r.get("source_count")),
                helpful_count=helpful_upper,
                harmful_count=harmful_upper,
                helpful_lower=helpful_lower,
                harmful_lower=harmful_lower,
                neutral_count=neutral_count,
            )
        )
    return results


def _as_int(value: object) -> int:
    """Coerce a JSONL scalar to int, defaulting to 0 on anything non-numeric."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return 0
        try:
            return int(value)
        except OverflowError:
            return 0
    return 0
