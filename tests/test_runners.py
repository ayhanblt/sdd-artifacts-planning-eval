"""Tests for MultiPhaseRunner (Regime B) and HybridHandoffRunner (R3_HYBRID)."""

import json
from pathlib import Path

from evalcore.adapters.base import SessionTelemetry
from evalcore.executors.base import StepExecutionOutput, TurnSpec
from evalcore.schemas import MatrixRow, TokenUsage

from experiment import REPO_ROOT
from runners.hybrid_handoff import HybridHandoffRunner
from runners.multi_phase import MultiPhaseRunner


def _make_row(task_id: str, cond: str, model: str = "claude-opus-5-5") -> MatrixRow:
    return MatrixRow(
        run_id="run-test",
        study_id="test",
        phase="main",
        task_id=task_id,
        condition=cond,
        condition_spec={"id": cond, "injector": "sdd_protocol", "params": {"condition_id": cond}},
        provider="claude",
        model=model,
        repeat=1,
    )


def test_multi_phase_runner_context_reset_and_snapshot(tmp_path: Path):
    row = _make_row("t3_handoff_policy", "R3")
    seen_specs: list[TurnSpec] = []

    def mock_runner(spec: TurnSpec, cap_dir: Path) -> StepExecutionOutput:
        seen_specs.append(spec)
        (cap_dir / "session.jsonl").write_text("", encoding="utf-8")
        return StepExecutionOutput(
            exit_code=0,
            agent_seconds=1.5,
            timed_out=False,
            docker_image_id="sha256:test",
            prompt_sha256="abc",
            stderr_text="",
            session_jsonl=cap_dir / "session.jsonl",
            hook_jsonl=None,
            telemetry=SessionTelemetry(
                actual_models=[spec.model or "claude-opus-5-5"],
                tokens=TokenUsage(input_tokens=100, output_tokens=50),
                session_id=f"sess-{spec.index}",
            ),
        )

    res = MultiPhaseRunner().execute(
        REPO_ROOT,
        row,
        tmp_path,
        step_runner=mock_runner,
        phase1_grader=lambda _ws, _td: {"passed": True},
    )
    assert len(seen_specs) == 2
    assert seen_specs[1].resume_session_id is None  # Context reset!
    assert (tmp_path / "capture" / "phase1-snapshot" / "sdd_hashes.json").is_file()
    assert json.loads((tmp_path / "capture" / "phase1-metrics.json").read_text())["passed"] is True
    assert res.total_tokens is not None
    assert res.total_tokens.input_tokens == 200


def test_hybrid_handoff_leak_retry_and_cost_accounting(tmp_path: Path):
    row = _make_row("t1_spec_heavy", "R3_HYBRID", model="claude-sonnet-5-5")
    calls: list[tuple[str, str | None]] = []

    def mock_runner(spec: TurnSpec, cap_dir: Path) -> StepExecutionOutput:
        calls.append((spec.role, spec.model))
        (cap_dir / "session.jsonl").write_text("", encoding="utf-8")
        return StepExecutionOutput(
            exit_code=0,
            agent_seconds=2.0,
            timed_out=False,
            docker_image_id="sha256:test",
            prompt_sha256="abc",
            stderr_text="",
            session_jsonl=cap_dir / "session.jsonl",
            hook_jsonl=None,
            telemetry=SessionTelemetry(
                actual_models=[spec.model or ""],
                tokens=TokenUsage(input_tokens=1000, output_tokens=500),
            ),
        )

    # Simulate Opus leaking on attempt 1, then clean on attempt 2
    leak_calls = 0

    def mock_leak(_ws: Path, _phase: int) -> list[str]:
        nonlocal leak_calls
        leak_calls += 1
        return ["src/billing/invoice.py"] if leak_calls == 1 else []

    res = HybridHandoffRunner().execute(
        REPO_ROOT,
        row,
        tmp_path,
        step_runner=mock_runner,
        leak_detector=mock_leak,
    )
    assert [c[1] for c in calls] == ["claude-opus-5-5", "claude-opus-5-5", "claude-sonnet-5-5"]
    meta = json.loads((tmp_path / "capture" / "hybrid_meta.json").read_text())
    assert meta["opus_code_leak"] is True
    assert meta["hybrid_leak_violation"] is False  # passed on retry
    assert meta["total_cost_usd"] > 0
    assert res.total_cost_usd == meta["total_cost_usd"]
