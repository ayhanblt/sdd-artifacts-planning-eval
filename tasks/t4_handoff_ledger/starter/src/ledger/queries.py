"""Balance query helpers."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from ledger.engine import LedgerEngine


def balance_of(engine: LedgerEngine, account_id: str, as_of: datetime | None = None) -> Decimal:
    return engine.replay_balances(as_of=as_of).get(account_id, Decimal("0"))
