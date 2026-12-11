"""Domain models and exceptions for event-sourced ledger."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal


class UnbalancedTransactionError(ValueError):
    pass


class InsufficientFundsError(ValueError):
    pass


class IdempotencyConflictError(ValueError):
    pass


class DoubleReversalError(ValueError):
    pass


class ReversalOfReversalError(ValueError):
    pass


class AccountFrozenError(ValueError):
    pass


class PeriodClosedError(ValueError):
    pass


@dataclass(frozen=True)
class Account:
    account_id: str
    kind: Literal["asset", "liability", "equity", "revenue", "expense"]
    allow_overdraft: bool = False
    frozen: bool = False


@dataclass(frozen=True)
class Posting:
    account_id: str
    side: Literal["debit", "credit"]
    amount: Decimal
    currency: str = "USD"


@dataclass(frozen=True)
class LedgerEvent:
    event_id: str
    sequence_id: int
    effective_at: datetime
    postings: tuple[Posting, ...]
    schema_version: int = 1
    currency: str = "USD"
    metadata: dict[str, Any] = field(default_factory=dict)
    reverses_event_id: str | None = None
    amends_event_id: str | None = None
    correlation_id: str | None = None
    prev_hash: str | None = None
    event_hash: str | None = None
