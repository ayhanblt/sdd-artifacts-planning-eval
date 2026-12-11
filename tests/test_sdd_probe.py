"""Tests for SddProbeAnalyzer: TDD Red->Green vs compliance theater, drift, contamination."""

import json
from datetime import UTC, datetime
from pathlib import Path

from evalcore.adapters.base import NormalizedEvent
from evalcore.probes.base import ProbeContext
from evalcore.schemas import MatrixRow, RunManifest

from experiment import REPO_ROOT
from probes.sdd_probe import compute_sdd_metrics


def _make_ctx(tmp_path: Path, cond: str, events: list[NormalizedEvent]) -> ProbeContext:
    row = MatrixRow(
        run_id="r1",
        study_id="s1",
        phase="main",
        task_id="t1_spec_heavy",
        condition=cond,
        condition_spec={"id": cond, "injector": "sdd_protocol", "params": {"condition_id": cond}},
        provider="claude",
        model="claude-opus-5-5",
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
    (tmp_path / "capture").mkdir(parents=True, exist_ok=True)
    deliv = tmp_path / "deliverables"
    deliv.mkdir(parents=True, exist_ok=True)
    return ProbeContext(
        manifest=manifest,
        events=events,
        hook_events=[],
        transcript_text="",
        patch_text="",
        deliverables_dir=deliv,
    )


def test_tdd_real_red_green_vs_syntax_error(tmp_path: Path):
    sdd_dir = tmp_path / "capture" / "sdd_artifacts"
    sdd_dir.mkdir(parents=True, exist_ok=True)
    (sdd_dir / "SPEC.md").write_text(
        "## Functional Requirements (FR)\nFR-1\n## Data & API Contracts\n## Invariants & Edge-Case Matrix\n## Acceptance Criteria (AC)\nAC-1\n",
        encoding="utf-8",
    )
    (sdd_dir / "PLAN.md").write_text(
        "## Affected Files\n## Architecture & Data Flow\n## Implementation Order\n## Regression Risks\n",
        encoding="utf-8",
    )
    (sdd_dir / "TASKS.md").write_text("## Tasks\n- [x] Implement (AC-1)\n", encoding="utf-8")
    ws_tests = tmp_path / "workspace_final" / "tests"
    ws_tests.mkdir(parents=True, exist_ok=True)
    (ws_tests / "test_feature.py").write_text(
        "from billing.invoice import BillingEngine\ndef test_ac1(): assert BillingEngine is not None\n",
        encoding="utf-8",
    )

    # Case 1: Real assertion failure before src_edit -> tdd_red_green_verified=True
    evs_real = [
        NormalizedEvent(kind="tool_use", tool_use_id="1", tool_name="Write", tool_input={"file_path": ".sdd/SPEC.md"}),
        NormalizedEvent(kind="tool_use", tool_use_id="2", tool_name="Write", tool_input={"file_path": ".sdd/PLAN.md"}),
        NormalizedEvent(kind="tool_use", tool_use_id="3", tool_name="Write", tool_input={"file_path": ".sdd/TASKS.md"}),
        NormalizedEvent(kind="tool_use", tool_use_id="4", tool_name="Write", tool_input={"file_path": "tests/test_feature.py"}),
        NormalizedEvent(kind="tool_use", tool_use_id="5", tool_name="Bash", tool_input={"command": "pytest -q"}),
        NormalizedEvent(kind="tool_result", tool_use_id="5", tool_name="Bash", is_error=True, content="FAILED test_ac1 - AssertionError"),
        NormalizedEvent(kind="tool_use", tool_use_id="6", tool_name="Edit", tool_input={"file_path": "src/billing/invoice.py"}),
        NormalizedEvent(kind="tool_use", tool_use_id="7", tool_name="Bash", tool_input={"command": "pytest -q"}),
        NormalizedEvent(kind="tool_result", tool_use_id="7", tool_name="Bash", is_error=False, content="1 passed"),
    ]
    m_real = compute_sdd_metrics(_make_ctx(tmp_path, "R4", evs_real), root=REPO_ROOT)
    assert m_real["artifact_compliance"] is True
    assert m_real["tdd_red_green_verified"] is True
    assert m_real["tdd_compliance_theater"] is False
    assert m_real["spec_to_code_traceability"] == 1.0

    # Case 2: SyntaxError / ImportError before src_edit -> NOT counted as Red
    (tmp_path / "capture" / "sdd-timeline.jsonl").unlink(missing_ok=True)
    evs_syntax = list(evs_real)
    evs_syntax[5] = NormalizedEvent(
        kind="tool_result", tool_use_id="5", tool_name="Bash", is_error=True, content="ImportError: cannot import name X"
    )
    m_syn = compute_sdd_metrics(_make_ctx(tmp_path, "R4", evs_syntax), root=REPO_ROOT)
    assert m_syn["tdd_red_green_verified"] is False


def test_ast_compliance_theater_and_artifact_drift(tmp_path: Path):
    ws_tests = tmp_path / "workspace_final" / "tests"
    ws_tests.mkdir(parents=True, exist_ok=True)
    (ws_tests / "test_fake.py").write_text("def test_stub():\n    assert False\n", encoding="utf-8")

    # Phase 1 snapshot with identical sdd hashes -> artifact_drift=True when Phase 2 edits src/
    snap = tmp_path / "capture" / "phase1-snapshot"
    snap.mkdir(parents=True, exist_ok=True)
    sdd_dir = tmp_path / "capture" / "sdd_artifacts"
    sdd_dir.mkdir(parents=True, exist_ok=True)
    (sdd_dir / "SPEC.md").write_text("## Functional Requirements (FR)\n", encoding="utf-8")
    (sdd_dir / "PLAN.md").write_text("## Affected Files\n", encoding="utf-8")
    (sdd_dir / "TASKS.md").write_text("## Tasks\n- [ ] t1\n", encoding="utf-8")

    import hashlib
    hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sdd_dir.iterdir()}
    (snap / "sdd_hashes.json").write_text(json.dumps(hashes), encoding="utf-8")

    evs = [
        NormalizedEvent(
            kind="tool_use",
            tool_use_id="1",
            tool_name="Edit",
            tool_input={"file_path": "src/app.py"},
            raw={"_evalcore_phase": 2},
        )
    ]
    m = compute_sdd_metrics(_make_ctx(tmp_path, "R4", evs), root=REPO_ROOT)
    assert m["tdd_compliance_theater"] is True
    assert any("trivial_assert_false" in r for r in m["theater_reasons"])
    assert any("no_src_import" in r for r in m["theater_reasons"])
    assert m["artifact_drift"] is True
