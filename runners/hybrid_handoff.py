"""R3_HYBRID runner: Opus (.sdd/ only, leak-checked) -> Sonnet (code) in Regime A & B."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evalcore.config import estimate_api_equivalent_cost, load_experiment_plugin, sha256_text
from evalcore.executors.base import SessionRunResult, StepRunnerFn, TurnResult, TurnSpec
from evalcore.executors.modes import _aggregate_session_result, _staged_runner
from evalcore.injectors.base import InjectionContext, InjectionRecord
from evalcore.injectors.registry import build_injector
from evalcore.sandbox import stage_workspace
from evalcore.schemas import MatrixRow, TokenUsage

from injectors.sdd_protocol import build_phase_prompt
from probes.capture_policy import wrap_host_only_command
from runners.multi_phase import (
    _write_sdd_timeline_from_turns,
    archive_sdd_dir,
    run_phase1_grader,
    tag_session_jsonl_phase,
)


def _git_changed_files(workspace: Path, git_env: dict[str, str] | None) -> set[str]:
    if not (workspace / ".git").exists():
        return set()
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=workspace,
        env=git_env,
        capture_output=True,
        text=True,
        check=False,
    )
    changed: set[str] = set()
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        norm = rel.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        changed.add(norm)
    return changed


def _is_outside_sdd(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return not (norm == ".sdd" or norm.startswith(".sdd/"))


def _reset_workspace_to_checkpoint(
    workspace: Path,
    checkpoint_dir: Path | None,
    git_env: dict[str, str] | None,
) -> None:
    if checkpoint_dir is not None and checkpoint_dir.is_dir():
        for p in list(workspace.iterdir()):
            if p.name == ".git":
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
        for p in checkpoint_dir.iterdir():
            dst = workspace / p.name
            if p.is_dir():
                shutil.copytree(p, dst)
            else:
                shutil.copyfile(p, dst)
        return
    if (workspace / ".git").exists():
        subprocess.run(["git", "checkout", "--", "."], cwd=workspace, env=git_env, check=False)
        subprocess.run(["git", "clean", "-fd"], cwd=workspace, env=git_env, check=False)


class HybridHandoffRunner:
    """Executes R3_HYBRID (Opus .sdd/ -> Sonnet code) with mechanical `opus_code_leak` gate."""

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
        leak_detector: Callable[[Path, int], list[str]] | None = None,
        phase1_grader: Callable[[Path, Path], dict[str, Any]] | None = None,
    ) -> SessionRunResult:
        load_experiment_plugin(root)
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        params = dict(row.condition_spec.get("params") or {})
        phase_a_model = str(params.get("phase_a_model") or "claude-opus-5-5")
        phase_b_model = str(params.get("phase_b_model") or "claude-sonnet-5-5")

        task_dir = root / "tasks" / row.task_id
        p1_raw = (task_dir / "prompt.md").read_text(encoding="utf-8")
        p2_file = task_dir / "prompt_p2.md"
        is_regime_b = p2_file.is_file()
        p2_raw = p2_file.read_text(encoding="utf-8") if is_regime_b else ""

        def _detect_leak(
            workspace: Path,
            pre_changed: set[str],
            git_env: dict[str, str] | None,
            phase_num: int,
        ) -> list[str]:
            if leak_detector is not None:
                return leak_detector(workspace, phase_num)
            post_changed = _git_changed_files(workspace, git_env)
            newly_touched = post_changed - pre_changed
            return sorted(f for f in newly_touched if _is_outside_sdd(f))

        def _run_opus_phase_a(
            runner: StepRunnerFn,
            workspace: Path,
            prompt_text: str,
            turn_idx: int,
            phase_num: int,
            cap_subdir: Path,
            git_env: dict[str, str] | None,
            checkpoint_dir: Path | None,
        ) -> tuple[TurnResult, bool, bool, list[str]]:
            pre_changed = _git_changed_files(workspace, git_env)
            any_leak = False
            violation = False
            leaked_files: list[str] = []

            for attempt in (1, 2):
                acap = cap_subdir / f"attempt_{attempt}"
                acap.mkdir(parents=True, exist_ok=True)
                out = runner(
                    TurnSpec(
                        index=turn_idx,
                        role=f"phase_{phase_num}a_opus_sdd",
                        prompt=prompt_text,
                        persist_session=False,
                        provider="claude",
                        model=phase_a_model,
                        effort=row.effort,
                    ),
                    acap,
                )
                leaks = _detect_leak(workspace, pre_changed, git_env, phase_num)
                if not leaks:
                    return (
                        TurnResult(
                            turn_index=turn_idx,
                            role=f"phase_{phase_num}a_opus_sdd",
                            session_id=out.telemetry.session_id,
                            provider="claude",
                            model=phase_a_model,
                            exit_code=out.exit_code,
                            timed_out=out.timed_out,
                            agent_seconds=out.agent_seconds,
                            telemetry=out.telemetry,
                            stderr_text=out.stderr_text,
                            capture_dir=acap,
                        ),
                        any_leak,
                        False,
                        leaked_files,
                    )
                any_leak = True
                leaked_files = leaks
                if attempt == 1:
                    _reset_workspace_to_checkpoint(workspace, checkpoint_dir, git_env)
                else:
                    violation = True
                    return (
                        TurnResult(
                            turn_index=turn_idx,
                            role=f"phase_{phase_num}a_opus_sdd",
                            session_id=out.telemetry.session_id,
                            provider="claude",
                            model=phase_a_model,
                            exit_code=out.exit_code,
                            timed_out=out.timed_out,
                            agent_seconds=out.agent_seconds,
                            telemetry=out.telemetry,
                            stderr_text=out.stderr_text,
                            capture_dir=acap,
                        ),
                        any_leak,
                        violation,
                        leaked_files,
                    )
            raise RuntimeError("Unreachable")

        def _execute_hybrid(
            runner: StepRunnerFn,
            workspace: Path,
            inj: InjectionRecord,
            reset_fn: Callable[[], None] | None,
            git_env: dict[str, str] | None,
            patch_fn: Callable[[], bytes] | None,
        ) -> SessionRunResult:
            turns: list[TurnResult] = []
            turn_phases: list[int] = []
            opus_leak_any = False
            hybrid_violation = False
            leak_details: list[dict[str, Any]] = []

            # Phase 1A (Opus .sdd/)
            p1a_prompt = build_phase_prompt(root, "R3_HYBRID", p1_raw, phase=1, hybrid_role="phase_a")
            (capture_dir / "prompt.txt").write_text(p1a_prompt, encoding="utf-8")
            t1a, l1, v1, lf1 = _run_opus_phase_a(
                runner,
                workspace,
                p1a_prompt,
                1,
                1,
                capture_dir / "stages" / "phase_1a",
                git_env,
                None,
            )
            turns.append(t1a)
            turn_phases.append(1)
            opus_leak_any = opus_leak_any or l1
            hybrid_violation = hybrid_violation or v1
            if l1:
                leak_details.append({"phase": 1, "leaked_files": lf1, "violation": v1})

            if reset_fn is not None:
                reset_fn()

            # Phase 1B (Sonnet code)
            p1b_prompt = build_phase_prompt(root, "R3_HYBRID", p1_raw, phase=1, hybrid_role="phase_b")
            p1b_cap = capture_dir / "stages" / "phase_1b"
            p1b_cap.mkdir(parents=True, exist_ok=True)
            out1b = runner(
                TurnSpec(
                    index=2,
                    role="phase_1b_sonnet_code",
                    prompt=p1b_prompt,
                    persist_session=False,
                    provider="claude",
                    model=phase_b_model,
                    effort=row.effort,
                ),
                p1b_cap,
            )
            turns.append(
                TurnResult(
                    turn_index=2,
                    role="phase_1b_sonnet_code",
                    session_id=out1b.telemetry.session_id,
                    provider="claude",
                    model=phase_b_model,
                    exit_code=out1b.exit_code,
                    timed_out=out1b.timed_out,
                    agent_seconds=out1b.agent_seconds,
                    telemetry=out1b.telemetry,
                    stderr_text=out1b.stderr_text,
                    capture_dir=p1b_cap,
                )
            )
            turn_phases.append(1)

            if is_regime_b:
                # Snapshot Phase 1 & run Phase 1 grader
                snap_dir = capture_dir / "phase1-snapshot"
                snap_dir.mkdir(parents=True, exist_ok=True)
                sdd_hashes = archive_sdd_dir(workspace, snap_dir / "sdd_artifacts")
                (snap_dir / "sdd_hashes.json").write_text(
                    json.dumps(sdd_hashes, indent=2) + "\n", encoding="utf-8"
                )
                ws_ckpt = snap_dir / "workspace_checkpoint"
                shutil.copytree(
                    workspace,
                    ws_ckpt,
                    ignore=shutil.ignore_patterns(".git", "__pycache__"),
                )
                if patch_fn is not None:
                    (snap_dir / "phase1.patch").write_bytes(patch_fn())
                if phase1_grader is not None:
                    p1_m = phase1_grader(workspace, task_dir)
                    (capture_dir / "phase1-metrics.json").write_text(
                        json.dumps(p1_m, indent=2) + "\n", encoding="utf-8"
                    )
                else:
                    run_phase1_grader(root, row.task_id, workspace, capture_dir)

                if reset_fn is not None:
                    reset_fn()

                # Phase 2A (Opus .sdd/ update)
                p2a_prompt = build_phase_prompt(root, "R3_HYBRID", p2_raw, phase=2, hybrid_role="phase_a")
                t2a, l2, v2, lf2 = _run_opus_phase_a(
                    runner,
                    workspace,
                    p2a_prompt,
                    3,
                    2,
                    capture_dir / "stages" / "phase_2a",
                    git_env,
                    ws_ckpt,
                )
                turns.append(t2a)
                turn_phases.append(2)
                opus_leak_any = opus_leak_any or l2
                hybrid_violation = hybrid_violation or v2
                if l2:
                    leak_details.append({"phase": 2, "leaked_files": lf2, "violation": v2})

                if reset_fn is not None:
                    reset_fn()

                # Phase 2B (Sonnet code)
                p2b_prompt = build_phase_prompt(root, "R3_HYBRID", p2_raw, phase=2, hybrid_role="phase_b")
                p2b_cap = capture_dir / "stages" / "phase_2b"
                p2b_cap.mkdir(parents=True, exist_ok=True)
                out2b = runner(
                    TurnSpec(
                        index=4,
                        role="phase_2b_sonnet_code",
                        prompt=p2b_prompt,
                        persist_session=False,
                        provider="claude",
                        model=phase_b_model,
                        effort=row.effort,
                    ),
                    p2b_cap,
                )
                turns.append(
                    TurnResult(
                        turn_index=4,
                        role="phase_2b_sonnet_code",
                        session_id=out2b.telemetry.session_id,
                        provider="claude",
                        model=phase_b_model,
                        exit_code=out2b.exit_code,
                        timed_out=out2b.timed_out,
                        agent_seconds=out2b.agent_seconds,
                        telemetry=out2b.telemetry,
                        stderr_text=out2b.stderr_text,
                        capture_dir=p2b_cap,
                    )
                )
                turn_phases.append(2)

            archive_sdd_dir(workspace, capture_dir / "sdd_artifacts")

            # Separate + combined accounting
            opus_tokens = TokenUsage()
            sonnet_tokens = TokenUsage()
            opus_secs = 0.0
            sonnet_secs = 0.0
            for t in turns:
                if t.model == phase_a_model:
                    opus_secs += t.agent_seconds
                    if t.telemetry.tokens:
                        opus_tokens = opus_tokens.add(t.telemetry.tokens)
                else:
                    sonnet_secs += t.agent_seconds
                    if t.telemetry.tokens:
                        sonnet_tokens = sonnet_tokens.add(t.telemetry.tokens)

            opus_cost = estimate_api_equivalent_cost(root, phase_a_model, opus_tokens) or 0.0
            sonnet_cost = estimate_api_equivalent_cost(root, phase_b_model, sonnet_tokens) or 0.0
            total_cost = round(opus_cost + sonnet_cost, 6)

            hybrid_meta = {
                "phase_a_model": phase_a_model,
                "phase_b_model": phase_b_model,
                "opus_code_leak": opus_leak_any,
                "hybrid_leak_violation": hybrid_violation,
                "leak_details": leak_details,
                "opus_seconds": round(opus_secs, 3),
                "sonnet_seconds": round(sonnet_secs, 3),
                "opus_tokens": opus_tokens.model_dump(),
                "sonnet_tokens": sonnet_tokens.model_dump(),
                "opus_cost_usd": round(opus_cost, 6),
                "sonnet_cost_usd": round(sonnet_cost, 6),
                "total_cost_usd": total_cost,
            }
            (capture_dir / "hybrid_meta.json").write_text(
                json.dumps(hybrid_meta, indent=2) + "\n", encoding="utf-8"
            )

            res = _aggregate_session_result(
                turns=turns,
                capture_dir=capture_dir,
                prompt_sha256=sha256_text(p1a_prompt),
                injection=inj,
                docker_image_id=turns[0].capture_dir.name if False else None,
            )
            res.total_cost_usd = total_cost
            res.extra["hybrid_meta"] = hybrid_meta

            combined = capture_dir / "session.jsonl"
            combined.unlink(missing_ok=True)
            for t, ph in zip(turns, turn_phases, strict=True):
                tag_session_jsonl_phase(t.capture_dir / "session.jsonl", combined, ph)
            _write_sdd_timeline_from_turns(capture_dir, turns, phases=turn_phases)
            return res

        if step_runner is not None:
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj = build_injector(row.condition_spec).inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            return _execute_hybrid(wrap_host_only_command(step_runner), ws, inj, None, None, None)

        with stage_workspace(root, row, attempt_dir) as staged:
            res = _execute_hybrid(
                _staged_runner(staged),
                staged.workspace,
                staged.injection,
                staged.reset_ephemeral_session,
                staged.git_env,
                staged.current_patch,
            )
            res.docker_image_id = staged.image_id
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            return res
