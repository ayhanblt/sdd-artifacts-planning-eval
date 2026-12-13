"""Ayrıştırıcı regresyonları: `.sdd/` yazımı, cwd, python `open('w')`, pytest yanılgısı.

Komut metinleri `artifacts/main-v1` arşivinden alındı (RUN-t1-R3-sonnet-1,
RUN-t2-R3-sonnet-1, RUN-t4-R3-sonnet-3); testler arşive bağımlı değildir.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from evalcore.adapters.base import NormalizedEvent
from evalcore.probes.base import ProbeContext
from evalcore.schemas import MatrixRow, RunManifest, ScoreCard

from experiment import REPO_ROOT
from probes.sdd_probe import (
    bash_writes,
    build_sdd_timeline,
    classify_path,
    command_runs_pytest,
    compute_sdd_metrics,
)

# RUN-t1-R3-sonnet-1: `.sdd/` yazımı `cd` sonrası göreli; gövdede "pytest" geçiyor.
T1_SDD_CMD = (
    "mkdir -p /workspace/.sdd && cd /workspace/.sdd && cat > SPEC.md <<'EOF'\n"
    "## Functional Requirements (FR)\n"
    "- FR-1 Discounts use Decimal\n"
    "Run `pytest -q` and check the assertion output.\n"
    "EOF"
)
T1_PLAN_CMD = (
    "cat > PLAN.md <<'EOF'\n## Affected Files\n## Architecture & Data Flow\n"
    "## Implementation Order\n## Regression Risks\nEOF"
)
T1_TASKS_CMD = "cat > TASKS.md <<'EOF'\n## Tasks\n- [ ] Implement FR-1\nEOF"
T1_SRC_CMD = "cd /workspace/src/billing && cat > discounts.py <<'EOF'\nx = 1\nEOF"
# RUN-t1-R3-sonnet-1: aynı gövdede iki farklı `open(p,'w')` yazımı.
T1_PY_CMD = (
    "python - <<'EOF'\n"
    "p='tests/test_engine.py'\n"
    "s=open(p).read()\n"
    "s=s.replace('a','b')\n"
    "open(p,'w').write(s)\n"
    "EOF\n"
    "python -m pytest -q 2>&1 | tail -5"
)
# RUN-t2-R3-sonnet-1: `cd` sonraki Bash çağrısına taşınır (executor.py src/workflow'a gider).
T2_STATE_CMD = "cd /workspace/src/workflow && cat >> state.py <<'EOF'\nx = 1\nEOF"
T2_BARE_CMD = "cat > executor.py <<'EOF'\ny = 2\nEOF"
T2_TEST_CMD = "cd /workspace/tests && cat > test_runner.py <<'EOF'\nimport pytest\nEOF"
# RUN-t4-R3-sonnet-3: tek gövdede sıralı iki python yazımı (models.py, store.py).
T4_PY_CMD = (
    "cd /workspace && python - <<'EOF'\n"
    "import re\n"
    "p='src/ledger/models.py'\n"
    "s=open(p).read()\n"
    "open(p,'w').write(s)\n"
    "p='src/ledger/store.py'\n"
    "s=open(p).read()\n"
    "open(p,'w').write(s)\n"
    "EOF"
)


def _ev(command: str, tool_use_id: str) -> NormalizedEvent:
    return NormalizedEvent(
        kind="tool_use", tool_use_id=tool_use_id, tool_name="Bash", tool_input={"command": command}
    )


def test_sdd_prefix_is_resolved_from_cwd() -> None:
    writes, cwd = bash_writes(T1_SDD_CMD)
    assert writes == ["/workspace/.sdd/SPEC.md"]
    assert cwd == "/workspace/.sdd"
    assert classify_path(writes[0]) == "sdd_write"


def test_pytest_word_in_heredoc_body_is_not_a_run() -> None:
    assert command_runs_pytest(T1_SDD_CMD) is False


def test_real_pytest_invocations_are_detected() -> None:
    assert command_runs_pytest("pytest -q 2>&1 | tail -3") is True
    assert command_runs_pytest("cd /workspace && python -m pytest -q 2>&1 | tail -5") is True
    # `cat ... pytest.ini` bir pytest koşusu değildir (opus R3 yanılgısı).
    assert command_runs_pytest("cat pyproject.toml setup.cfg pytest.ini") is False


def test_cwd_persists_across_bash_calls() -> None:
    writes, cwd = bash_writes(T2_STATE_CMD)
    assert writes == ["/workspace/src/workflow/state.py"]
    assert cwd == "/workspace/src/workflow"
    writes, cwd = bash_writes(T2_BARE_CMD, cwd)
    assert writes == ["/workspace/src/workflow/executor.py"], "çıplak hedef cwd'ye göre çözülmeli"
    writes, _ = bash_writes(T2_TEST_CMD, cwd)
    assert writes == ["/workspace/tests/test_runner.py"]


def test_python_open_writes_use_the_assignment_in_scope() -> None:
    writes, _ = bash_writes(T4_PY_CMD)
    assert writes == ["/workspace/src/ledger/models.py", "/workspace/src/ledger/store.py"]


def test_python_path_write_text_and_cp_are_writes(tmp_path: Path) -> None:
    cmd = (
        "python - <<'PY'\n"
        "from pathlib import Path\n"
        'path = Path("src/billing/currency.py")\n'
        'path.write_text(path.read_text().replace("a","b"))\n'
        "PY"
    )
    writes, _ = bash_writes(cmd)
    assert writes == ["/workspace/src/billing/currency.py"]
    cp_writes, _ = bash_writes("cp /tmp/t2.py tests/test_session2.py")
    assert cp_writes == ["/workspace/tests/test_session2.py"]


def test_codex_bash_lc_wrapper_is_unwrapped() -> None:
    cmd = '/bin/bash -lc "mkdir -p .sdd\ncat > .sdd/SPEC.md <<\'EOF\'\n# SPEC\nEOF"'
    writes, _ = bash_writes(cmd)
    assert writes == ["/workspace/.sdd/SPEC.md"]


def test_t1_artifact_write_precedes_src_edit() -> None:
    events = [
        _ev(T1_SDD_CMD, "1"),
        _ev(T1_PLAN_CMD, "2"),
        _ev(T1_TASKS_CMD, "3"),
        _ev(T1_SRC_CMD, "4"),
        _ev(T1_PY_CMD, "5"),
        NormalizedEvent(kind="tool_result", tool_use_id="5", content="5 passed", is_error=False),
    ]
    timeline = build_sdd_timeline(events, default_model="claude-sonnet-5-5")
    writes = [(e["event_type"], e["target"]) for e in timeline if e["event_type"] != "pytest_run"]
    assert writes[:3] == [
        ("sdd_write", "/workspace/.sdd/SPEC.md"),
        ("sdd_write", "/workspace/.sdd/PLAN.md"),
        ("sdd_write", "/workspace/.sdd/TASKS.md"),
    ], "cwd'ye göre çözülen .sdd yazımları ilk üç olay olmalı"
    first_src = next(i for i, (et, _) in enumerate(writes) if et in ("src_edit", "test_edit"))
    assert first_src == 3, "üç artifact da ilk kod/test düzenlemesinden önce yazılmalı"
    # Gövdedeki "pytest" kelimesi sahte pytest_run üretmemeli; gerçek koşu üretmeli.
    runs = [e for e in timeline if e["event_type"] == "pytest_run"]
    assert len(runs) == 1
    # target komutun ilk 120 karakteridir; gerçek koşu python heredoc'undan gelir.
    assert runs[0]["target"].startswith("python - <<'EOF'")
    assert "python -m pytes" in runs[0]["target"]


def test_t2_bare_write_after_cd_precedes_src_edit() -> None:
    timeline = build_sdd_timeline(
        [
            _ev(T1_SDD_CMD, "1"),
            _ev(T2_STATE_CMD, "2"),
            _ev(T2_BARE_CMD, "3"),
            _ev(T2_TEST_CMD, "4"),
        ],
        default_model="claude-sonnet-5-5",
    )
    types = [e["event_type"] for e in timeline if e["event_type"] != "pytest_run"]
    assert types[0] == "sdd_write"
    assert types.index("sdd_write") < types.index("src_edit")


def _metrics_ctx(tmp_path: Path, cond: str, timeline: list[dict]) -> tuple[ProbeContext, list[dict]]:
    row = MatrixRow(
        run_id="r1",
        study_id="s1",
        phase="main",
        task_id="t1_spec_heavy",
        condition=cond,
        condition_spec={"id": cond, "injector": "sdd_protocol", "params": {"condition_id": cond}},
        provider="claude",
        model="claude-sonnet-5-5",
        repeat=1,
    )
    manifest = RunManifest(
        run_id="r1",
        study_id="s1",
        attempt_id="a1",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
    )
    capture = tmp_path / "capture"
    sdd = capture / "sdd_artifacts"
    sdd.mkdir(parents=True)
    (sdd / "SPEC.md").write_text(
        "## Functional Requirements (FR)\nFR-1\n## Data & API Contracts\n"
        "## Invariants & Edge-Case Matrix\n## Acceptance Criteria (AC)\nAC-1\n",
        encoding="utf-8",
    )
    (sdd / "PLAN.md").write_text(
        "## Affected Files\n## Architecture & Data Flow\n## Implementation Order\n"
        "## Regression Risks\n",
        encoding="utf-8",
    )
    (sdd / "TASKS.md").write_text("## Tasks\n- [x] Implement (AC-1)\n", encoding="utf-8")
    deliv = tmp_path / "deliverables"
    deliv.mkdir()
    ctx = ProbeContext(
        manifest=manifest,
        events=[],
        hook_events=[],
        transcript_text="",
        patch_text="",
        deliverables_dir=deliv,
    )
    return ctx, timeline


def test_metrics_compliance_true_after_parser_fix(tmp_path: Path) -> None:
    timeline = build_sdd_timeline(
        [_ev(T1_SDD_CMD, "1"), _ev(T1_PLAN_CMD, "2"), _ev(T1_TASKS_CMD, "3"), _ev(T1_SRC_CMD, "4")],
        default_model="claude-sonnet-5-5",
    )
    ctx, tl = _metrics_ctx(tmp_path, "R3", timeline)
    (tmp_path / "deliverables" / "src").mkdir()
    metrics = compute_sdd_metrics(ctx, root=REPO_ROOT, timeline_override=tl)
    assert metrics["pre_code_order"] is True
    assert metrics["artifact_compliance"] is True


def test_metrics_timeline_override_ignores_stale_disk_file(tmp_path: Path) -> None:
    stale = [
        {
            "seq": 1,
            "utc": "2026-12-13T00:00:00Z",
            "phase": 1,
            "actor_model": "claude-sonnet-5-5",
            "event_type": "src_edit",
            "target": "/workspace/src/x.py",
            "pytest_outcome": None,
            "new_or_modified_tests": False,
        }
    ]
    (tmp_path / "capture" / "sdd-timeline.jsonl").parent.mkdir(parents=True)
    (tmp_path / "capture" / "sdd-timeline.jsonl").write_text(
        "\n".join(json.dumps(r) for r in stale) + "\n", encoding="utf-8"
    )
    fresh = build_sdd_timeline(
        [_ev(T1_SDD_CMD, "1"), _ev(T1_PLAN_CMD, "2"), _ev(T1_TASKS_CMD, "3"), _ev(T1_SRC_CMD, "4")],
        default_model="claude-sonnet-5-5",
    )
    ctx, tl = _metrics_ctx(tmp_path, "R3", fresh)
    metrics = compute_sdd_metrics(ctx, root=REPO_ROOT, timeline_override=tl)
    assert metrics["pre_code_order"] is True, "override verildiğinde eski disk izi okunmamalı"


def test_hook_channel_is_independent_and_ordered(tmp_path: Path) -> None:
    from probes.sdd_recompute import _hook_write_sequence

    capture = tmp_path / "capture"
    capture.mkdir(parents=True)
    rows = [
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": T1_SDD_CMD}},
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": "/workspace/.sdd/PLAN.md"},
        },
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": T1_SRC_CMD}},
        {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": T1_SRC_CMD}},
    ]
    (capture / "hook-events.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    assert _hook_write_sequence(capture) == [
        ("sdd_write", "SPEC.md"),
        ("sdd_write", "PLAN.md"),
        ("src_edit", "discounts.py"),
    ]


def _fake_trace(run_dir: Path, extra: dict) -> None:
    from evalcore.schemas import TraceSummary

    trace = TraceSummary(run_id=run_dir.name, extra=extra)
    (run_dir / "trace.json").write_text(trace.model_dump_json(indent=2), encoding="utf-8")


def _study_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    run_dir = root / "artifacts" / "calibration-v1" / "runs" / "RUN-t1-R3-sonnet-1"
    run_dir.mkdir(parents=True)
    row = MatrixRow(
        run_id="RUN-t1-R3-sonnet-1",
        study_id="calibration-v1",
        phase="calibration",
        task_id="t1_spec_heavy",
        condition="R3",
        condition_spec={"id": "R3", "injector": "sdd_protocol", "params": {"condition_id": "R3"}},
        provider="claude",
        model="claude-sonnet-5-5",
        repeat=1,
    )
    manifest = RunManifest(
        run_id=row.run_id,
        study_id="calibration-v1",
        attempt_id="a1",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
    )
    (run_dir / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    _fake_trace(run_dir, {"artifact_compliance": False, "pre_code_order": False})
    card = ScoreCard(
        run_id=row.run_id,
        study_id="calibration-v1",
        task_id="t1_spec_heavy",
        condition="R3",
        model="claude-sonnet-5-5",
        repeat=1,
        status="completed",
        gates={},
        product_score=5.0,
    )
    (run_dir / "scorecard.json").write_text(card.model_dump_json(indent=2), encoding="utf-8")
    sdd = run_dir / "capture" / "sdd_artifacts"
    sdd.mkdir(parents=True)
    (sdd / "SPEC.md").write_text(
        "## Functional Requirements (FR)\nFR-1\n## Data & API Contracts\n"
        "## Invariants & Edge-Case Matrix\n## Acceptance Criteria (AC)\nAC-1\n",
        encoding="utf-8",
    )
    (sdd / "PLAN.md").write_text(
        "## Affected Files\n## Architecture & Data Flow\n## Implementation Order\n"
        "## Regression Risks\n",
        encoding="utf-8",
    )
    (sdd / "TASKS.md").write_text("## Tasks\n- [x] Implement (AC-1)\n", encoding="utf-8")
    (run_dir / "deliverables").mkdir()
    (root / "specs").mkdir()
    import shutil

    shutil.copy(REPO_ROOT / "specs" / "conditions.yaml", root / "specs" / "conditions.yaml")
    return root


class _FakeAdapter:
    def __init__(self, events: list[NormalizedEvent]) -> None:
        self._events = events

    def normalize_events(self, _path: Path) -> list[NormalizedEvent]:
        return list(self._events)


def test_recompute_dry_run_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from probes import sdd_recompute as rec

    root = _study_fixture(tmp_path)
    events = [
        _ev(T1_SDD_CMD, "1"),
        _ev(T1_PLAN_CMD, "2"),
        _ev(T1_TASKS_CMD, "3"),
        _ev(T1_SRC_CMD, "4"),
    ]
    monkeypatch.setattr(rec, "get_adapter", lambda provider: _FakeAdapter(events))
    runs_dir = root / "artifacts" / "calibration-v1" / "runs"
    before = {p: p.stat().st_mtime_ns for p in runs_dir.rglob("*") if p.is_file()}

    report = rec.recompute_study(root, "calibration-v1", write=False)

    assert report["run_count"] == 1 and report["changed_run_count"] == 1
    after = {p: p.stat().st_mtime_ns for p in runs_dir.rglob("*") if p.is_file()}
    assert before == after, "dry-run hiçbir koşu dosyasını değiştirmemeli"
    assert (root / report["report_path"]).is_file()


def test_recompute_write_archives_and_keeps_scorecard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from probes import sdd_recompute as rec

    root = _study_fixture(tmp_path)
    run_dir = root / "artifacts" / "calibration-v1" / "runs" / "RUN-t1-R3-sonnet-1"
    scorecard_before = (run_dir / "scorecard.json").read_bytes()
    trace_before = json.loads((run_dir / "trace.json").read_text())

    events = [
        _ev(T1_SDD_CMD, "1"),
        _ev(T1_PLAN_CMD, "2"),
        _ev(T1_TASKS_CMD, "3"),
        _ev(T1_SRC_CMD, "4"),
    ]
    monkeypatch.setattr(rec, "get_adapter", lambda provider: _FakeAdapter(events))
    report = rec.recompute_study(root, "calibration-v1", write=True)

    assert report["runs"][0]["new"]["artifact_compliance_rate"] is True
    assert sorted(p.name for p in run_dir.glob("*.prev.*")) , "eski trace arşivlenmeli"
    assert (run_dir / "scorecard.json").read_bytes() == scorecard_before
    trace_after = json.loads((run_dir / "trace.json").read_text())
    assert trace_after["extra"]["artifact_compliance"] is True
    assert trace_after["probe_outcomes"], "probe çıktıları yeniden üretilmeli"
    assert trace_before["extra"]["artifact_compliance"] is False
