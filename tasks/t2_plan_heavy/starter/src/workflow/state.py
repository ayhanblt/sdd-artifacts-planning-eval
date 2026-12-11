"""Workflow step state machine."""

from __future__ import annotations

VALID_STATES = frozenset(
    {
        "pending",
        "running",
        "completed",
        "failed",
        "skipped",
        "cancelled",
        "compensated",
        "compensation_failed",
    }
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running", "skipped", "cancelled"}),
    "running": frozenset({"completed", "failed", "cancelled", "pending"}),
    "completed": frozenset({"compensated", "compensation_failed"}),
    "failed": frozenset(),
    "skipped": frozenset(),
    "cancelled": frozenset(),
    "compensated": frozenset(),
    "compensation_failed": frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())
