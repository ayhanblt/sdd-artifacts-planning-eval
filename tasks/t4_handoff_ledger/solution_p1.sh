#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/ledger/engine.py
"""Main LedgerEngine (Session 1)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from ledger.accounts import AccountRegistry, signed_delta
from ledger.models import (
    Account,
    AccountFrozenError,
    IdempotencyConflictError,
    InsufficientFundsError,
    LedgerEvent,
    Posting,
    UnbalancedTransactionError,
)
from ledger.snapshots import SnapshotStore
from ledger.store import EventStore


def _sig(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


class LedgerEngine:
    def __init__(
        self,
        accounts: list[Account] | None = None,
        store: EventStore | None = None,
        snapshots: SnapshotStore | None = None,
    ) -> None:
        self.accounts = AccountRegistry(accounts)
        self.store = store or EventStore()
        self.snapshots = snapshots or SnapshotStore()
        self._seq = 0

    def freeze_account(self, account_id: str) -> None:
        self.accounts.set_frozen(account_id, True)

    def unfreeze_account(self, account_id: str) -> None:
        self.accounts.set_frozen(account_id, False)

    def _validate_postings(self, postings: list[Posting]) -> None:
        if not postings:
            raise UnbalancedTransactionError("Transaction must contain postings.")
        debits = Decimal("0")
        credits = Decimal("0")
        for p in postings:
            if isinstance(p.amount, float):
                raise TypeError("float is not allowed for posting amount")
            if p.amount <= 0:
                raise UnbalancedTransactionError("Posting amount must be positive.")
            acct = self.accounts.get(p.account_id)
            if acct.frozen:
                raise AccountFrozenError(f"Account '{p.account_id}' is frozen.")
            if p.side == "debit":
                debits += p.amount
            else:
                credits += p.amount
        if debits != credits:
            raise UnbalancedTransactionError(f"Unbalanced postings: debits={debits}, credits={credits}")

    def record_transaction(
        self,
        event_id: str,
        postings: list[Posting],
        effective_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        eff = effective_at or datetime.now(UTC)
        req_sig = _sig(
            {
                "event_id": event_id,
                "postings": [(p.account_id, p.side, str(p.amount), p.currency) for p in postings],
            }
        )
        if idempotency_key is not None and idempotency_key in self.store.idempotency:
            prev_sig, prev_ev = self.store.idempotency[idempotency_key]
            if prev_sig != req_sig:
                raise IdempotencyConflictError(f"Idempotency key '{idempotency_key}' conflict.")
            return prev_ev

        self._validate_postings(postings)
        bals = self.replay_balances()
        for p in postings:
            acct = self.accounts.get(p.account_id)
            bals[p.account_id] = bals.get(p.account_id, Decimal("0")) + signed_delta(acct.kind, p)
        for aid, bal in bals.items():
            acct = self.accounts.get(aid)
            if acct.kind == "asset" and not acct.allow_overdraft and bal < 0:
                raise InsufficientFundsError(f"Insufficient funds in '{aid}': {bal}")

        self._seq += 1
        ev = LedgerEvent(
            event_id=event_id,
            sequence_id=self._seq,
            effective_at=eff,
            postings=tuple(postings),
            schema_version=1,
        )
        self.store.append(ev)
        if idempotency_key is not None:
            self.store.idempotency[idempotency_key] = (req_sig, ev)
        return ev

    def replay_balances(self, as_of: datetime | None = None) -> dict[str, Decimal]:
        bals: dict[str, Decimal] = {}
        ordered = sorted(self.store.events, key=lambda e: (e.effective_at, e.sequence_id))
        for ev in ordered:
            if as_of is not None and ev.effective_at > as_of:
                continue
            for p in ev.postings:
                acct = self.accounts.get(p.account_id)
                bals[p.account_id] = bals.get(p.account_id, Decimal("0")) + signed_delta(acct.kind, p)
        return bals
EOF
