"""Bölüm 05 planı ile kodun hizasını ve kalibrasyon kapısının matris tamlığını doğrular.

Bu test dosyası, teslim paketindeki "ALL PASS" iddiasının tekrar üretilebilir kanıtıdır:
- `specs/study.yaml` sayıları onaylı planla birebir mi (112 / ≤32 / 10 / 8, T3 yok)?
- Model ekseni `env-pin` + `pricing` ile tutarlı mı, aktif dosyalarda eski Astra kimliği kaldı mı?
- `build_calibration_report` kısmi veriyle "geçti" üretemiyor mu (Bloklayıcı 1 regresyonu)?
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from evalcore.schemas import GateResults, ScoreCard

from experiment import (
    REPO_ROOT,
    _study_expected_cells,
    build_calibration_report,
    collect_gate_e_evidence,
    load_study_spec,
)

ACTIVE_FILES = (
    "DESIGN.md",
    "PROTOCOL.md",
    "specs/study.yaml",
    "specs/env-pin.json",
    "specs/pricing.yaml",
    "specs/conditions.yaml",
)


def _study_runs(study: dict) -> int:
    total = 0
    for block in study.get("blocks") or []:
        total += (
            len(block["tasks"])
            * len(block["conditions"])
            * int(block["repetitions"])
            * len(block["models"])
        )
    return total


def _card(
    task_id: str,
    condition: str,
    model: str,
    repeat: int,
    product_score: float | None,
) -> ScoreCard:
    return ScoreCard(
        run_id=f"test-{task_id}-{condition}-{model}-{repeat}",
        study_id="calibration-v1",
        task_id=task_id,
        condition=condition,
        model=model,
        repeat=repeat,
        status="completed",
        gates=GateResults(
            G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=True, G3_CRITICAL_SAFETY_RULES=True
        ),
        product_score=product_score,
        passed=product_score is not None and product_score >= 7.0,
    )


@pytest.fixture(scope="module")
def spec() -> dict:
    return load_study_spec(REPO_ROOT)


@pytest.fixture(scope="module")
def expected_cells(spec: dict) -> dict[tuple[str, str, str], int]:
    return _study_expected_cells(spec, "calibration-v1")


def _passing_gate(name: str) -> dict:
    return {"gate": name, "passed": True, "status": "passed", "detail": "test"}


def test_main_matrix_is_112_runs(spec: dict) -> None:
    assert _study_runs(spec["studies"]["main-v1"]) == 112


def test_calibration_is_at_most_32_and_only_r0(spec: dict) -> None:
    cal = spec["studies"]["calibration-v1"]
    assert _study_runs(cal) == 32
    for block in cal["blocks"]:
        assert block["conditions"] == ["R0"]
        assert int(block["repetitions"]) == 4


def test_smoke_and_explore_run_counts(spec: dict) -> None:
    assert _study_runs(spec["studies"]["smoke-v1"]) == 10
    assert _study_runs(spec["studies"]["explore-v1"]) == 8


def test_t3_is_not_executable(spec: dict) -> None:
    for study in spec["studies"].values():
        for block in study.get("blocks") or []:
            assert "t3_handoff_policy" not in block["tasks"]
    t3 = next(t for t in spec["tasks"] if t["id"] == "t3_handoff_policy")
    assert t3["status"].startswith("out_of_scope")


def test_models_are_pinned_and_priced() -> None:
    study = yaml.safe_load((REPO_ROOT / "specs/study.yaml").read_text(encoding="utf-8"))
    pin = json.loads((REPO_ROOT / "specs/env-pin.json").read_text(encoding="utf-8"))
    pricing = yaml.safe_load((REPO_ROOT / "specs/pricing.yaml").read_text(encoding="utf-8"))

    used = {
        model["id"]
        for st in study["studies"].values()
        for block in st.get("blocks") or []
        for model in block["models"]
    }
    assert used <= set(pin["models"].values())
    assert used <= set(pricing["models"])

    main_models = {m["id"] for b in study["studies"]["main-v1"]["blocks"] for m in b["models"]}
    assert main_models <= set(pin["models"].values())
    assert pin["frozen"] is False


def test_removed_model_absent_from_active_files() -> None:
    stale = "astra"
    for rel in ACTIVE_FILES:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        assert stale not in text, f"{rel} hâlâ '{stale}' içeriyor"


def test_old_reports_are_archived_not_active() -> None:
    assert not (REPO_ROOT / "specs" / "harness-support.json").is_file()
    assert not (REPO_ROOT / "specs" / "calibration-report.json").is_file()
    assert (REPO_ROOT / "artifacts" / "historical" / "README.md").is_file()


def test_partial_calibration_cannot_pass(expected_cells, spec: dict) -> None:
    """Yalnız 2 hücre dolu ise kapı 'geçti' diyemez (Bloklayıcı 1 regresyonu)."""
    keys = sorted(expected_cells)[:2]
    cards = [
        _card(t, c, m, rep, 5.0)
        for (t, c, m) in keys
        for rep in range(1, expected_cells[(t, c, m)] + 1)
    ]
    report = build_calibration_report(
        cards,
        expected_cells,
        study_id="calibration-v1",
        gate_d=_passing_gate("D"),
        gate_e=_passing_gate("E"),
    )
    assert report["all_gates_passed"] is False
    assert report["scope"]["matrix_complete"] is False
    assert len(report["missing_cells"]) == len(expected_cells) - 2
    assert all(c["cell_passed"] for c in report["cells"] if c["complete"])


def test_missing_repeat_marks_cell_incomplete(expected_cells) -> None:
    """Bir hücrede 3/4 tekrar varsa hücre 'kanıt eksik' olur, kapı geçmez."""
    key = min(expected_cells)
    tid, cond, model = key
    cards = [_card(tid, cond, model, rep, 5.0) for rep in range(1, expected_cells[key])]
    report = build_calibration_report(
        cards,
        expected_cells,
        study_id="calibration-v1",
        gate_d=_passing_gate("D"),
        gate_e=_passing_gate("E"),
    )
    cell = next(c for c in report["cells"] if (c["task_id"], c["condition"], c["model"]) == key)
    assert cell["complete"] is False
    assert cell["evidence_status"] == "kanıt eksik"
    assert report["all_gates_passed"] is False
    assert report["incomplete_cells"]


def test_complete_but_gate_e_missing_fails(expected_cells) -> None:
    """Matris tam olsa bile Kapı E (capture/körlük smoke) eksikse kapı geçmez."""
    cards = [
        _card(t, c, m, rep, 5.0)
        for (t, c, m), reps in expected_cells.items()
        for rep in range(1, reps + 1)
    ]
    report = build_calibration_report(
        cards,
        expected_cells,
        study_id="calibration-v1",
        gate_d=_passing_gate("D"),
        gate_e={"gate": "E", "passed": False, "detail": "kanıt yok"},
    )
    assert report["scope"]["matrix_complete"] is True
    assert report["all_gates_passed"] is False


def test_complete_matrix_with_all_gates_passes(expected_cells) -> None:
    cards = [
        _card(t, c, m, rep, 5.0)
        for (t, c, m), reps in expected_cells.items()
        for rep in range(1, reps + 1)
    ]
    report = build_calibration_report(
        cards,
        expected_cells,
        study_id="calibration-v1",
        gate_d=_passing_gate("D"),
        gate_e=_passing_gate("E"),
    )
    assert report["scope"]["matrix_complete"] is True
    assert report["all_gates_passed"] is True


def test_gate_e_reports_missing_evidence(tmp_path: Path) -> None:
    """Harness smoke kanıtı yoksa Kapı E geçmez ve beklenen smoke sayısı study'den gelir."""
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "study.yaml").write_text(
        (REPO_ROOT / "specs" / "study.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    evidence = collect_gate_e_evidence(tmp_path)
    assert evidence["passed"] is False
    assert evidence["expected_smoke_runs"] == 10
    assert evidence["observed_smoke_runs"] == 0
