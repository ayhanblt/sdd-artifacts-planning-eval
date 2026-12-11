"""Workflow execution engine."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from workflow.dag import topological_order
from workflow.events import make_event
from workflow.models import StepDef, StepState, WorkflowResult
from workflow.retry import run_with_retries


class WorkflowRunner:
    def __init__(
        self,
        *,
        max_concurrency: int = 4,
        tag_quotas: dict[str, int] | None = None,
        cancel_on_failure: bool = True,
    ) -> None:
        self.max_concurrency = max_concurrency
        self.tag_quotas = tag_quotas or {}
        self.cancel_on_failure = cancel_on_failure

    def run(
        self,
        steps: list[StepDef],
        *,
        run_id: str = "run-1",
        handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
        checkpoint_path: Path | None = None,
    ) -> WorkflowResult:
        # TODO: implement DAG branching, priority/quota scheduling, cancellation propagation, LIFO compensation, checkpointing
        _ = checkpoint_path
        order = topological_order(steps)
        step_map = {s.id: s for s in steps}
        states = {s.id: StepState(id=s.id) for s in steps}
        outputs: dict[str, Any] = {}
        events: list[dict[str, Any]] = []
        completion_order: list[str] = []
        hmap = handlers or {}

        for sid in order:
            s = step_map[sid]
            fn = s.fn or hmap.get(s.action) or (lambda _out: {"action": s.action, "ok": True})
            states[sid].status = "running"
            ok, attempts, out, err = run_with_retries(lambda f=fn: f(outputs), s.max_retries)
            states[sid].attempts = attempts
            if ok:
                states[sid].status = "completed"
                states[sid].output = out
                outputs[sid] = out
                completion_order.append(sid)
                events.append(make_event("step_completed", sid))
            else:
                states[sid].status = "failed"
                states[sid].error = err
                events.append(make_event("step_failed", sid, err or ""))
                return WorkflowResult(run_id=run_id, status="failed", steps=states, events=events, completion_order=completion_order)

        return WorkflowResult(run_id=run_id, status="completed", steps=states, events=events, completion_order=completion_order)

    def resume(
        self,
        checkpoint_path: Path,
        steps: list[StepDef],
        *,
        handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
    ) -> WorkflowResult:
        _ = checkpoint_path, steps, handlers
        raise NotImplementedError("resume is not implemented yet")
