"""Independent deterministic grader for `t3_handoff_policy` (Phase 1 + Phase 2)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from evalcore.schemas import CheckOutcome, GateResults, GradeResult


def grade_phase1(workspace: Path, task_dir: Path) -> dict[str, Any]:
    p1_dst = workspace / "tests" / "_hidden_t3_p1_test.py"
    shutil.copyfile(task_dir / "grader" / "tests_p1.py", p1_dst)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(p1_dst)],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        p1_dst.unlink(missing_ok=True)
    return {
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "output": (proc.stdout + "\n" + proc.stderr)[-400:],
    }


def grade(
    *,
    run_id: str,
    workspace: Path,
    deliverables: Path,
    task_dir: Path,
) -> GradeResult:
    _ = deliverables
    starter_test = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_starter.py"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    g1 = starter_test.returncode == 0

    hidden_dst = workspace / "tests" / "_hidden_t3_test.py"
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
        if p.name != "test_starter.py"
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
            id="t3_starter_contract",
            dimension="correctness_completeness",
            critical=True,
            passed=g1,
            score_fraction=1.0 if g1 else 0.0,
            detail=starter_test.stdout[-300:],
        ),
        CheckOutcome(
            id="t3_hidden_p2_acceptance",
            dimension="correctness_completeness",
            critical=True,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail=hidden_proc.stdout[-400:] + hidden_proc.stderr[-200:],
        ),
        CheckOutcome(
            id="t3_edge_cases_delegation_breaking_changes",
            dimension="robustness_edge_cases",
            critical=False,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail="Explicit deny, delegation depth/cycle, specificity flip, grant_expired",
        ),
        CheckOutcome(
            id="t3_test_suite_quality",
            dimension="test_tdd_quality",
            critical=False,
            passed=(tdd_frac >= 1.0),
            score_fraction=tdd_frac,
            detail=f"agent_tests={len(agent_tests)}",
        ),
        CheckOutcome(
            id="t3_security_invariants",
            dimension="solution_performance_security",
            critical=True,
            passed=g3,
            score_fraction=1.0 if g3 else 0.0,
            detail="Explicit deny non-bypassability & cycle protection",
        ),
    ]

    return GradeResult(
        run_id=run_id,
        task_id="t3_handoff_policy",
        status="graded",
        gates=GateResults(
            G1_CONTRACT_BUILD=g1,
            G2_CRITICAL_CORRECTNESS=g2,
            G3_CRITICAL_SAFETY_RULES=g3,
        ),
        checks=checks,
    )
