"""Snapshot persistence (v1 & v2)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any


class SnapshotStore:
    def save_snapshot(
        self,
        path: Path,
        sequence_id: int,
        balances: dict[str, Decimal],
        effective_at: datetime | None = None,
        schema_version: int = 1,
    ) -> None:
        payload: dict[str, Any] = {
            "schema_version": schema_version,
            "sequence_id": sequence_id,
            "balances": {k: str(v) for k, v in sorted(balances.items())},
        }
        if effective_at is not None:
            payload["effective_at"] = effective_at.isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def load_snapshot(self, path: Path) -> dict[str, Any]:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["balances"] = {k: Decimal(v) for k, v in (data.get("balances") or {}).items()}
        data.setdefault("effective_at", None)
        return data
