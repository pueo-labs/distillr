"""Exact controls for the small and exhaustive receipt-order panels."""

from collections import Counter

import pytest

from distill.eval.ask_order import BASELINE, LIMIT, checked_order, corpus, evaluate, screen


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
