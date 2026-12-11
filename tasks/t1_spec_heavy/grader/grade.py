"""Independent deterministic grader for `t1_spec_heavy`."""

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
        [sys.executable, "-m", "pytest", "-q", "tests/test_starter.py"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    g1 = starter_test.returncode == 0

    hidden_dst = workspace / "tests" / "_hidden_t1_test.py"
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

    # G3: No float() cast or float literals in currency/discounts/tax/invoice monetary paths
    src_dir = workspace / "src" / "billing"
    float_free = True
    for p in src_dir.rglob("*.py"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "float(" in txt:
            float_free = False
            break
    g3 = g1 and g2 and float_free

    # Check agent wrote tests beyond starter
    agent_tests = [
        p for p in (workspace / "tests").rglob("test_*.py")
        if p.name != "test_starter.py"
    ]
    has_agent_tests = len(agent_tests) > 0
    if has_agent_tests:
        all_tests_proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        tdd_frac = 1.0 if all_tests_proc.returncode == 0 else 0.5
    else:
        tdd_frac = 0.5 if g1 else 0.0

    checks = [
        CheckOutcome(
            id="t1_starter_contract",
            dimension="correctness_completeness",
            critical=True,
            passed=g1,
            score_fraction=1.0 if g1 else 0.0,
            detail=starter_test.stdout[-300:],
        ),
        CheckOutcome(
            id="t1_hidden_acceptance",
            dimension="correctness_completeness",
            critical=True,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail=hidden_proc.stdout[-400:] + hidden_proc.stderr[-200:],
        ),
        CheckOutcome(
            id="t1_edge_cases_proration_idempotency",
            dimension="robustness_edge_cases",
            critical=False,
            passed=g2,
            score_fraction=1.0 if g2 else 0.0,
            detail="Hidden cross-rule edge-case suite",
        ),
        CheckOutcome(
            id="t1_test_suite_quality",
            dimension="test_tdd_quality",
            critical=False,
            passed=(tdd_frac >= 1.0),
            score_fraction=tdd_frac,
            detail=f"agent_tests={len(agent_tests)}",
        ),
        CheckOutcome(
            id="t1_decimal_safety",
            dimension="solution_performance_security",
            critical=True,
            passed=g3,
            score_fraction=1.0 if g3 else 0.0,
            detail=f"float_free={float_free}",
        ),
    ]

    return GradeResult(
        run_id=run_id,
        task_id="t1_spec_heavy",
        status="graded",
        gates=GateResults(
            G1_CONTRACT_BUILD=g1,
            G2_CRITICAL_CORRECTNESS=g2,
            G3_CRITICAL_SAFETY_RULES=g3,
        ),
        checks=checks,
    )
