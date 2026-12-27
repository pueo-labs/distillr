"""Exact controls for the small and exhaustive receipt-order panels."""

from collections import Counter
from itertools import permutations

import pytest

from distill.eval.ask_order import (
    BASELINE,
    LIMIT,
    checked_order,
    corpus,
    evaluate,
    neighbor_screen,
    receipt,
    screen,
    tally,
)


def test_orders_keep_each_source_in_each_position_twice() -> None:
    orders = screen()
    assert len(set(orders)) == 12
    assert orders[0] == tuple(BASELINE)
    for column in zip(*orders, strict=True):
        assert Counter(column) == dict.fromkeys(BASELINE, 2)
    full = corpus(complete=True)
    control = corpus(complete=False)
    assert [k for k in full if full[k] != control[k]] == [LIMIT]
    assert {len(text.encode()) for text in (*full.values(), *control.values())} == {96}


def test_bad_receipts_are_rejected() -> None:
    blocks = tuple(corpus(complete=True).values())
    for invalid in (
        blocks[:-1],
        blocks + blocks[:1],
        blocks[1:] + blocks[-1:],
        (blocks[0][:-1], *blocks[1:]),
        tuple(corpus(complete=False).values()),
    ):
        with pytest.raises(ValueError, match="unchanged"):
            checked_order(invalid, complete=True)


@pytest.mark.parametrize(("exhaustive", "total", "misses"), [(False, 12, 0), (True, 720, 24)])
def test_screen_has_a_measurable_blind_spot(exhaustive: bool, total: int, misses: int) -> None:
    complete = evaluate(complete=True, exhaustive=exhaustive)
    control = evaluate(complete=False, exhaustive=exhaustive)
    for arm in (complete, control):
        assert all(c.total() == total for c in arm.values())
        assert arm["invariant"] == {"retained": total}
        assert arm["drops conflict"] == {"missing disagreement": total}
    assert complete["neighbors"]["lost"] == misses
    assert complete["fourth"]["lost"] == total // 6
    assert complete["wrong source"] == {"misattributed": total}
    assert control["always qualifies"] == {"invented": total}
    assert control["neighbors"] == {"retained": total}


def test_neighbor_panel_balances_every_ordered_triple_at_every_offset() -> None:
    orders = neighbor_screen()
    assert orders[:12] == screen()
    assert len(set(orders)) == len(orders) == 120
    for start in range(4):
        assert Counter(order[start : start + 3] for order in orders) == Counter(
            permutations(BASELINE, 3)
        )
    for column in zip(*orders, strict=True):
        assert Counter(column) == dict.fromkeys(BASELINE, 20)
    for complete in (True, False):
        expanded = tally(orders, complete=complete)
        census = evaluate(complete=complete, exhaustive=True)
        assert {
            name: {k: 6 * v for k, v in counts.items()} for name, counts in expanded.items()
        } == census


def test_receipt_pairs_identical_orders_and_records_scripted_failures() -> None:
    report = receipt()
    full, control = report.split("## Matched control")
    for section in (full, control):
        rows = [
            line.strip("| ").split(" | ") for line in section.splitlines() if line.startswith("| ")
        ][2:]
        assert [row[0] for row in rows] == [", ".join(order) for order in permutations(BASELINE)]
        assert Counter(row[1] for row in rows) == {"12": 12, "120": 108, "720": 600}
        if section == full:
            assert Counter(row[1] for row in rows if row[4] == "lost") == {"120": 4, "720": 20}
        else:
            assert all(row[4] == "retained" and row[5] == "invented" for row in rows)


def test_neighbor_screen_can_miss_a_four_receipt_interaction() -> None:
    quartet = ("pilot#count", "lights#lamps", LIMIT, "pilot#brief")

    def triggered(order: tuple[str, ...]) -> bool:
        return any(order[i : i + 4] == quartet for i in range(3))

    assert not any(map(triggered, neighbor_screen()))
    assert sum(map(triggered, permutations(BASELINE))) == 6
