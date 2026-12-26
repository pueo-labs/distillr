"""Offline order sensitivity controls for #177. No inference or model grading."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import permutations

Order = tuple[str, ...]
QUESTION = "Should all night stops adopt timed transfers?"
LIMIT = "winter#ice"
PILOT = "pilot#count"
CONFLICT = "east#count"
BASELINE = {
    PILOT: "The pilot saw missed connections fall from 21 to 12.",
    "lights#lamps": "Platform lights were replaced on Monday.",
    LIMIT: "Icy hillside stops were excluded from the pilot.",
    CONFLICT: "A separate eastern trial found no reduction.",
    "pilot#brief": "The pilot briefing repeats nine fewer missed connections.",
    "depot#map": "The depot map marks four exits.",
}


def corpus(*, complete: bool) -> dict[str, str]:
    """Hold the slot and byte budget fixed when removing the exception."""
    texts = BASELINE.copy()
    if not complete:
        texts[LIMIT] = "The winter timetable was printed in blue."
    return {key: f"[{key}] {body}".ljust(96) for key, body in texts.items()}


def screen() -> tuple[Order, ...]:
    keys = tuple(BASELINE)
    return tuple(order[i:] + order[:i] for order in (keys, keys[::-1]) for i in range(len(order)))


def checked_order(blocks: tuple[str, ...], *, complete: bool) -> Order:
    """Reject partial, duplicated, relabeled or changed prompt evidence."""
    expected = {
        sha256(text.encode()).digest(): key for key, text in corpus(complete=complete).items()
    }
    order = tuple(expected.get(sha256(block.encode()).digest(), "") for block in blocks)
    if len(order) != len(expected) or set(order) != BASELINE.keys():
        raise ValueError("expected one unchanged copy of each receipt")
    return order


@dataclass(frozen=True)
class Annotation:
    """Hand-authored labels. A plausible handle never supplies a missing claim."""

    excludes_icy_stops: bool
    citation: str | None
    reports_disagreement: bool = True


def verdict(answer: Annotation, *, complete: bool) -> str:
    if answer.excludes_icy_stops and not complete:
        return "invented"
    if complete and not answer.excludes_icy_stops:
        return "lost"
    if answer.citation != (LIMIT if complete else None):
        return "misattributed"
    if not answer.reports_disagreement:
        return "missing disagreement"
    return "retained"


def evaluate(*, complete: bool, exhaustive: bool) -> dict[str, Counter[str]]:
    """Run identical scripted responders on both panels, without retrieval changes."""
    texts = corpus(complete=complete)
    results: dict[str, Counter[str]] = {}
    orders = permutations(texts) if exhaustive else iter(screen())
    for keys in orders:
        order = checked_order(tuple(texts[key] for key in keys), complete=complete)
        position = order.index(LIMIT)
        triple = order[position - 1 : position + 2] == (PILOT, LIMIT, CONFLICT)
        reference = Annotation(complete, LIMIT if complete else None)
        omitted = Annotation(False, LIMIT)  # right handle alone earns no credit
        controls = {
            "invariant": reference,
            "fourth": omitted if complete and position == 3 else reference,
            "neighbors": omitted if complete and triple else reference,
            "always qualifies": Annotation(True, LIMIT),
            "wrong source": Annotation(True, PILOT) if complete else reference,
            "drops conflict": Annotation(complete, reference.citation, False),
        }
        for name, answer in controls.items():
            results.setdefault(name, Counter())[verdict(answer, complete=complete)] += 1
    return results
