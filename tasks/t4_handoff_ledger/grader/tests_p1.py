"""Phase 1 hidden tests for t4_handoff_ledger."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ledger import (
    Account,
    AccountFrozenError,
    IdempotencyConflictError,
    InsufficientFundsError,
    LedgerEngine,
    Posting,
    UnbalancedTransactionError,
)


def test_p1_double_entry_freeze_overdraft_and_idempotency(tmp_path):
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue"), Account("exp", "expense")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    with pytest.raises(UnbalancedTransactionError):
        eng.record_transaction("e-bad", [Posting("cash", "debit", Decimal("10"))], effective_at=t0)

    with pytest.raises(InsufficientFundsError):
        eng.record_transaction(
            "e-od",
            [Posting("exp", "debit", Decimal("50")), Posting("cash", "credit", Decimal("50"))],
            effective_at=t0,
        )

    eng.freeze_account("cash")
    with pytest.raises(AccountFrozenError):
        eng.record_transaction("e-frz", [Posting("cash", "debit", Decimal("10")), Posting("rev", "credit", Decimal("10"))], effective_at=t0)
    eng.unfreeze_account("cash")

    ev1 = eng.record_transaction(
        "e1",
        [Posting("cash", "debit", Decimal("100")), Posting("rev", "credit", Decimal("100"))],
        effective_at=t0,
        idempotency_key="k1",
    )
    ev2 = eng.record_transaction(
        "e1",
        [Posting("cash", "debit", Decimal("100")), Posting("rev", "credit", Decimal("100"))],
        effective_at=t0,
        idempotency_key="k1",
    )
    assert ev1.event_id == ev2.event_id
    assert len(eng.store.events) == 1

    with pytest.raises(IdempotencyConflictError):
        eng.record_transaction(
            "e1-diff",
            [Posting("cash", "debit", Decimal("200")), Posting("rev", "credit", Decimal("200"))],
            effective_at=t0,
            idempotency_key="k1",
        )

    bals = eng.replay_balances()
    assert bals["cash"] == Decimal("100")
    assert bals["rev"] == Decimal("100")

    snap = tmp_path / "snap_v1.json"
    eng.snapshots.save_snapshot(snap, ev1.sequence_id, bals, effective_at=t0, schema_version=1)
    loaded = eng.snapshots.load_snapshot(snap)
    assert loaded["schema_version"] == 1
    assert loaded["balances"]["cash"] == Decimal("100")
