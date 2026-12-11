"""Retry policy helper."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def run_with_retries(fn: Callable[[], Any], max_retries: int = 0) -> tuple[bool, int, Any, str | None]:
    attempts = 0
    last_err: str | None = None
    for _ in range(max_retries + 1):
        attempts += 1
        try:
            return True, attempts, fn(), None
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
    return False, attempts, None, last_err
