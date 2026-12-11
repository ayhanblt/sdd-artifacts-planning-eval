"""Billing ledger recording charges and refunds."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class LedgerEntry:
    entry_type: str  # "charge" | "refund"
    invoice_id: str
    reference_id: str
    currency: str
    amount: Decimal


class Ledger:
    def __init__(self) -> None:
        self.entries: list[LedgerEntry] = []

    def record(self, entry: LedgerEntry) -> None:
        self.entries.append(entry)

    def net_collected(self, invoice_id: str) -> Decimal:
        total = Decimal("0")
        for e in self.entries:
            if e.invoice_id == invoice_id:
                total += e.amount if e.entry_type == "charge" else -e.amount
        return total
