"""In-memory invoice, refund, and idempotency store."""

from __future__ import annotations

from typing import Any

from billing.models import Invoice, RefundRecord


class BillingStore:
    def __init__(self) -> None:
        self.invoices: dict[str, Invoice] = {}
        self.refunds: dict[str, list[RefundRecord]] = {}
        self.idempotency: dict[str, tuple[str, Any]] = {}
