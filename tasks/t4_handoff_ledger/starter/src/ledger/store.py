"""Append-only event store."""

from __future__ import annotations

from typing import Any

from ledger.models import LedgerEvent


class EventStore:
    def __init__(self) -> None:
        self.events: list[LedgerEvent] = []
        self.idempotency: dict[str, tuple[str, Any]] = {}

    def append(self, event: LedgerEvent) -> None:
        self.events.append(event)
