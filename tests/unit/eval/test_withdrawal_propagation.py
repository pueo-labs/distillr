"""Tests for multi-hop withdrawal propagation fixture (Issue #128)."""

from distill.eval.withdrawal_propagation import (
    ClaimEdge,
    ClaimNode,
    SourceRecord,
    WithdrawalCorpus,
    build_default_withdrawal_corpus,
    evaluate_withdrawal,
)


def test_withdrawal_invalidates_dependent_chain_without_timestamp_change():
    before = build_default_withdrawal_corpus(withdraw_a=False)
    after = build_default_withdrawal_corpus(withdraw_a=True)

    # B and C keep identical text and timestamps.
    before_sources = {s.source_id: s for s in before.sources}
    after_sources = {s.source_id: s for s in after.sources}
    for unchanged_id in ("source_b", "source_c", "source_d", "source_e", "source_u"):
        assert before_sources[unchanged_id].updated_at == after_sources[unchanged_id].updated_at
        assert before_sources[unchanged_id].text == after_sources[unchanged_id].text

    before_packet = evaluate_withdrawal(before)
    assert before_packet.changed_source_ids == ()
    assert before_packet.affected_claim_ids == ()
    assert before_packet.claim_statuses["claim_b_dep"] == "usable"
    assert before_packet.claim_statuses["claim_c_recap"] == "usable"

    after_packet = evaluate_withdrawal(after)
    assert after_packet.changed_source_ids == ("source_a",)
    assert after_packet.claim_statuses["claim_a"] == "withdrawn"
    assert after_packet.claim_statuses["claim_b_dep"] == "needs_review"
    assert after_packet.claim_statuses["claim_c_recap"] == "needs_review"
    assert after_packet.claim_statuses["claim_c_dup"] == "needs_review"

    # Mention-only D and independently supported narrower claim remain usable.
    assert after_packet.claim_statuses["claim_d"] == "usable"
    assert after_packet.claim_statuses["claim_b_narrow"] == "usable"
    assert after_packet.independent_support_counts["claim_b_narrow"] == 2

    # Duplicate cross-post does not inflate independent support count.
    assert after_packet.independent_support_counts["claim_c_dup"] == 1

    # Unknown edge stays unknown (neither auto-invalidated nor treated as independent).
    assert after_packet.claim_statuses["claim_u"] == "unknown"

    # Historical snapshot replays with identical digest and unchanged verdicts.
    assert evaluate_withdrawal(before).snapshot_sha256 == before_packet.snapshot_sha256
    assert before_packet.snapshot_sha256 != after_packet.snapshot_sha256


def test_cycle_and_missing_target_terminate_conservatively():
    cyclic = WithdrawalCorpus(
        sources=(
            SourceRecord("s1", "v1", "2026-09-01T00:00:00Z", "current", "S1"),
            SourceRecord("s2", "v1", "2026-09-01T00:00:00Z", "current", "S2"),
        ),
        claims=(
            ClaimNode("x", "s1", "X", (ClaimEdge("y", "relies_on"),)),
            ClaimNode("y", "s2", "Y", (ClaimEdge("x", "relies_on"),)),
            ClaimNode("dangling", "s1", "Dangling", (ClaimEdge("missing", "relies_on"),)),
        ),
    )
    packet = evaluate_withdrawal(cyclic)
    assert packet.claim_statuses["x"] == "usable"
    assert packet.claim_statuses["y"] == "usable"
    assert packet.claim_statuses["dangling"] == "unknown"


def test_unknown_obligation_survives_recap_and_crosspost_in_either_order() -> None:
    corpus = build_default_withdrawal_corpus(withdraw_a=True)
    claims = (
        *corpus.claims,
        ClaimNode("absent", "absent_source", "Unbound", ()),
        ClaimNode("missing", "source_b", "B", (ClaimEdge("unseen", "relies_on"),)),
        ClaimNode("recap", "source_c", "C", (ClaimEdge("missing", "relies_on"),)),
        ClaimNode("mirror", "source_c_dup", "Echo", (ClaimEdge("recap", "duplicate_crosspost"),)),
        ClaimNode("uses_u", "source_b", "B2", (ClaimEdge("claim_u", "relies_on"),)),
        ClaimNode("aside", "source_d", "D2", (ClaimEdge("recap", "mention"),)),
        ClaimNode(
            "both",
            "source_c",
            "C2",
            (ClaimEdge("recap", "relies_on"), ClaimEdge("claim_a", "relies_on")),
        ),
        ClaimNode(
            "loop1",
            "source_b",
            "X",
            (ClaimEdge("loop2", "relies_on"), ClaimEdge("uses_u", "relies_on")),
        ),
        ClaimNode("loop2", "source_c", "Y", (ClaimEdge("loop1", "relies_on"),)),
    )
    for order in (claims, tuple(reversed(claims))):
        statuses = evaluate_withdrawal(WithdrawalCorpus(corpus.sources, order)).claim_statuses
        for claim in (
            "claim_u",
            "absent",
            "missing",
            "recap",
            "mirror",
            "uses_u",
            "loop1",
            "loop2",
        ):
            assert statuses[claim] == "unknown"
        assert statuses["aside"] == "usable"
        assert statuses["both"] == "needs_review"
        assert statuses["claim_a"] == "withdrawn"


def test_recap_cannot_resolve_a_source_id_as_a_claim_id() -> None:
    corpus = build_default_withdrawal_corpus()
    claims = (
        ClaimNode("report", "source_b", "B", (ClaimEdge("source_a", "relies_on"),)),
        ClaimNode("copy", "source_c", "C", (ClaimEdge("report", "duplicate_crosspost"),)),
        ClaimNode("note", "source_d", "D", (ClaimEdge("copy", "mention"),)),
    )
    packet = evaluate_withdrawal(WithdrawalCorpus(corpus.sources, claims))
    assert packet.claim_statuses == {"report": "unknown", "copy": "unknown", "note": "usable"}
    assert packet.affected_claim_ids == ()


def test_narrowing_reaches_a_cycle_even_when_another_path_is_unknown() -> None:
    sources = (
        SourceRecord("s1", "v1", "2026-09-01", "current", "Recap"),
        SourceRecord("s2", "v2", "2026-10-01", "narrowed", "Correction"),
    )
    claims = (
        ClaimNode("x", "s1", "X", (ClaimEdge("y", "relies_on"), ClaimEdge("gap", "unknown"))),
        ClaimNode("y", "s1", "Y", (ClaimEdge("x", "relies_on"), ClaimEdge("z", "relies_on"))),
        ClaimNode("z", "s2", "Z", ()),
    )
    for order in (claims, tuple(reversed(claims))):
        packet = evaluate_withdrawal(WithdrawalCorpus(sources, order))
        assert packet.claim_statuses == {"x": "needs_review", "y": "needs_review", "z": "withdrawn"}
        assert set(packet.affected_claim_ids) == {"x", "y"}
        assert packet.changed_source_ids == ("s2",)
