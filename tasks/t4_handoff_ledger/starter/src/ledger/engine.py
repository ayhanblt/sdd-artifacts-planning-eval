"""Main LedgerEngine."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from ledger.accounts import AccountRegistry
from ledger.models import Account, LedgerEvent, Posting
from ledger.snapshots import SnapshotStore
from ledger.store import EventStore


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

    def record_transaction(
        self,
        event_id: str,
        postings: list[Posting],
        effective_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        # TODO: implement double-entry check, overdraft check, idempotency
        _ = idempotency_key
        self._seq += 1
        ev = LedgerEvent(
            event_id=event_id,
            sequence_id=self._seq,
            effective_at=effective_at or datetime.now(UTC),
            postings=tuple(postings),
        )
        self.store.append(ev)
        return ev

    def replay_balances(self, as_of: datetime | None = None) -> dict[str, Decimal]:
        _ = as_of
        return {}
