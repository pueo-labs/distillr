"""Offline order sensitivity controls for #177. No inference or model grading."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterable, Iterator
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
    return _rotations(tuple(BASELINE))


def _rotations(keys: Order) -> tuple[Order, ...]:
    return tuple(order[i:] + order[:i] for order in (keys, keys[::-1]) for i in range(len(order)))


def neighbor_screen() -> tuple[Order, ...]:
    """Cover every ordered triple at each linear offset, including the original screen."""
    keys = tuple(BASELINE)
    # Each circular seed contributes six distinct triples up to reversal.
    # Expand both directions and all rotations to remove wraparound assumptions.
    seeds = (
        "012345",
        "013254",
        "014352",
        "015423",
        "021453",
        "023514",
        "024135",
        "031524",
        "034215",
        "043125",
    )
    return tuple(order for seed in seeds for order in _rotations(tuple(keys[int(i)] for i in seed)))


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


def _trials(orders: Iterable[Order], *, complete: bool) -> Iterator[tuple[Order, dict[str, str]]]:
    texts = corpus(complete=complete)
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
        yield order, {name: verdict(answer, complete=complete) for name, answer in controls.items()}


def tally(orders: Iterable[Order], *, complete: bool) -> dict[str, Counter[str]]:
    results: dict[str, Counter[str]] = {}
    for _, scores in _trials(orders, complete=complete):
        for name, score in scores.items():
            results.setdefault(name, Counter())[score] += 1
    return results


def evaluate(*, complete: bool, exhaustive: bool) -> dict[str, Counter[str]]:
    """Run identical scripted responders on both panels, without retrieval changes."""
    return tally(permutations(BASELINE) if exhaustive else screen(), complete=complete)


def receipt() -> str:
    """Render all checked trials with small-panel membership for paired review."""
    lines = [
        "# Scripted order checks",
        "",
        QUESTION,
        "",
        "Fictional evidence only. No model inference or semantic grading.",
        "Orders use the handles below. The first row is the ranked baseline.",
        "The 12 orders are also in the 120. All rows count toward 720.",
    ]
    small = set(screen())
    neighbors = set(neighbor_screen())
    for complete in (True, False):
        lines.extend(["", "## With exception" if complete else "## Matched control", ""])
        for block in corpus(complete=complete).values():
            lines.append(f"- {block.rstrip()} `{sha256(block.encode()).hexdigest()}`")
        lines.append("")
        for i, (order, scores) in enumerate(_trials(permutations(BASELINE), complete=complete)):
            if i == 0:
                lines.append("| Order | Smallest panel | " + " | ".join(scores) + " |")
                lines.append("| --- " * (2 + len(scores)) + "|")
            panel = 12 if order in small else 120 if order in neighbors else 720
            lines.append(f"| {', '.join(order)} | {panel} | " + " | ".join(scores.values()) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(receipt())
