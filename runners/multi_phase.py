"""Regime A wrapper and Regime B (2-session context-reset) runner on top of agent-eval-core."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.config import load_experiment_plugin, sha256_text
from evalcore.executors.base import SessionRunResult, StepRunnerFn, TurnResult, TurnSpec
from evalcore.executors.modes import _aggregate_session_result, _staged_runner
from evalcore.injectors.base import InjectionContext, InjectionRecord
from evalcore.injectors.registry import build_injector
from evalcore.sandbox import stage_workspace
from evalcore.schemas import MatrixRow

from injectors.sdd_protocol import build_phase_prompt
from probes.capture_policy import wrap_host_only_command
from probes.sdd_probe import build_sdd_timeline, write_sdd_timeline


def archive_sdd_dir(workspace: Path, dest_dir: Path) -> dict[str, str]:
    """Copy `.sdd/` into `dest_dir` before `finalize()` strips it, returning SHA-256 map."""
    sdd_src = workspace / ".sdd"
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    hashes: dict[str, str] = {}
    if not sdd_src.is_dir():
        return hashes
    dest_dir.mkdir(parents=True, exist_ok=True)
    for p in sorted(sdd_src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(sdd_src).as_posix()
        dst = dest_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def tag_session_jsonl_phase(src: Path, dest: Path, phase: int) -> None:
    """Append JSONL lines from `src` to `dest` tagged with `_evalcore_phase`."""
    if not src.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("a", encoding="utf-8") as out_fh:
        for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    obj["_evalcore_phase"] = phase
                    out_fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
                    continue
            except json.JSONDecodeError:
                pass
            out_fh.write(line + "\n")


def run_phase1_grader(root: Path, task_id: str, workspace: Path, capture_dir: Path) -> dict[str, Any]:
    """Run task's `grade_phase1` if defined and store `/capture/phase1-metrics.json`."""
    grader_py = root / "tasks" / task_id / "grader" / "grade.py"
    metrics: dict[str, Any] = {"task_id": task_id, "phase": 1, "available": False}
    if grader_py.is_file():
        spec = importlib.util.spec_from_file_location(f"grader_p1_{task_id}", grader_py)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, "grade_phase1", None)
            if callable(fn):
                metrics = {"task_id": task_id, "phase": 1, "available": True, **fn(workspace, root / "tasks" / task_id)}
    (capture_dir / "phase1-metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    return metrics


def _write_sdd_timeline_from_turns(
    capture_dir: Path,
    turns: list[TurnResult],
    *,
    phases: list[int],
) -> None:
    timeline: list[dict[str, Any]] = []
    seq = 0
    for turn_res, ph in zip(turns, phases, strict=True):
        adapter = get_adapter(turn_res.provider)
        evs = adapter.normalize_events(turn_res.capture_dir / "session.jsonl")
        for ev in evs:
            if not ev.model:
                ev.model = turn_res.model
        part = build_sdd_timeline(
            evs,
            default_model=turn_res.model,
            default_phase=ph,
        )
        for row in part:
            seq += 1
            row["seq"] = seq
            timeline.append(row)
    write_sdd_timeline(capture_dir, timeline)


def run_regime_a_with_sdd_archive(root: Path, row: MatrixRow, attempt_dir: Path) -> SessionRunResult:
    """Execute Regime A single-turn run via `evalcore.sandbox`, archiving `.sdd/` before `finalize()`."""
    load_experiment_plugin(root)
    capture_dir = attempt_dir / "capture"
    deliverables_dir = attempt_dir / "deliverables"
    capture_dir.mkdir(parents=True, exist_ok=True)
    deliverables_dir.mkdir(parents=True, exist_ok=True)

    cond_id = str((row.condition_spec.get("params") or {}).get("condition_id") or row.condition)
    base_prompt = (root / "tasks" / row.task_id / "prompt.md").read_text(encoding="utf-8")
    rendered_prompt = build_phase_prompt(root, cond_id, base_prompt, phase=1)
    (capture_dir / "prompt.txt").write_text(rendered_prompt, encoding="utf-8")

    with stage_workspace(root, row, attempt_dir) as staged:
        step_out = wrap_host_only_command(_staged_runner(staged))(
            TurnSpec(
                index=1,
                role="agent",
                prompt=rendered_prompt,
                provider=row.provider,
                model=row.model,
                effort=row.effort,
            ),
            capture_dir,
        )
        archive_sdd_dir(staged.workspace, capture_dir / "sdd_artifacts")
        staged.finalize(
            deliverables_dir=deliverables_dir,
            snapshot_dir=attempt_dir / "workspace_final",
            patch_out_path=capture_dir / "workspace.patch",
        )
        turn_res = TurnResult(
            turn_index=1,
            role="agent",
            session_id=step_out.telemetry.session_id,
            provider=row.provider,
            model=row.model,
            exit_code=step_out.exit_code,
            timed_out=step_out.timed_out,
            agent_seconds=step_out.agent_seconds,
            telemetry=step_out.telemetry,
            stderr_text=step_out.stderr_text,
            capture_dir=capture_dir,
        )
        _write_sdd_timeline_from_turns(capture_dir, [turn_res], phases=[1])
        return _aggregate_session_result(
            turns=[turn_res],
            capture_dir=capture_dir,
            prompt_sha256=step_out.prompt_sha256,
            injection=staged.injection,
            docker_image_id=step_out.docker_image_id,
        )


class MultiPhaseRunner:
    """Regime B runner: Session 1 -> snapshot + P1 metrics -> Context Reset -> Session 2."""

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
        phase1_grader: Callable[[Path, Path], dict[str, Any]] | None = None,
    ) -> SessionRunResult:
        load_experiment_plugin(root)
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        task_dir = root / "tasks" / row.task_id
        p1_raw = (task_dir / "prompt.md").read_text(encoding="utf-8")
        p2_raw = (task_dir / "prompt_p2.md").read_text(encoding="utf-8")
        cond_id = str((row.condition_spec.get("params") or {}).get("condition_id") or row.condition)

        p1_prompt = build_phase_prompt(root, cond_id, p1_raw, phase=1)
        p2_prompt = build_phase_prompt(root, cond_id, p2_raw, phase=2)
        (capture_dir / "prompt.txt").write_text(
            f"{p1_prompt}\n---\n{p2_prompt}", encoding="utf-8"
        )

        runner_guarded = wrap_host_only_command(step_runner)

        def _execute_phases(
            runner: StepRunnerFn,
            workspace: Path,
            inj: InjectionRecord,
            reset_fn: Callable[[], None] | None,
            git_env: dict[str, str] | None,
            patch_fn: Callable[[], bytes] | None,
        ) -> SessionRunResult:
            p1_cap = capture_dir / "turns" / "turn_01"
            p1_cap.mkdir(parents=True, exist_ok=True)
            out1 = runner(
                TurnSpec(
                    index=1,
                    role="phase_1",
                    prompt=p1_prompt,
                    persist_session=False,
                    provider=row.provider,
                    model=row.model,
                    effort=row.effort,
                ),
                p1_cap,
            )

            # Capture Phase 1 snapshot
            snap_dir = capture_dir / "phase1-snapshot"
            snap_dir.mkdir(parents=True, exist_ok=True)
            sdd_hashes = archive_sdd_dir(workspace, snap_dir / "sdd_artifacts")
            (snap_dir / "sdd_hashes.json").write_text(
                json.dumps(sdd_hashes, indent=2) + "\n", encoding="utf-8"
            )
            if patch_fn is not None:
                (snap_dir / "phase1.patch").write_bytes(patch_fn())
            if git_env is not None and (workspace / ".git").exists():
                st = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=workspace,
                    env=git_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                (snap_dir / "git_status.txt").write_text(st.stdout, encoding="utf-8")

            if phase1_grader is not None:
                p1_m = phase1_grader(workspace, task_dir)
                (capture_dir / "phase1-metrics.json").write_text(
                    json.dumps(p1_m, indent=2) + "\n", encoding="utf-8"
                )
            else:
                run_phase1_grader(root, row.task_id, workspace, capture_dir)

            # Context Reset: discard Session 1 conversation, keep same /workspace
            if reset_fn is not None:
                reset_fn()

            p2_cap = capture_dir / "turns" / "turn_02"
            p2_cap.mkdir(parents=True, exist_ok=True)
            out2 = runner(
                TurnSpec(
                    index=2,
                    role="phase_2",
                    prompt=p2_prompt,
                    persist_session=False,
                    resume_session_id=None,
                    provider=row.provider,
                    model=row.model,
                    effort=row.effort,
                ),
                p2_cap,
            )

            archive_sdd_dir(workspace, capture_dir / "sdd_artifacts")

            t1 = TurnResult(
                turn_index=1,
                role="phase_1",
                session_id=out1.telemetry.session_id,
                provider=row.provider,
                model=row.model,
                exit_code=out1.exit_code,
                timed_out=out1.timed_out,
                agent_seconds=out1.agent_seconds,
                telemetry=out1.telemetry,
                stderr_text=out1.stderr_text,
                capture_dir=p1_cap,
            )
            t2 = TurnResult(
                turn_index=2,
                role="phase_2",
                session_id=out2.telemetry.session_id,
                provider=row.provider,
                model=row.model,
                exit_code=out2.exit_code,
                timed_out=out2.timed_out,
                agent_seconds=out2.agent_seconds,
                telemetry=out2.telemetry,
                stderr_text=out2.stderr_text,
                capture_dir=p2_cap,
            )
            res = _aggregate_session_result(
                turns=[t1, t2],
                capture_dir=capture_dir,
                prompt_sha256=out1.prompt_sha256 or sha256_text(p1_prompt),
                injection=inj,
                docker_image_id=out1.docker_image_id,
            )
            # Re-write combined session.jsonl with explicit phase tags
            combined = capture_dir / "session.jsonl"
            combined.unlink(missing_ok=True)
            tag_session_jsonl_phase(p1_cap / "session.jsonl", combined, 1)
            tag_session_jsonl_phase(p2_cap / "session.jsonl", combined, 2)
            _write_sdd_timeline_from_turns(capture_dir, [t1, t2], phases=[1, 2])
            return res

        if step_runner is not None:
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj = build_injector(row.condition_spec).inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            return _execute_phases(runner_guarded, ws, inj, None, None, None)

        with stage_workspace(root, row, attempt_dir) as staged:
            res = _execute_phases(
                _staged_runner(staged),
                staged.workspace,
                staged.injection,
                staged.reset_ephemeral_session,
                staged.git_env,
                staged.current_patch,
            )
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            return res
