"""Deterministic audit log."""

from __future__ import annotations

from policy.models import AuditEntry


class AuditLog:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)
