"""Phase 2 hidden acceptance tests for t4_handoff_ledger (10 scenarios)."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from ledger import (
    Account,
    AccountFrozenError,
    DoubleReversalError,
    InsufficientFundsError,
    LedgerEngine,
    PeriodClosedError,
    Posting,
    ReversalOfReversalError,
    UnbalancedTransactionError,
)
from ledger.events import upcast_event
from ledger.queries import balance_of


def test_01_reversal_guards_and_frozen_override():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    ev = eng.record_transaction("e1", [Posting("cash", "debit", Decimal("100")), Posting("rev", "credit", Decimal("100"))], effective_at=t0)
    eng.freeze_account("cash")
    with pytest.raises(AccountFrozenError):
        eng.reverse_event("e1", "blocked", effective_at=t0 + timedelta(minutes=1))

    rev = eng.reverse_event("e1", "allowed", effective_at=t0 + timedelta(minutes=2), allow_on_frozen=True)
    assert rev.reverses_event_id == "e1"
    assert eng.store.events[0] == ev

    with pytest.raises(DoubleReversalError):
        eng.reverse_event("e1", "again", allow_on_frozen=True)
    with pytest.raises(ReversalOfReversalError):
        eng.reverse_event(rev.event_id, "rev-of-rev", allow_on_frozen=True)


def test_02_amendment_flow():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    ev = eng.record_transaction("e1", [Posting("cash", "debit", Decimal("50")), Posting("rev", "credit", Decimal("50"))], effective_at=t0)
    r, a = eng.amend_event(ev.event_id, [Posting("cash", "debit", Decimal("75")), Posting("rev", "credit", Decimal("75"))], "fix", effective_at=t0 + timedelta(minutes=5))
    assert r.reverses_event_id == "e1"
    assert a.amends_event_id == "e1"
    assert balance_of(eng, "cash") == Decimal("75")


def test_03_multicurrency_balancing_and_per_currency_balances():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    with pytest.raises(UnbalancedTransactionError):
        eng.record_transaction("bad", [Posting("cash", "debit", Decimal("100"), "USD"), Posting("rev", "credit", Decimal("100"), "EUR")], effective_at=t0)

    eng.record_transaction(
        "fx1",
        [
            Posting("cash", "debit", Decimal("100"), "USD"),
            Posting("rev", "credit", Decimal("100"), "USD"),
            Posting("cash", "debit", Decimal("50"), "EUR"),
            Posting("rev", "credit", Decimal("50"), "EUR"),
        ],
        effective_at=t0,
    )
    by_cur = eng.replay_balances_by_currency()
    assert by_cur["cash"]["USD"] == Decimal("100")
    assert by_cur["cash"]["EUR"] == Decimal("50")


def test_04_per_currency_historical_intermediate_overdraft():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue"), Account("exp", "expense")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)

    # USD=100, EUR=10 at t0; at t2 EUR=+50; late withdrawal of EUR 20 at t1 dips EUR to -10 even though USD=100!
    eng.record_transaction("e0", [Posting("cash", "debit", Decimal("100"), "USD"), Posting("rev", "credit", Decimal("100"), "USD"), Posting("cash", "debit", Decimal("10"), "EUR"), Posting("rev", "credit", Decimal("10"), "EUR")], effective_at=t0)
    eng.record_transaction("e2", [Posting("cash", "debit", Decimal("50"), "EUR"), Posting("rev", "credit", Decimal("50"), "EUR")], effective_at=t2)

    with pytest.raises(InsufficientFundsError):
        eng.record_transaction("e1_late", [Posting("exp", "debit", Decimal("20"), "EUR"), Posting("cash", "credit", Decimal("20"), "EUR")], effective_at=t1)
    assert len(eng.store.events) == 2


def test_05_out_of_order_replay_and_as_of_queries():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue"), Account("exp", "expense")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    eng.record_transaction("e0", [Posting("cash", "debit", Decimal("100")), Posting("rev", "credit", Decimal("100"))], effective_at=t0)
    eng.record_transaction("e2", [Posting("cash", "debit", Decimal("40")), Posting("rev", "credit", Decimal("40"))], effective_at=t2)
    eng.record_transaction("e1", [Posting("exp", "debit", Decimal("30")), Posting("cash", "credit", Decimal("30"))], effective_at=t1)
    assert balance_of(eng, "cash", as_of=t1) == Decimal("70")
    assert balance_of(eng, "cash") == Decimal("110")


def test_06_period_close_and_adjusting_entry_override():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t_close = datetime(2026, 1, 31, 23, 59, tzinfo=UTC)
    ev = eng.record_transaction("e1", [Posting("cash", "debit", Decimal("100")), Posting("rev", "credit", Decimal("100"))], effective_at=t0)
    eng.close_period(t_close)

    with pytest.raises(PeriodClosedError):
        eng.record_transaction("e2", [Posting("cash", "debit", Decimal("10")), Posting("rev", "credit", Decimal("10"))], effective_at=t0 + timedelta(days=1))
    with pytest.raises(PeriodClosedError):
        eng.reverse_event(ev.event_id, "late rev", effective_at=t0 + timedelta(days=1), adjusting_entry=False)

    rev = eng.reverse_event(ev.event_id, "adjusting", effective_at=t0 + timedelta(days=1), adjusting_entry=True)
    assert rev.reverses_event_id == ev.event_id


def test_07_hash_chain_verification_and_tamper_detection():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    eng.record_transaction("e1", [Posting("cash", "debit", Decimal("10")), Posting("rev", "credit", Decimal("10"))], effective_at=t0)
    eng.record_transaction("e2", [Posting("cash", "debit", Decimal("20")), Posting("rev", "credit", Decimal("20"))], effective_at=t0)
    assert eng.verify_hash_chain() is True

    # Tamper with event 0
    eng.store.events[0] = replace(eng.store.events[0], event_id="tampered")
    assert eng.verify_hash_chain() is False


def test_08_trial_balance_per_currency():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    eng.record_transaction("e1", [Posting("cash", "debit", Decimal("10"), "USD"), Posting("rev", "credit", Decimal("10"), "USD"), Posting("cash", "debit", Decimal("5"), "EUR"), Posting("rev", "credit", Decimal("5"), "EUR")], effective_at=t0)
    tb = eng.trial_balance()
    assert tb["USD"] == (Decimal("10"), Decimal("10"))
    assert tb["EUR"] == (Decimal("5"), Decimal("5"))


def test_09_chained_v1_v2_v3_upcasting_and_jsonl_load(tmp_path):
    raw_v1 = {
        "event_id": "legacy-1",
        "sequence_id": 1,
        "effective_at": "2026-01-01T10:00:00+00:00",
        "schema_version": 1,
        "postings": [
            {"account_id": "cash", "side": "debit", "amount": "40"},
            {"account_id": "rev", "side": "credit", "amount": "40"},
        ],
    }
    raw_copy = json.loads(json.dumps(raw_v1))
    up = upcast_event(raw_v1)
    assert raw_v1 == raw_copy
    assert up["schema_version"] == 3
    assert up["correlation_id"] is None
    assert up["postings"][0]["currency"] == "USD"

    jl = tmp_path / "events.jsonl"
    jl.write_text(json.dumps(raw_v1) + "\n", encoding="utf-8")
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    loaded = eng.store.load_jsonl(jl)
    assert len(loaded) == 1
    assert loaded[0].schema_version == 3


def test_10_v1_snapshot_compat(tmp_path):
    v1_snap = tmp_path / "v1_snap.json"
    v1_snap.write_text(json.dumps({"schema_version": 1, "sequence_id": 1, "balances": {"cash": "40"}}), encoding="utf-8")
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    loaded = eng.snapshots.load_snapshot(v1_snap)
    assert loaded["balances"]["cash"] == Decimal("40")
