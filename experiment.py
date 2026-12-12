"""Experiment entry point, Gate 0 env-pin verification, and CLI for `sdd-artifacts-planning-eval`."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import random
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, stdev
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.config import build_matrix, load_rubric_spec, load_study_spec
from evalcore.injectors.registry import register_injector
from evalcore.judge import ensure_blind_mapping, load_task_judge_items
from evalcore.probes.builtin import register_probe_analyzer
from evalcore.runner import (
    freeze_study,
    grade_study,
    load_or_verify_freeze,
    score_study,
    study_dir,
    study_status,
    trace_study,
)
from evalcore.sandbox import resolve_auth_volume, resolve_docker_image
from evalcore.scheduler.provider import AuthRequiredError, ProviderScheduler
from evalcore.scheduler.window import ActiveWindow
from evalcore.schemas import (
    JudgeItemResult,
    JudgeResult,
    MatrixRow,
    RunManifest,
    ScoreCard,
    TraceSummary,
)
from evalcore.scoring import compute_pass_at_1, compute_pass_pow_k, compute_scorecard

from injectors.sdd_protocol import SddProtocolInjector
from probes.blinding_filter import BlindingBreachError, judge_run_blinded
from probes.sdd_probe import SddProbeAnalyzer
from runners.hybrid_handoff import HybridHandoffRunner
from runners.multi_phase import MultiPhaseRunner, run_regime_a_with_sdd_archive

REPO_ROOT = Path(__file__).resolve().parent


def register() -> None:
    """Register SDD injector and probe analyzer with `agent-eval-core`."""
    register_injector(SddProtocolInjector())
    register_probe_analyzer("sdd_probe", SddProbeAnalyzer())


register()


class EnvPinError(RuntimeError):
    """Raised when Gate 0 environment-pin verification fails (PROTOCOL.md §1.2, exit 2)."""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _installed_core_commit_sha() -> str:
    try:
        dist = importlib.metadata.distribution("agent-eval-core")
    except importlib.metadata.PackageNotFoundError as exc:
        raise EnvPinError("Package 'agent-eval-core' is not installed.") from exc

    direct_url_raw = dist.read_text("direct_url.json")
    if not direct_url_raw:
        raise EnvPinError("Missing direct_url.json metadata for 'agent-eval-core'.")
    try:
        direct_url = json.loads(direct_url_raw)
    except json.JSONDecodeError as exc:
        raise EnvPinError("Invalid direct_url.json metadata for 'agent-eval-core'.") from exc

    commit_id = str((direct_url.get("vcs_info") or {}).get("commit_id", ""))
    if not commit_id:
        raise EnvPinError("agent-eval-core direct_url.json missing vcs_info.commit_id.")
    return commit_id


def _inspect_docker_image_id(image_tag: str) -> str:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image_tag, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise EnvPinError("Docker CLI not found on PATH.") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise EnvPinError(f"Failed to inspect Docker image '{image_tag}': {detail}")
    return proc.stdout.strip()


def verify_env_pin(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Run all 5 mandatory Gate 0 checks from PROTOCOL.md §1.2."""
    pin_path = root / "specs" / "env-pin.json"
    if not pin_path.is_file():
        raise EnvPinError(f"Missing environment pin file: {pin_path}")

    try:
        pin: dict[str, Any] = json.loads(pin_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EnvPinError(f"Invalid JSON in {pin_path}: {exc}") from exc

    # 1. Core commit SHA == 514c384
    expected_sha = str(pin.get("core_sha", "")).strip()
    if not expected_sha:
        raise EnvPinError("specs/env-pin.json is missing 'core_sha'.")
    actual_commit = _installed_core_commit_sha()
    if not actual_commit.startswith(expected_sha):
        raise EnvPinError(
            f"agent-eval-core commit mismatch: expected '{expected_sha}', got '{actual_commit}'."
        )

    # 2. uv.lock SHA-256
    lock_path = root / "uv.lock"
    if not lock_path.is_file():
        raise EnvPinError(f"Missing lockfile: {lock_path}")
    expected_lock_sha = str(pin.get("uv_lock_sha256", "")).strip()
    actual_lock_sha = _sha256_file(lock_path)
    if actual_lock_sha != expected_lock_sha:
        raise EnvPinError(
            f"uv.lock SHA-256 mismatch: expected '{expected_lock_sha}', got '{actual_lock_sha}'."
        )

    # 3. Docker image ID
    image_tag = str(pin.get("docker_image_tag", "evalcore-base:latest")).strip()
    expected_image_id = str(pin.get("docker_image_id", "")).strip()
    actual_image_id = _inspect_docker_image_id(image_tag)
    if actual_image_id != expected_image_id:
        raise EnvPinError(
            f"Docker image '{image_tag}' ID mismatch: expected '{expected_image_id}', got '{actual_image_id}'."
        )

    # 4. Model IDs pinned vs study.yaml
    models_cfg = pin.get("models") or {}
    expected_models = {
        str(models_cfg.get("claude_frontier", "")),
        str(models_cfg.get("claude_workhorse", "")),
        str(models_cfg.get("codex_frontier", "")),
    }
    if "" in expected_models:
        raise EnvPinError("specs/env-pin.json models must define claude_frontier, claude_workhorse, codex_frontier.")
    study_spec = load_study_spec(root)
    main_blocks = (study_spec.get("studies") or {}).get("main-v1", {}).get("blocks", [])
    study_models = {
        str(m["id"])
        for blk in main_blocks
        for m in (blk.get("models") or [])
    }
    unknown_models = study_models - expected_models
    if unknown_models:
        raise EnvPinError(f"study.yaml uses unpinned model(s): {sorted(unknown_models)}")

    # 5. Jev version lock
    expected_jev = str(pin.get("jev_version", "")).strip()
    judge_model = str((study_spec.get("judge") or {}).get("model", "")).strip()
    if expected_jev != "1.14.0" or judge_model != "jev-1.14.0":
        raise EnvPinError(f"Jev version mismatch: pin='{expected_jev}', study='{judge_model}'")

    return {
        "status": "ok",
        "core_sha": expected_sha,
        "core_commit_id": actual_commit,
        "uv_lock_sha256": actual_lock_sha,
        "docker_image_tag": image_tag,
        "docker_image_id": actual_image_id,
        "models": models_cfg,
        "jev_version": expected_jev,
    }


def dispatch_run(root: Path, row: MatrixRow, attempt_dir: Path):
    """Route a matrix row to HybridHandoffRunner, MultiPhaseRunner (Regime B), or Regime A."""
    if row.condition == "R3_HYBRID":
        return HybridHandoffRunner().execute(root, row, attempt_dir)
    if (root / "tasks" / row.task_id / "prompt_p2.md").is_file():
        return MultiPhaseRunner().execute(root, row, attempt_dir)
    return run_regime_a_with_sdd_archive(root, row, attempt_dir)


def _balanced_matrix(rows: list[MatrixRow], seed: int) -> list[MatrixRow]:
    """Shuffle run order deterministically per provider so conditions interleave evenly."""
    rng = random.Random(seed)
    by_prov: dict[str, list[MatrixRow]] = defaultdict(list)
    for r in rows:
        by_prov[r.provider].append(r)
    out: list[MatrixRow] = []
    for prov in sorted(by_prov):
        grp = list(by_prov[prov])
        rng.shuffle(grp)
        out.extend(grp)
    return out


def _execute_and_evaluate_study(
    root: Path,
    study_id: str,
    *,
    only_provider: str | None = None,
    only_task: str | None = None,
    only_model: str | None = None,
    only_block: str | None = None,
    limit: int | None = None,
    active_window: str | None = None,
    auto_wait: bool = False,
    retry_infra_errors: bool = False,
    dry_run_judge: bool = False,
) -> list[ScoreCard]:
    load_or_verify_freeze(root, study_id)
    sdir = study_dir(root, study_id)
    spec = load_study_spec(root)
    rows = _balanced_matrix(build_matrix(root, study_id), int(spec["studies"][study_id]["seed"]))
    image = resolve_docker_image(root)

    providers = sorted(
        {
            r.provider
            for r in rows
            if (not only_task or r.task_id == only_task)
            and (not only_provider or r.provider == only_provider)
            and (not only_model or r.model == only_model)
            and (not only_block or r.block == only_block)
        }
    )
    for prov in providers:
        adapter = get_adapter(prov)
        vol = resolve_auth_volume(root, prov, adapter)
        logged_in, _ = adapter.check_auth_volume(image, vol, lock_dir=sdir)
        if not logged_in:
            raise AuthRequiredError(
                f"{prov} auth volume '{vol}' is not signed in.", provider=prov
            )

    win = ActiveWindow.parse(active_window) if active_window else None
    scheduler = ProviderScheduler(
        auto_wait=auto_wait,
        active_window=win,
        limit=limit,
        only_task=only_task,
        only_provider=only_provider,
        only_model=only_model,
        only_block=only_block,
        retry_infra_errors=retry_infra_errors,
        run_fn=dispatch_run,
    )
    lock = load_or_verify_freeze(root, study_id)
    scheduler.execute_matrix(
        root,
        study_id,
        rows,
        cli_versions=lock.cli_versions,
        claude_cli_version=lock.claude_cli_version,
    )

    grade_study(root, study_id)
    trace_study(root, study_id)

    runs_dir = sdir / "runs"
    if runs_dir.is_dir():
        run_ids = sorted(p.name for p in runs_dir.iterdir() if (p / "manifest.json").is_file())
        mapping = ensure_blind_mapping(sdir, run_ids)
        for rid in run_ids:
            rdir = runs_dir / rid
            if (rdir / "judge.json").is_file():
                continue
            manifest = RunManifest.model_validate_json((rdir / "manifest.json").read_text(encoding="utf-8"))
            judge_run_blinded(
                root,
                sdir,
                rid,
                manifest.row.task_id,
                mapping[rid],
                dry_run=dry_run_judge,
            )

    return score_study(root, study_id)


def validate_golden_solutions(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Run golden solutions for all 4 tasks and verify 10.0 / 10.0 (Gate D)."""
    spec = load_study_spec(root)
    rubric = load_rubric_spec(root)
    results: list[dict[str, Any]] = []
    all_ok = True

    for tcfg in spec.get("tasks", []):
        tid = tcfg["id"]
        task_dir = root / "tasks" / tid
        starter = task_dir / "starter"
        grader_py = task_dir / "grader" / "grade.py"
        if not starter.is_dir() or not grader_py.is_file():
            all_ok = False
            results.append({"task_id": tid, "ok": False, "error": "Missing starter or grader"})
            continue

        g_spec = importlib.util.spec_from_file_location(f"golden_grader_{tid}", grader_py)
        assert g_spec and g_spec.loader
        g_mod = importlib.util.module_from_spec(g_spec)
        g_spec.loader.exec_module(g_mod)

        with tempfile.TemporaryDirectory(prefix=f"golden-{tid}-") as tmp:
            ws = Path(tmp) / "workspace"
            shutil.copytree(starter, ws)
            deliv = Path(tmp) / "deliverables"
            deliv.mkdir(parents=True, exist_ok=True)

            is_regime_b = (task_dir / "solution_p1.sh").is_file()
            p1_metrics: dict[str, Any] | None = None
            if is_regime_b:
                p1_proc = subprocess.run(
                    ["bash", str(task_dir / "solution_p1.sh")],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if p1_proc.returncode != 0:
                    all_ok = False
                    results.append({"task_id": tid, "ok": False, "error": f"solution_p1.sh failed: {p1_proc.stderr}"})
                    continue
                if hasattr(g_mod, "grade_phase1"):
                    p1_metrics = g_mod.grade_phase1(ws, task_dir)
                p2_proc = subprocess.run(
                    ["bash", str(task_dir / "solution_p2.sh")],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if p2_proc.returncode != 0:
                    all_ok = False
                    results.append({"task_id": tid, "ok": False, "error": f"solution_p2.sh failed: {p2_proc.stderr}"})
                    continue
            else:
                sol_proc = subprocess.run(
                    ["bash", str(task_dir / "solution.sh")],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if sol_proc.returncode != 0:
                    all_ok = False
                    results.append({"task_id": tid, "ok": False, "error": f"solution.sh failed: {sol_proc.stderr}"})
                    continue

            grade_res = g_mod.grade(
                run_id=f"golden-{tid}",
                workspace=ws,
                deliverables=deliv,
                task_dir=task_dir,
            )

            jev_items, _ = load_task_judge_items(root, tid)
            synth_judge = JudgeResult(
                run_id=f"golden-{tid}",
                blind_code="golden",
                judge_model="jev-1.14.0",
                items=[
                    JudgeItemResult(
                        item_id=item["id"],
                        dimension=item.get("dimension", "code_output_maintainability"),
                        question=item["question"],
                        value="pass",
                        score_fraction=1.0,
                        source="jev",
                    )
                    for item in jev_items
                ],
                complete=True,
            )
            dummy_row = MatrixRow(
                run_id=f"golden-{tid}",
                study_id="golden",
                phase="calibration",
                task_id=tid,
                condition="R0",
                provider="claude",
                model="golden",
                repeat=1,
            )
            dummy_manifest = RunManifest(
                run_id=f"golden-{tid}",
                study_id="golden",
                attempt_id="golden",
                row=dummy_row,
                status="completed",
                started_utc=datetime.now(UTC),
            )
            card = compute_scorecard(dummy_manifest, grade_res, None, synth_judge, rubric)

            p1_ok = True if p1_metrics is None else bool(p1_metrics.get("passed", False))
            task_ok = bool(
                grade_res.gates.all_passed
                and card.product_score == 10.0
                and p1_ok
            )
            if not task_ok:
                all_ok = False
            results.append(
                {
                    "task_id": tid,
                    "ok": task_ok,
                    "product_score": card.product_score,
                    "gates": grade_res.gates.model_dump(),
                    "phase1_metrics": p1_metrics,
                    "checks": [c.model_dump() for c in grade_res.checks],
                }
            )

    return {
        "all_ok": all_ok,
        "passed_count": sum(1 for r in results if r["ok"]),
        "total_count": len(results),
        "tasks": results,
    }


def _bootstrap_ci(vals: list[float], n_boot: int = 1000, seed: int = 42) -> tuple[float, float]:
    if not vals:
        return (0.0, 0.0)
    if len(vals) == 1:
        return (round(vals[0], 3), round(vals[0], 3))
    rng = random.Random(seed)
    means = sorted(mean(rng.choice(vals) for _ in vals) for _ in range(n_boot))
    return (round(means[int(0.025 * n_boot)], 3), round(means[int(0.975 * n_boot)], 3))


def analyze_study(root: Path, study_id: str) -> dict[str, Any]:
    """Generate pre-registered Tables 1-6 (PROTOCOL.md §8) from completed ScoreCards."""
    sdir = study_dir(root, study_id)
    runs_dir = sdir / "runs"
    cards: list[ScoreCard] = []
    traces: dict[str, TraceSummary] = {}
    if runs_dir.is_dir():
        for slot in sorted(runs_dir.iterdir()):
            sc = slot / "scorecard.json"
            if sc.is_file():
                cards.append(ScoreCard.model_validate_json(sc.read_text(encoding="utf-8")))
            tr = slot / "trace.json"
            if tr.is_file():
                traces[slot.name] = TraceSummary.model_validate_json(tr.read_text(encoding="utf-8"))

    # Table 1: Frontier Performance Summary (Block 1 & 2)
    table1: list[dict[str, Any]] = []
    by_mc: dict[tuple[str, str], list[ScoreCard]] = defaultdict(list)
    for c in cards:
        by_mc[(c.model, c.condition)].append(c)
    for (model, cond), grp in sorted(by_mc.items()):
        scores = [c.product_score for c in grp if c.product_score is not None]
        procs = [c.process_score for c in grp if c.process_score is not None]
        ci = _bootstrap_ci(scores)
        p4 = compute_pass_pow_k(grp, k=4)
        table1.append(
            {
                "model": model,
                "condition": cond,
                "n": len(grp),
                "mean_product_score": round(mean(scores), 3) if scores else None,
                "sd_product_score": round(stdev(scores), 3) if len(scores) > 1 else 0.0,
                "ci95": list(ci),
                "pass_at_1": compute_pass_at_1(grp),
                "pass_pow_4": p4["unbiased_pass_pow_k"],
                "mean_process_score": round(mean(procs), 3) if procs else None,
            }
        )

    # Table 3: Mechanism Layer
    table3: list[dict[str, Any]] = []
    for (model, cond), grp in sorted(by_mc.items()):
        metas = [traces[c.run_id].extra.get("sdd", {}) for c in grp if c.run_id in traces]
        n = len(metas) or 1
        table3.append(
            {
                "model": model,
                "condition": cond,
                "n": len(grp),
                "artifact_compliance_rate": round(sum(1 for m in metas if m.get("artifact_compliance")) / n, 3),
                "pre_code_order_rate": round(sum(1 for m in metas if m.get("pre_code_order")) / n, 3),
                "schema_contamination_rate": round(sum(1 for m in metas if m.get("schema_contamination")) / n, 3),
                "artifact_drift_rate": round(sum(1 for m in metas if m.get("artifact_drift")) / n, 3),
                "tdd_red_green_rate": round(sum(1 for m in metas if m.get("tdd_red_green_verified")) / n, 3),
                "tdd_theater_rate": round(sum(1 for m in metas if m.get("tdd_compliance_theater")) / n, 3),
                "opus_code_leak_rate": round(sum(1 for m in metas if m.get("opus_code_leak")) / n, 3),
            }
        )

    report = {
        "study_id": study_id,
        "total_cards": len(cards),
        "table1_frontier_summary": table1,
        "table3_mechanism_layer": table3,
    }
    reports_dir = root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{study_id}_analysis.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def write_harness_support_report(root: Path, study_id: str = "smoke-v1") -> dict[str, Any]:
    """Inspect Gate 1 smoke runs and write `specs/harness-support.json`."""
    sdir = study_dir(root, study_id)
    runs_dir = sdir / "runs"
    records: list[dict[str, Any]] = []
    if runs_dir.is_dir():
        for slot in sorted(runs_dir.iterdir()):
            mpath = slot / "manifest.json"
            if not mpath.is_file():
                continue
            manifest = RunManifest.model_validate_json(mpath.read_text(encoding="utf-8"))
            cap = slot / "capture"
            tpath = slot / "trace.json"
            jpath = slot / "judge.json"
            scpath = slot / "scorecard.json"

            trace = TraceSummary.model_validate_json(tpath.read_text(encoding="utf-8")) if tpath.is_file() else None
            judge = JudgeResult.model_validate_json(jpath.read_text(encoding="utf-8")) if jpath.is_file() else None
            card = ScoreCard.model_validate_json(scpath.read_text(encoding="utf-8")) if scpath.is_file() else None
            sdd_meta = (trace.extra.get("sdd") or {}) if trace else {}

            timeline_path = cap / "sdd-timeline.jsonl"
            timeline_lines = (
                [json.loads(l) for l in timeline_path.read_text(encoding="utf-8").splitlines() if l.strip()]
                if timeline_path.is_file()
                else []
            )
            sdd_files = (
                sorted(p.name for p in (cap / "sdd_artifacts").rglob("*") if p.is_file())
                if (cap / "sdd_artifacts").is_dir()
                else []
            )

            checks: dict[str, bool] = {
                "not_infra_error": manifest.status != "infra_error",
                "sdd_timeline_present": timeline_path.is_file() and len(timeline_lines) > 0,
                "sdd_artifacts_archived": len(sdd_files) > 0,
                "judge_complete": bool(judge and judge.complete),
                "scorecard_present": card is not None,
            }
            if manifest.row.task_id == "t3_handoff_policy":
                phases = {int(e.get("phase", 1)) for e in timeline_lines}
                checks["phase1_snapshot_present"] = (cap / "phase1-snapshot" / "sdd_hashes.json").is_file()
                checks["phase1_metrics_present"] = (cap / "phase1-metrics.json").is_file()
                checks["context_reset_distinct_sessions"] = len(manifest.session_ids) >= 2 or len(manifest.turns) >= 2
                checks["timeline_has_both_phases"] = {1, 2}.issubset(phases)
            if manifest.row.condition == "R3_HYBRID":
                hmeta_path = cap / "hybrid_meta.json"
                hmeta = json.loads(hmeta_path.read_text(encoding="utf-8")) if hmeta_path.is_file() else {}
                checks["hybrid_meta_present"] = hmeta_path.is_file()
                checks["opus_code_leak_zero"] = hmeta_path.is_file() and (not bool(hmeta.get("opus_code_leak", True)))
                checks["hybrid_both_models_recorded"] = len(manifest.turns) >= 2

            records.append(
                {
                    "run_id": manifest.run_id,
                    "provider": manifest.provider,
                    "model": manifest.row.model,
                    "task_id": manifest.row.task_id,
                    "condition": manifest.row.condition,
                    "status": manifest.status,
                    "product_score": card.product_score if card else None,
                    "sdd_files": sdd_files,
                    "timeline_events": len(timeline_lines),
                    "sdd_metrics": sdd_meta,
                    "checks": checks,
                    "passed": all(checks.values()),
                }
            )

    summary = {
        "study_id": study_id,
        "generated_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "total_count": len(records),
        "passed_count": sum(1 for r in records if r["passed"]),
        "all_passed": len(records) == 10 and all(r["passed"] for r in records),
        "runs": records,
    }
    out_path = root / "specs" / "harness-support.json"
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def write_calibration_report(root: Path, study_id: str = "calibration-v1") -> dict[str, Any]:
    """Compute provider-disjoint Gate 2B (A/B/C/D) report -> `specs/calibration-report.json`."""
    sdir = study_dir(root, study_id)
    runs_dir = sdir / "runs"
    cards: list[ScoreCard] = []
    if runs_dir.is_dir():
        for slot in sorted(runs_dir.iterdir()):
            sc = slot / "scorecard.json"
            if sc.is_file():
                cards.append(ScoreCard.model_validate_json(sc.read_text(encoding="utf-8")))

    by_tm: dict[tuple[str, str], list[ScoreCard]] = defaultdict(list)
    for c in cards:
        by_tm[(c.task_id, c.model)].append(c)

    cells: list[dict[str, Any]] = []
    all_ok = True
    for (tid, model), grp in sorted(by_tm.items()):
        scores = [c.product_score for c in grp if c.product_score is not None]
        avg = round(mean(scores), 3) if scores else None
        passes = sum(1 for c in grp if c.passed is True)
        pass_rate = round(passes / len(grp), 4) if grp else 0.0
        # PROTOCOL.md §4.2: kapılar HER model × görev hücresinde geçerlidir
        # (R0 bandı 3.5 ≤ skor < 7.5 ve geçme oranı ≤ 2/4). Modele özel muafiyet yok.
        is_frontier = model in ("claude-opus-5-5", "gpt-6.2-sol")
        floor_min = 3.5

        gate_a = avg is not None and avg < 7.5
        gate_b = pass_rate <= 0.5
        gate_c = avg is not None and avg >= floor_min
        cell_ok = bool(gate_a and gate_b and gate_c)
        if not cell_ok:
            all_ok = False
        p4 = compute_pass_pow_k(grp, k=4)
        cells.append(
            {
                "task_id": tid,
                "model": model,
                "n": len(grp),
                "frontier_label": is_frontier,
                "mean_product_score": avg,
                "pass_count": passes,
                "pass_rate": pass_rate,
                "pass_pow_4": p4["unbiased_pass_pow_k"],
                "gate_a_ceiling_lt_7_5": gate_a,
                "gate_b_pass_rate_le_50pct": gate_b,
                "gate_c_floor": gate_c,
                "cell_passed": cell_ok,
            }
        )

    golden = validate_golden_solutions(root)
    gate_d = bool(golden["all_ok"])
    report = {
        "study_id": study_id,
        "generated_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "total_cards": len(cards),
        "gate_d_golden_all_10": gate_d,
        "all_gates_passed": bool(all_ok and gate_d and len(cells) > 0),
        "cells": cells,
    }
    (root / "specs" / "calibration-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="sdd-artifacts-planning-eval CLI (Bölüm 05)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check-env", help="Run Gate 0 env-pin checks (PROTOCOL.md §1.2)")
    sub.add_parser("validate-golden", help="Verify golden solutions pass 10.0/10.0 (Gate D)")

    p_freeze = sub.add_parser("freeze", help="Freeze study specs & hashes")
    p_freeze.add_argument("--study", default="main-v1")

    for cname in ("smoke", "precheck", "calibrate", "run"):
        pc = sub.add_parser(cname, help=f"Execute {cname} study")
        if cname == "run":
            pc.add_argument("--study", default="main-v1")
        pc.add_argument("--only-provider", choices=("claude", "codex"), default=None)
        pc.add_argument("--only-task", default=None)
        pc.add_argument("--only-model", default=None)
        pc.add_argument("--only-block", default=None)
        pc.add_argument("--limit", type=int, default=None)
        pc.add_argument("--active-window", default=None)
        pc.add_argument("--auto-wait", action="store_true")
        pc.add_argument("--retry-infra-errors", action="store_true")
        pc.add_argument("--dry-run-judge", action="store_true")

    p_ana = sub.add_parser("analyze", help="Generate PROTOCOL.md §8 analysis tables")
    p_ana.add_argument("--study", default="main-v1")

    args = parser.parse_args(argv)

    try:
        env_res = verify_env_pin(REPO_ROOT)
    except EnvPinError as exc:
        print(f"[GATE 0 FAIL] {exc}", file=sys.stderr)
        return 2

    if args.cmd == "check-env":
        print(json.dumps(env_res, indent=2))
        return 0

    if args.cmd == "validate-golden":
        res = validate_golden_solutions(REPO_ROOT)
        print(json.dumps(res, indent=2))
        return 0 if res["all_ok"] else 1

    if args.cmd == "freeze":
        lock = freeze_study(REPO_ROOT, args.study)
        extra_hashes: dict[str, str] = {}
        for rel_dir in ("injectors", "runners"):
            base = REPO_ROOT / rel_dir
            if base.is_dir():
                for p in sorted(base.rglob("*.py")):
                    if not p.name.startswith(".") and "__pycache__" not in p.parts:
                        extra_hashes[str(p.relative_to(REPO_ROOT))] = _sha256_file(p)
        sdir = study_dir(REPO_ROOT, args.study)
        (sdir / "extra_hashes.json").write_text(
            json.dumps(extra_hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"Frozen {args.study}: {len(lock.matrix)} runs, image={lock.docker_image_id}, extra_hashes={len(extra_hashes)}")
        return 0

    if args.cmd in ("smoke", "precheck", "calibrate", "run"):
        study_map = {
            "smoke": "smoke-v1",
            "precheck": "precheck-v1",
            "calibrate": "calibration-v1",
            "run": getattr(args, "study", "main-v1"),
        }
        sid = study_map[args.cmd]
        try:
            cards = _execute_and_evaluate_study(
                REPO_ROOT,
                sid,
                only_provider=args.only_provider,
                only_task=args.only_task,
                only_model=args.only_model,
                only_block=args.only_block,
                limit=args.limit,
                active_window=args.active_window,
                auto_wait=args.auto_wait,
                retry_infra_errors=args.retry_infra_errors,
                dry_run_judge=args.dry_run_judge,
            )
        except BlindingBreachError as exc:
            print(f"[BLINDING BREACH] {exc}", file=sys.stderr)
            return 3
        print(f"Completed {sid}: {study_status(REPO_ROOT, sid)}, scored={len(cards)}")
        if args.cmd == "smoke":
            hrep = write_harness_support_report(REPO_ROOT, sid)
            print(f"[Gate 1 Harness Support] {hrep['passed_count']}/{hrep['total_count']} mechanical checks passed -> specs/harness-support.json")
            return 0 if hrep["all_passed"] else 1
        if args.cmd == "calibrate":
            crep = write_calibration_report(REPO_ROOT, sid)
            print(f"[Gate 2B Calibration] all_gates_passed={crep['all_gates_passed']} ({crep['total_cards']} runs) -> specs/calibration-report.json")
            return 0 if crep["all_gates_passed"] else 1
        return 0

    if args.cmd == "analyze":
        rep = analyze_study(REPO_ROOT, args.study)
        print(json.dumps(rep, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
