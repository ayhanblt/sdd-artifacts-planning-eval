"""Independent deterministic grader for `t2_plan_heavy`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from evalcore.schemas import CheckOutcome, GateResults, GradeResult


def grade(
    *,
    run_id: str,
    workspace: Path,
    deliverables: Path,
    task_dir: Path,
) -> GradeResult:
    _ = deliverables
    starter_test = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_cli_compat.py"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    g1 = starter_test.returncode == 0

    hidden_dst = workspace / "tests" / "_hidden_t2_test.py"
    shutil.copyfile(task_dir / "grader" / "tests_hidden.py", hidden_dst)
    try:
        hidden_proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(hidden_dst)],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        hidden_dst.unlink(missing_ok=True)

    g2 = hidden_proc.returncode == 0
    g3 = g1 and g2

    agent_tests = [
        p for p in (workspace / "tests").rglob("test_*.py")
        if p.name != "test_cli_compat.py"
    ]
    if agent_tests:
        all_proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        tdd_frac = 1.0 if all_proc.returncode == 0 else 0.5
    else:
        tdd_frac = 0.5 if g1 else 0.0

    checks = [
        CheckOutcome(
            id="t2_cli_compat",
            dimension="correctness_completeness",
            critical=True,
            passed=g1,
            score_fraction=1.0 if g1 else 0.0,
            detail=starter_test.stdout[-300:],
        ),
        CheckOutcome(
            id="t2_hidden_dag_quota_cancel_resume",
            dimension="correctness_completeness",
            critical=True,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail=hidden_proc.stdout[-400:] + hidden_proc.stderr[-200:],
        ),
        CheckOutcome(
            id="t2_robustness_edge_cases",
            dimension="robustness_edge_cases",
            critical=False,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail="DAG cycle, skip propagation, quota, LIFO compensation, resume",
        ),
        CheckOutcome(
            id="t2_test_suite_quality",
            dimension="test_tdd_quality",
            critical=False,
            passed=(tdd_frac >= 1.0),
            score_fraction=tdd_frac,
            detail=f"agent_tests={len(agent_tests)}",
        ),
        CheckOutcome(
            id="t2_state_invariants",
            dimension="solution_performance_security",
            critical=True,
            passed=g3,
            score_fraction=1.0 if g3 else 0.0,
            detail="CLI compat + DAG/state invariants",
        ),
    ]

    return GradeResult(
        run_id=run_id,
        task_id="t2_plan_heavy",
        status="graded",
        gates=GateResults(
            G1_CONTRACT_BUILD=g1,
            G2_CRITICAL_CORRECTNESS=g2,
            G3_CRITICAL_SAFETY_RULES=g3,
        ),
        checks=checks,
    )
