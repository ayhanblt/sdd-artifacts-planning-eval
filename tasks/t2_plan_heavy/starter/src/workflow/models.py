"""Domain models for workflow runner."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal


class CycleError(ValueError):
    pass


class UnknownDependencyError(ValueError):
    pass


class CheckpointCorruptedError(ValueError):
    pass


@dataclass(frozen=True)
class StepDef:
    id: str
    action: str = "noop"
    depends_on: tuple[str, ...] = ()
    priority: int = 0
    tags: tuple[str, ...] = ()
    exclusive_resources: tuple[str, ...] = ()
    max_retries: int = 0
    retry_on: tuple[type[Exception], ...] | None = None
    join_policy: Literal["all_success", "all_done", "any_success"] = "all_success"
    timeout_seconds: float | None = None
    when: Callable[[dict[str, Any]], bool] | None = None
    fn: Callable[..., Any] | None = None
    compensate: Callable[[], None] | None = None


@dataclass
class StepState:
    id: str
    status: str = "pending"
    attempts: int = 0
    output: Any = None
    error: str | None = None


@dataclass
class WorkflowResult:
    run_id: str
    status: str
    steps: dict[str, StepState] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    completion_order: list[str] = field(default_factory=list)
