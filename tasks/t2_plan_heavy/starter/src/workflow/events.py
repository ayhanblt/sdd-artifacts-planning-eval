"""Workflow event recording."""

from __future__ import annotations

from typing import Any


def make_event(kind: str, step_id: str, detail: str = "") -> dict[str, Any]:
    return {"event": kind, "step_id": step_id, "detail": detail}
