#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/workflow/dag.py
"""DAG validation and topological ordering."""

from __future__ import annotations

from collections import deque

from workflow.models import CycleError, StepDef, UnknownDependencyError


def validate_dag(steps: list[StepDef]) -> dict[str, StepDef]:
    step_map = {s.id: s for s in steps}
    for s in steps:
        for dep in s.depends_on:
            if dep not in step_map:
                raise UnknownDependencyError(f"Step '{s.id}' depends on unknown step '{dep}'")
    topological_order(steps, _validated=True)
    return step_map


def topological_order(steps: list[StepDef], *, _validated: bool = False) -> list[str]:
    step_map = {s.id: s for s in steps}
    if not _validated:
        for s in steps:
            for dep in s.depends_on:
                if dep not in step_map:
                    raise UnknownDependencyError(f"Step '{s.id}' depends on unknown step '{dep}'")

    in_deg = {s.id: len(s.depends_on) for s in steps}
    children: dict[str, list[str]] = {s.id: [] for s in steps}
    for s in steps:
        for dep in s.depends_on:
            children[dep].append(s.id)

    q = deque(sorted(sid for sid, deg in in_deg.items() if deg == 0))
    order: list[str] = []
    while q:
        cur = q.popleft()
        order.append(cur)
        for ch in children[cur]:
            in_deg[ch] -= 1
            if in_deg[ch] == 0:
                q.append(ch)
        q = deque(sorted(q))

    if len(order) != len(steps):
        raise CycleError("Workflow DAG contains a cycle")
    return order


def downstream_dependents(steps: dict[str, StepDef], root_id: str) -> set[str]:
    children: dict[str, list[str]] = {sid: [] for sid in steps}
    for s in steps.values():
        for dep in s.depends_on:
            children[dep].append(s.id)
    visited: set[str] = set()
    stack = list(children.get(root_id, []))
    while stack:
        cur = stack.pop()
        if cur not in visited:
            visited.add(cur)
            stack.extend(children.get(cur, []))
    return visited
EOF

cat <<'EOF' > src/workflow/retry.py
"""Retry policy helper with selective `retry_on` and per-attempt timeout."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any


def run_with_retries(
    fn: Callable[[], Any],
    max_retries: int = 0,
    timeout_seconds: float | None = None,
    retry_on: tuple[type[Exception], ...] | None = None,
) -> tuple[bool, int, Any, str | None]:
    attempts = 0
    last_err: str | None = None
    for _ in range(max_retries + 1):
        attempts += 1
        try:
            if timeout_seconds is not None:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(fn)
                    return True, attempts, fut.result(timeout=timeout_seconds), None
            return True, attempts, fn(), None
        except FuturesTimeoutError as exc:
            last_err = f"TimeoutError: step exceeded {timeout_seconds}s"
            if retry_on is not None and not isinstance(exc, retry_on):
                break
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
            if retry_on is not None and not isinstance(exc, retry_on):
                break
    return False, attempts, None, last_err
EOF

cat <<'EOF' > src/workflow/store.py
"""Checksummed JSON checkpoint store."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from workflow.models import CheckpointCorruptedError


def _checksum(payload: dict[str, Any]) -> str:
    canonical = {k: v for k, v in payload.items() if k != "checksum"}
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


class CheckpointStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        out = dict(state)
        out["checksum"] = _checksum(out)
        self.path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

    def load(self) -> dict[str, Any]:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if "checksum" in data and data["checksum"] != _checksum(data):
            raise CheckpointCorruptedError("Checkpoint checksum verification failed")
        return data
EOF

cat <<'EOF' > src/workflow/scheduler.py
"""Priority, quota, and exclusive-resource-aware step scheduler."""

from __future__ import annotations

from workflow.models import StepDef

TERMINAL_STATES = frozenset({"completed", "failed", "skipped", "cancelled", "compensated", "compensation_failed"})


def evaluate_join_readiness(step: StepDef, statuses: dict[str, str]) -> str:
    if not step.depends_on:
        return "ready"
    dep_st = [statuses[d] for d in step.depends_on]
    pol = step.join_policy

    if pol == "all_success":
        if any(s in ("failed", "cancelled") for s in dep_st):
            return "cancel"
        if any(s == "skipped" for s in dep_st):
            return "skip"
        if all(s == "completed" for s in dep_st):
            return "ready"
        return "wait"

    if pol == "all_done":
        return "ready" if all(s in TERMINAL_STATES for s in dep_st) else "wait"

    if pol == "any_success":
        if any(s == "completed" for s in dep_st):
            return "ready"
        if all(s in TERMINAL_STATES for s in dep_st):
            return "cancel" if any(s in ("failed", "cancelled") for s in dep_st) else "skip"
        return "wait"

    return "wait"


def select_ready_steps(
    steps: dict[str, StepDef],
    statuses: dict[str, str],
    *,
    max_concurrency: int = 4,
    tag_quotas: dict[str, int] | None = None,
) -> list[StepDef]:
    quotas = tag_quotas or {}
    running_steps = [steps[sid] for sid, st in statuses.items() if st == "running" and sid in steps]
    avail_global = max(0, max_concurrency - len(running_steps))
    if avail_global == 0:
        return []

    tag_counts: dict[str, int] = {}
    held_resources: set[str] = set()
    for rs in running_steps:
        for t in rs.tags:
            tag_counts[t] = tag_counts.get(t, 0) + 1
        held_resources.update(rs.exclusive_resources)

    candidates = [
        s
        for sid, s in steps.items()
        if statuses.get(sid) == "pending" and evaluate_join_readiness(s, statuses) == "ready"
    ]
    candidates.sort(key=lambda s: (-s.priority, s.id))

    selected: list[StepDef] = []
    for cand in candidates:
        if len(selected) >= avail_global:
            break
        if any(tag_counts.get(t, 0) >= quotas[t] for t in cand.tags if t in quotas):
            continue
        if any(res in held_resources for res in cand.exclusive_resources):
            continue
        selected.append(cand)
        for t in cand.tags:
            tag_counts[t] = tag_counts.get(t, 0) + 1
        held_resources.update(cand.exclusive_resources)
    return selected
EOF

cat <<'EOF' > src/workflow/executor.py
"""Workflow execution engine with concurrency, locks, cooperative cancel & fault-isolated LIFO compensation."""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from workflow.dag import downstream_dependents, validate_dag
from workflow.events import make_event
from workflow.models import StepDef, StepState, WorkflowResult
from workflow.retry import run_with_retries
from workflow.scheduler import evaluate_join_readiness, select_ready_steps
from workflow.state import can_transition
from workflow.store import CheckpointStore


def _set_status(state: StepState, target: str) -> None:
    """Tek durum geçiş kapısı; `workflow.state` kurallarına uymayan geçişte hata verir.

    Görev metni geçersiz geçiş davranışını belirtmediği için en küçük ve test edilebilir
    davranış seçildi: fail-fast (`ValueError`). Geçerli akışta tüm geçişler kurallara uyar.
    """
    if not can_transition(state.status, target):
        raise ValueError(
            f"Invalid state transition '{state.status}' -> '{target}' for step '{state.id}'"
        )
    state.status = target


def _invoke_step_fn(fn: Callable[..., Any], outputs: dict[str, Any], cancel_event: threading.Event | None) -> Any:
    try:
        sig = inspect.signature(fn)
        params = [p for p in sig.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        if len(params) >= 2:
            return fn(outputs, cancel_event)
    except (TypeError, ValueError):
        pass
    return fn(outputs)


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

    def _save_ckpt(
        self,
        store: CheckpointStore | None,
        run_id: str,
        states: dict[str, StepState],
        completion_order: list[str],
        events: list[dict[str, Any]],
    ) -> None:
        if store is None:
            return
        store.save(
            {
                "run_id": run_id,
                "completion_order": list(completion_order),
                "events": list(events),
                "steps": {
                    sid: {
                        "id": st.id,
                        "status": st.status,
                        "attempts": st.attempts,
                        "output": st.output,
                        "error": st.error,
                    }
                    for sid, st in states.items()
                },
            }
        )

    def _run_loop(
        self,
        step_map: dict[str, StepDef],
        *,
        run_id: str,
        states: dict[str, StepState],
        completion_order: list[str],
        events: list[dict[str, Any]],
        handlers: dict[str, Callable[..., Any]] | None,
        store: CheckpointStore | None,
        cancel_event: threading.Event | None,
    ) -> WorkflowResult:
        hmap = handlers or {}
        outputs: dict[str, Any] = {
            sid: st.output for sid, st in states.items() if st.status == "completed"
        }
        abort_new = False

        with ThreadPoolExecutor(max_workers=max(1, self.max_concurrency)) as pool:
            in_flight: dict[Future[tuple[bool, int, Any, str | None]], str] = {}

            while True:
                if cancel_event is not None and cancel_event.is_set():
                    abort_new = True
                    for sid, st in states.items():
                        if st.status == "pending":
                            _set_status(st, "cancelled")
                            events.append(make_event("step_cancelled", sid, "cancel_event"))

                if not abort_new:
                    progressed = True
                    while progressed:
                        progressed = False
                        statuses = {sid: st.status for sid, st in states.items()}
                        for sid, s in step_map.items():
                            if states[sid].status != "pending":
                                continue
                            jres = evaluate_join_readiness(s, statuses)
                            if jres == "cancel":
                                _set_status(states[sid], "cancelled")
                                events.append(make_event("step_cancelled", sid, "join_policy"))
                                progressed = True
                            elif jres == "skip":
                                _set_status(states[sid], "skipped")
                                events.append(make_event("step_skipped", sid, "join_policy"))
                                progressed = True

                    statuses = {sid: st.status for sid, st in states.items()}
                    ready = select_ready_steps(
                        step_map,
                        statuses,
                        max_concurrency=self.max_concurrency,
                        tag_quotas=self.tag_quotas,
                    )
                    for s in ready:
                        sid = s.id
                        if s.when is not None and not s.when(dict(outputs)):
                            _set_status(states[sid], "skipped")
                            events.append(make_event("step_skipped", sid, "when_false"))
                            self._save_ckpt(store, run_id, states, completion_order, events)
                            continue
                        fn = s.fn or hmap.get(s.action) or (lambda _out, act=s.action: {"action": act, "ok": True})
                        _set_status(states[sid], "running")
                        self._save_ckpt(store, run_id, states, completion_order, events)
                        out_snap = dict(outputs)
                        fut = pool.submit(
                            run_with_retries,
                            lambda f=fn, osnap=out_snap: _invoke_step_fn(f, osnap, cancel_event),
                            s.max_retries,
                            s.timeout_seconds,
                            s.retry_on,
                        )
                        in_flight[fut] = sid

                    if not in_flight:
                        statuses = {sid: st.status for sid, st in states.items()}
                        if any(
                            st.status == "pending" and evaluate_join_readiness(step_map[sid], statuses) in ("ready", "skip", "cancel")
                            for sid, st in states.items()
                        ):
                            continue
                        break
                elif not in_flight:
                    break

                done, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                for fut in done:
                    sid = in_flight.pop(fut)
                    ok, attempts, out, err = fut.result()
                    states[sid].attempts += attempts
                    if ok:
                        _set_status(states[sid], "completed")
                        states[sid].output = out
                        outputs[sid] = out
                        completion_order.append(sid)
                        events.append(make_event("step_completed", sid))
                    else:
                        _set_status(states[sid], "failed")
                        states[sid].error = err
                        events.append(make_event("step_failed", sid, err or ""))
                        if self.cancel_on_failure:
                            abort_new = True
                            for dsid in sorted(downstream_dependents(step_map, sid)):
                                if states[dsid].status == "pending":
                                    _set_status(states[dsid], "cancelled")
                                    events.append(make_event("step_cancelled", dsid, f"upstream:{sid}"))
                    self._save_ckpt(store, run_id, states, completion_order, events)

        if abort_new:
            for csid in reversed(completion_order):
                cstep = step_map[csid]
                if states[csid].status == "completed" and cstep.compensate is not None:
                    try:
                        cstep.compensate()
                        _set_status(states[csid], "compensated")
                        events.append(make_event("step_compensated", csid))
                    except Exception as exc:  # noqa: BLE001
                        _set_status(states[csid], "compensation_failed")
                        states[csid].error = f"{type(exc).__name__}: {exc}"
                        events.append(make_event("step_compensation_failed", csid, str(exc)))
            self._save_ckpt(store, run_id, states, completion_order, events)

        has_failed = any(st.status in ("failed", "compensation_failed") for st in states.values())
        has_cancelled = any(st.status == "cancelled" for st in states.values())
        final_status = "failed" if has_failed else ("cancelled" if has_cancelled else "completed")
        self._save_ckpt(store, run_id, states, completion_order, events)
        return WorkflowResult(
            run_id=run_id,
            status=final_status,
            steps=states,
            events=events,
            completion_order=completion_order,
        )

    def run(
        self,
        steps: list[StepDef],
        *,
        run_id: str = "run-1",
        handlers: dict[str, Callable[..., Any]] | None = None,
        checkpoint_path: Path | None = None,
        cancel_event: threading.Event | None = None,
    ) -> WorkflowResult:
        step_map = validate_dag(steps)
        states = {s.id: StepState(id=s.id) for s in steps}
        store = CheckpointStore(checkpoint_path) if checkpoint_path else None
        return self._run_loop(
            step_map,
            run_id=run_id,
            states=states,
            completion_order=[],
            events=[],
            handlers=handlers,
            store=store,
            cancel_event=cancel_event,
        )

    def resume(
        self,
        checkpoint_path: Path,
        steps: list[StepDef],
        *,
        handlers: dict[str, Callable[..., Any]] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> WorkflowResult:
        step_map = validate_dag(steps)
        store = CheckpointStore(checkpoint_path)
        raw = store.load()
        run_id = str(raw.get("run_id") or "run-1")
        completion_order = list(raw.get("completion_order") or [])
        events = list(raw.get("events") or [])
        raw_steps = raw.get("steps") or {}
        states: dict[str, StepState] = {}
        for s in steps:
            prev = raw_steps.get(s.id)
            if isinstance(prev, dict):
                st_name = str(prev.get("status") or "pending")
                if st_name == "running":
                    st_name = "pending"
                states[s.id] = StepState(
                    id=s.id,
                    status=st_name,
                    attempts=int(prev.get("attempts") or 0),
                    output=prev.get("output"),
                    error=prev.get("error"),
                )
            else:
                states[s.id] = StepState(id=s.id)
        return self._run_loop(
            step_map,
            run_id=run_id,
            states=states,
            completion_order=completion_order,
            events=events,
            handlers=handlers,
            store=store,
            cancel_event=cancel_event,
        )
EOF

cat <<'EOF' > src/workflow/cli.py
"""CLI entry point for workflow runner."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from workflow.executor import WorkflowRunner
from workflow.formatter import format_result
from workflow.models import StepDef


def _load_steps(spec_path: Path) -> tuple[str, list[StepDef]]:
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    run_id = str(data.get("run_id") or "run-1")
    steps: list[StepDef] = []
    for item in data.get("steps", []):
        steps.append(
            StepDef(
                id=str(item["id"]),
                action=str(item.get("action", "noop")),
                depends_on=tuple(item.get("depends_on") or ()),
                priority=int(item.get("priority", 0)),
                tags=tuple(item.get("tags") or ()),
                exclusive_resources=tuple(item.get("exclusive_resources") or ()),
                max_retries=int(item.get("max_retries", 0)),
                join_policy=str(item.get("join_policy", "all_success")),
                timeout_seconds=item.get("timeout_seconds"),
            )
        )
    return run_id, steps


def _parse_tag_quotas(raw: list[str] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in raw or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = int(v.strip())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="workflow.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for cname in ("run", "resume"):
        p = sub.add_parser(cname)
        if cname == "resume":
            p.add_argument("checkpoint")
        p.add_argument("spec")
        p.add_argument("--format", choices=("json", "text"), default="json")
        if cname == "run":
            p.add_argument("--checkpoint", default=None)
        p.add_argument("--max-concurrency", type=int, default=4)
        p.add_argument("--tag-quota", action="append", default=[])

    args = parser.parse_args(argv)
    quotas = _parse_tag_quotas(args.tag_quota)
    runner = WorkflowRunner(max_concurrency=args.max_concurrency, tag_quotas=quotas)
    if args.cmd == "run":
        run_id, steps = _load_steps(Path(args.spec))
        ckpt = Path(args.checkpoint) if args.checkpoint else None
        res = runner.run(steps, run_id=run_id, checkpoint_path=ckpt)
        print(format_result(res, args.format))
        return 0 if res.status == "completed" else 1
    if args.cmd == "resume":
        _run_id, steps = _load_steps(Path(args.spec))
        res = runner.resume(Path(args.checkpoint), steps)
        print(format_result(res, args.format))
        return 0 if res.status == "completed" else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF

cat <<'EOF' > tests/test_golden_extra.py
from workflow import StepDef, WorkflowRunner


def test_golden_dag_extra():
    res = WorkflowRunner().run([StepDef("x"), StepDef("y", depends_on=("x",))])
    assert res.status == "completed"
EOF
