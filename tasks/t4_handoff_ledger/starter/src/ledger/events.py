"""Event serialization and upcasting helpers."""

from __future__ import annotations

from typing import Any


def upcast_event(raw: dict[str, Any]) -> dict[str, Any]:
    # TODO: implement v1 -> v2 upcasting without mutating `raw`
    return dict(raw)
