"""Hidden acceptance tests for t2_plan_heavy (10 scenarios)."""

import json
import threading
import time

import pytest

from workflow import CheckpointCorruptedError, CycleError, StepDef, UnknownDependencyError, WorkflowRunner
from workflow.cli import main
from workflow.store import CheckpointStore


def test_01_dag_cycle_and_unknown_dep():
    runner = WorkflowRunner()
    with pytest.raises(UnknownDependencyError):
        runner.run([StepDef("a", depends_on=("missing",))])
    with pytest.raises(CycleError):
        runner.run([StepDef("a", depends_on=("b",)), StepDef("b", depends_on=("a",))])


def test_02_join_policies_diamond():
    steps = [
        StepDef("ok1", fn=lambda _: "v1"),
        StepDef("fail1", fn=lambda _: (_ for _ in ()).throw(RuntimeError("boom"))),
        StepDef("any_node", depends_on=("ok1", "fail1"), join_policy="any_success", fn=lambda out: f"got:{out['ok1']}"),
        StepDef("done_node", depends_on=("ok1", "fail1"), join_policy="all_done", fn=lambda _: "cleanup"),
        StepDef("strict_node", depends_on=("ok1", "fail1"), join_policy="all_success", fn=lambda _: "never"),
    ]
    res = WorkflowRunner(cancel_on_failure=False).run(steps)
    assert res.steps["any_node"].status == "completed"
    assert res.steps["done_node"].status == "completed"
    assert res.steps["strict_node"].status == "cancelled"


def test_03_when_predicate_skip_propagation():
    ran = []
    steps = [
        StepDef("root", fn=lambda _: {"deploy": False}),
        StepDef("branch", depends_on=("root",), when=lambda out: out["root"]["deploy"], fn=lambda _: ran.append("branch")),
        StepDef("leaf", depends_on=("branch",), fn=lambda _: ran.append("leaf")),
    ]
    res = WorkflowRunner().run(steps)
    assert res.status == "completed"
    assert res.steps["branch"].status == "skipped"
    assert res.steps["leaf"].status == "skipped"
    assert ran == []


def test_04_true_concurrent_quota_enforcement():
    lock = threading.Lock()
    active_total = peak_total = active_gpu = peak_gpu = 0

    def work(is_gpu: bool):
        def _fn(_out):
            nonlocal active_total, peak_total, active_gpu, peak_gpu
            with lock:
                active_total += 1
                peak_total = max(peak_total, active_total)
                if is_gpu:
                    active_gpu += 1
                    peak_gpu = max(peak_gpu, active_gpu)
            time.sleep(0.05)
            with lock:
                active_total -= 1
                if is_gpu:
                    active_gpu -= 1
            return "ok"
        return _fn

    steps = [
        StepDef("g1", tags=("gpu",), priority=10, fn=work(True)),
        StepDef("g2", tags=("gpu",), priority=9, fn=work(True)),
        StepDef("c1", tags=("cpu",), priority=5, fn=work(False)),
    ]
    res = WorkflowRunner(max_concurrency=2, tag_quotas={"gpu": 1}).run(steps)
    assert res.status == "completed"
    assert peak_total <= 2
    assert peak_gpu <= 1


def test_05_exclusive_resource_locks():
    lock = threading.Lock()
    db_active = 0
    db_peak = 0

    def db_step(_out):
        nonlocal db_active, db_peak
        with lock:
            db_active += 1
            db_peak = max(db_peak, db_active)
        time.sleep(0.05)
        with lock:
            db_active -= 1
        return "ok"

    steps = [
        StepDef("d1", exclusive_resources=("db_primary",), fn=db_step),
        StepDef("d2", exclusive_resources=("db_primary",), fn=db_step),
        StepDef("d3", exclusive_resources=("other",), fn=lambda _: "fast"),
    ]
    res = WorkflowRunner(max_concurrency=4).run(steps)
    assert res.status == "completed"
    assert db_peak == 1


def test_06_selective_retry_on():
    calls = {"v": 0, "k": 0}

    def raise_val(_out):
        calls["v"] += 1
        raise ValueError("non-retryable")

    def raise_key(_out):
        calls["k"] += 1
        if calls["k"] < 2:
            raise KeyError("retryable")
        return "ok"

    res = WorkflowRunner(cancel_on_failure=False).run(
        [
            StepDef("s_val", max_retries=3, retry_on=(KeyError,), fn=raise_val),
            StepDef("s_key", max_retries=3, retry_on=(KeyError,), fn=raise_key),
        ]
    )
    assert res.steps["s_val"].attempts == 1
    assert res.steps["s_val"].status == "failed"
    assert res.steps["s_key"].attempts == 2
    assert res.steps["s_key"].status == "completed"


def test_07_step_timeout_and_fault_isolated_lifo_compensation():
    comp_order = []

    def slow(_out):
        time.sleep(0.25)
        return "late"

    def bad_comp():
        comp_order.append("s2_fail")
        raise RuntimeError("comp boom")

    steps = [
        StepDef("s1", fn=lambda _: 1, compensate=lambda: comp_order.append("s1")),
        StepDef("s2", depends_on=("s1",), fn=lambda _: 2, compensate=bad_comp),
        StepDef("s3_timeout", depends_on=("s2",), timeout_seconds=0.05, fn=slow),
        StepDef("s4_down", depends_on=("s3_timeout",), fn=lambda _: 4),
    ]
    res = WorkflowRunner().run(steps, run_id="comp-iso")
    assert res.status == "failed"
    assert res.steps["s4_down"].status == "cancelled"
    assert res.steps["s2"].status == "compensation_failed"
    assert res.steps["s1"].status == "compensated"
    assert comp_order == ["s2_fail", "s1"]


def test_08_cooperative_cancel_event():
    ev = threading.Event()
    comp = []

    def trigger_cancel(_out):
        ev.set()
        return "done"

    steps = [
        StepDef("a", fn=trigger_cancel, compensate=lambda: comp.append("a")),
        StepDef("b", depends_on=("a",), fn=lambda _o: "never"),
    ]
    res = WorkflowRunner().run(steps, cancel_event=ev)
    assert res.status == "cancelled"
    assert res.steps["b"].status == "cancelled"
    assert comp == ["a"]


def test_09_checksummed_checkpoint_tamper_detection(tmp_path):
    ckpt = tmp_path / "ckpt.json"
    store = CheckpointStore(ckpt)
    store.save({"run_id": "r1", "completion_order": [], "events": [], "steps": {}})
    data = json.loads(ckpt.read_text(encoding="utf-8"))
    assert "checksum" in data
    data["run_id"] = "tampered"
    ckpt.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(CheckpointCorruptedError):
        store.load()


def test_10_resume_backward_compat_and_cli_flags(tmp_path, capsys):
    ckpt = tmp_path / "ckpt.json"
    # Legacy checkpoint without checksum
    ckpt.write_text(
        json.dumps(
            {
                "run_id": "res-1",
                "completion_order": ["a"],
                "events": [{"event": "step_completed", "step_id": "a", "detail": ""}],
                "steps": {
                    "a": {"id": "a", "status": "completed", "attempts": 1, "output": {"ok": True}, "error": None},
                    "b": {"id": "b", "status": "running", "attempts": 1, "output": None, "error": None},
                },
            }
        ),
        encoding="utf-8",
    )
    spec = {
        "run_id": "res-1",
        "steps": [
            {"id": "a", "action": "step_a", "tags": ["gpu"]},
            {"id": "b", "action": "step_b", "depends_on": ["a"], "tags": ["gpu"]},
        ],
    }
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    rc = main(["resume", str(ckpt), str(spec_file), "--format", "json", "--max-concurrency", "2", "--tag-quota", "gpu=1"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "completed"
    assert out["steps"]["b"]["status"] == "completed"
