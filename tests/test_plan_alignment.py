"""Bölüm 05 planı ile kodun hizasını ve kalibrasyon kapısının matris tamlığını doğrular.

Bu test dosyası, teslim paketindeki "ALL PASS" iddiasının tekrar üretilebilir kanıtıdır:
- `specs/study.yaml` sayıları onaylı planla birebir mi (112 / ≤32 / 10 / 8, T3 yok)?
- Model ekseni `env-pin` + `pricing` ile tutarlı mı, aktif dosyalarda eski Astra kimliği kaldı mı?
- `build_calibration_report` kısmi veriyle "geçti" üretemiyor mu (Bloklayıcı 1 regresyonu)?
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from evalcore.config import build_matrix
from evalcore.judge import _format_blind_state, ensure_blind_mapping
from evalcore.runner import collect_study_hashes, freeze_study, load_or_verify_freeze
from evalcore.schemas import (
    GateResults,
    JudgeItemResult,
    JudgePassAnswer,
    JudgeResult,
    ScoreCard,
)

from experiment import (
    GATE_D_INFORMATIONAL_ITEMS,
    GATE_D_ITEM_PASSES_REQUIRED,
    GOLDEN_JEV_PACKAGE_VERSION,
    GOLDEN_JEV_SCHEMA_VERSION,
    REPO_ROOT,
    REPORTS_DIR,
    FrozenInputsDriftError,
    _execute_and_evaluate_study,
    _golden_jev_evidence_path,
    _study_expected_cells,
    build_calibration_report,
    build_jev_package,
    collect_extra_hashes,
    collect_gate_e_evidence,
    freeze_study_stable,
    gate_d_summary,
    golden_jev_passed,
    is_gate_task,
    jev_cache_dir,
    jev_item_checks,
    judge_blinded_with_fresh_cache,
    load_golden_jev_evidence,
    load_study_spec,
    matrix_rows_for_study,
    migrate_blind_mapping,
    package_blind_state,
    package_blind_state_detailed,
    packager_sha256,
    rejudge_study,
    rubric_fingerprint,
    run_golden_jev,
    stable_run_id,
    task_fingerprint,
    verify_extra_hashes,
    write_extra_hashes,
    write_harness_support_report,
)
from probes.capture_policy import wrap_host_only_command
from probes.jev_package import JEV_PACKAGE_MAX_CHARS, JEV_PACKAGE_SKIP_DIRS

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


def test_main_matrix_is_120_runs(spec: dict) -> None:
    assert _study_runs(spec["studies"]["main-v1"]) == 120


def test_calibration_is_36_and_only_r0(spec: dict) -> None:
    cal = spec["studies"]["calibration-v1"]
    assert _study_runs(cal) == 36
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


def test_reports_live_outside_specs() -> None:
    """`specs/` girdi deposudur; üretilen raporlar orada durmaz (freeze hash'i kırılmasın)."""
    assert "specs" not in REPORTS_DIR.parts
    assert REPORTS_DIR.parts[0] == "artifacts"
    assert not (REPO_ROOT / "specs" / "harness-support.json").is_file()
    assert not (REPO_ROOT / "specs" / "calibration-report.json").is_file()
    assert not (REPO_ROOT / "specs" / "golden-jev").exists()
    jev_path = _golden_jev_evidence_path(REPO_ROOT, "t1_spec_heavy")
    rel = jev_path.relative_to(REPO_ROOT)
    assert rel.parts[0] == "artifacts" and "specs" not in rel.parts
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


def _evidence_payload(
    root: Path,
    task_id: str,
    *,
    schema_version: int = GOLDEN_JEV_SCHEMA_VERSION,
    package_version: int | None = GOLDEN_JEV_PACKAGE_VERSION,
    packager: str | None = None,
    task_fingerprint_value: str | None = None,
) -> dict:
    task_dir = root / "tasks" / task_id
    payload: dict = {
        "schema_version": schema_version,
        "task_id": task_id,
        "task_fingerprint": task_fingerprint_value or task_fingerprint(task_dir),
        "rubric_sha256": rubric_fingerprint(root),
        "generated_utc": "2026-12-12T00:00:00Z",
        "jev": {
            "run_id": f"golden-{task_id}",
            "blind_code": "golden",
            "judge_model": "jev-1.14.0",
            "items": [],
            "complete": True,
        },
    }
    if package_version is not None:
        payload["package_schema_version"] = package_version
    payload["packager_sha256"] = packager if packager is not None else packager_sha256()
    return payload


def _write_evidence(root: Path, task_id: str, payload: dict) -> Path:
    path = _golden_jev_evidence_path(root, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _task_root(tmp_path: Path, task_id: str = "t1_spec_heavy") -> Path:
    task_dir = tmp_path / "tasks" / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "prompt.md").write_text("görev", encoding="utf-8")
    return tmp_path


def test_gate_d_evidence_is_bound_to_task_and_rubric(tmp_path: Path) -> None:
    root = _task_root(tmp_path)
    path = _write_evidence(root, "t1_spec_heavy", _evidence_payload(root, "t1_spec_heavy"))
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "ok"

    (root / "tasks/t1_spec_heavy/prompt.md").write_text("görev v2", encoding="utf-8")
    stale = load_golden_jev_evidence(root, "t1_spec_heavy")
    assert stale["status"] == "stale"
    assert stale["jev"] is None
    assert path.is_file(), "eski kanıt silinmemeli"


def test_evidence_without_package_version_is_stale(tmp_path: Path) -> None:
    """Eski biçim kanıt (paket sürümü yok) geçerli sayılmaz, silinmez."""
    root = _task_root(tmp_path)
    payload = _evidence_payload(root, "t1_spec_heavy", schema_version=1, package_version=None)
    payload.pop("packager_sha256", None)
    path = _write_evidence(root, "t1_spec_heavy", payload)
    evidence = load_golden_jev_evidence(root, "t1_spec_heavy")
    assert evidence["status"] == "stale"
    assert "paket sürümü" in evidence["reason"]
    assert path.is_file()


def test_evidence_with_other_package_version_is_stale(tmp_path: Path) -> None:
    root = _task_root(tmp_path)
    _write_evidence(
        root,
        "t1_spec_heavy",
        _evidence_payload(root, "t1_spec_heavy", package_version=GOLDEN_JEV_PACKAGE_VERSION - 1),
    )
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "stale"


def test_evidence_with_other_packager_hash_is_stale(tmp_path: Path) -> None:
    root = _task_root(tmp_path)
    _write_evidence(
        root, "t1_spec_heavy", _evidence_payload(root, "t1_spec_heavy", packager="0" * 64)
    )
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "stale"


def test_run_golden_jev_writes_package_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Yeni kanıt paket sürümü + packager parmak izi taşır ve sonraki okuma `ok` döner."""
    root = _task_root(tmp_path)
    starter = root / "tasks" / "t1_spec_heavy" / "starter"
    starter.mkdir(parents=True)
    (starter / "a.py").write_text("x = 1\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("x = 2\n", encoding="utf-8")

    def fake_judge_run_blinded(root_, study_dir, run_id, task_id, blind_code, **kwargs):
        patch = Path(study_dir) / "runs" / run_id / "capture" / "workspace.patch"
        assert patch.is_file()
        return JudgeResult(
            run_id=run_id,
            blind_code=blind_code,
            judge_model="jev-1.14.0",
            items=[],
            complete=False,
        )

    monkeypatch.setattr("experiment.judge_state_packaged", fake_judge_run_blinded)
    run_golden_jev(root, "t1_spec_heavy", starter, ws)

    payload = json.loads(_golden_jev_evidence_path(root, "t1_spec_heavy").read_text(encoding="utf-8"))
    assert payload["package_schema_version"] == GOLDEN_JEV_PACKAGE_VERSION
    assert payload["packager_sha256"] == packager_sha256()
    assert payload["package_chars"] > 0
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "ok"


def test_gate_d_summary_prioritises_deterministic_failure() -> None:
    """Deterministik hata, jev_not_run etiketiyle maskelenmez."""
    failed_det = [
        {"task_id": "t1", "ok": False, "deterministic_tests_passed": False, "jev_status": "not_run"}
    ]
    assert gate_d_summary(failed_det)["status"] == "failed"

    only_jev_missing = [
        {"task_id": "t1", "ok": False, "deterministic_tests_passed": True, "jev_status": "not_run"}
    ]
    assert gate_d_summary(only_jev_missing)["status"] == "jev_not_run"

    stale = [
        {"task_id": "t1", "ok": False, "deterministic_tests_passed": True, "jev_status": "stale"}
    ]
    assert gate_d_summary(stale)["status"] == "jev_stale"

    jev_failed = [
        {"task_id": "t1", "ok": False, "deterministic_tests_passed": True, "jev_status": "failed"}
    ]
    assert gate_d_summary(jev_failed)["status"] == "failed"

    all_pass = [
        {"task_id": "t1", "ok": True, "deterministic_tests_passed": True, "jev_status": "passed"}
    ]
    assert gate_d_summary(all_pass)["status"] == "passed"


def test_gate_d_summary_ignores_out_of_scope_tasks() -> None:
    """Kapsam dışı görev bozuk olsa bile kapı hesabı etkilenmez."""
    results = [
        {"task_id": "t1", "ok": True, "deterministic_tests_passed": True, "jev_status": "passed"},
        {
            "task_id": "t3_handoff_policy",
            "ok": False,
            "counts_toward_gate": False,
            "deterministic_tests_passed": False,
            "jev_status": "not_run",
        },
    ]
    summary = gate_d_summary(results)
    # t3 kapsam dışı: kapı yalnız t1'e bakar ve t1 geçti
    assert summary["status"] == "passed"
    assert summary["detail"]["deterministic_failures"] == []

    spec = load_study_spec(REPO_ROOT)
    flags = {t["id"]: is_gate_task(t) for t in spec["tasks"]}
    assert flags["t3_handoff_policy"] is False
    assert flags["t1_spec_heavy"] is True


def test_gate_e_requires_blinding_evidence(tmp_path: Path) -> None:
    """Capture + judge tamam ama körlük kanıtı yoksa Kapı E geçmez."""
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "study.yaml").write_text(
        (REPO_ROOT / "specs" / "study.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "artifacts" / "reports").mkdir(parents=True)
    runs = [
        {
            "run_id": f"SMK-{i:03d}",
            "checks": {
                "sdd_timeline_present": True,
                "judge_complete": True,
                "blinding_zero_leak": False,
            },
            "passed": False,
        }
        for i in range(1, 11)
    ]
    summary = {
        "study_id": "smoke-v1",
        "total_count": 10,
        "all_passed": True,
        "runs": runs,
    }
    (tmp_path / "artifacts" / "reports" / "harness-support.json").write_text(json.dumps(summary), encoding="utf-8")
    evidence = collect_gate_e_evidence(tmp_path)
    assert evidence["passed"] is False
    assert evidence["blinding_verified_runs"] == 0
    assert len(evidence["runs_without_blinding_evidence"]) == 10

    for run in runs:
        run["checks"]["blinding_zero_leak"] = True
    (tmp_path / "artifacts" / "reports" / "harness-support.json").write_text(json.dumps(summary), encoding="utf-8")
    assert collect_gate_e_evidence(tmp_path)["passed"] is True


def test_every_study_builds_a_valid_matrix() -> None:
    """`evalcore validate` ile aynı kapı: her study gerçekten kurulabilmeli (explore-v1 dâhil)."""
    expected = {"smoke-v1": 10, "calibration-v1": 36, "explore-v1": 8, "main-v1": 120}
    for study_id, runs in expected.items():
        assert len(build_matrix(REPO_ROOT, study_id)) == runs, study_id


def test_report_writes_keep_specs_hashes_and_freeze(tmp_path: Path) -> None:
    """Rapor yazımı `specs/` hash kümesini değiştirmez; freeze kilidi geçerli kalır.

    evalcore `collect_study_hashes` tüm `specs/` ağacını hash'lediği için raporlar oraya
    yazılırsa freeze kilidi kırılıyordu. Bu test o hatanın geri gelmesini engeller.
    """
    shutil.copytree(REPO_ROOT / "specs", tmp_path / "specs")
    shutil.copy2(REPO_ROOT / "experiment.py", tmp_path / "experiment.py")
    for rel in ("probes", "tasks"):
        if (REPO_ROOT / rel).is_dir():
            shutil.copytree(REPO_ROOT / rel, tmp_path / rel)

    before = collect_study_hashes(tmp_path)
    freeze_study(tmp_path, "smoke-v1", allow_missing_image=True)
    load_or_verify_freeze(tmp_path, "smoke-v1")

    write_harness_support_report(tmp_path, "smoke-v1")

    after = collect_study_hashes(tmp_path)
    assert before == after, "rapor yazımı specs/ hash kümesini değiştirmemeli"

    # Freeze kilidi rapor yazımından sonra da geçerli
    lock = load_or_verify_freeze(tmp_path, "smoke-v1")
    assert lock.study_id == "smoke-v1"

    assert (tmp_path / "artifacts" / "reports" / "harness-support.json").is_file()
    assert not (tmp_path / "specs" / "harness-support.json").exists()


def _make_frozen_tmp_repo(tmp_path: Path) -> Path:
    """Freeze alınmış (extra_hashes dâhil) geçici repo kopyası."""
    shutil.copytree(REPO_ROOT / "specs", tmp_path / "specs")
    shutil.copy2(REPO_ROOT / "experiment.py", tmp_path / "experiment.py")
    for rel in ("probes", "tasks", "injectors", "runners"):
        if (REPO_ROOT / rel).is_dir():
            shutil.copytree(REPO_ROOT / rel, tmp_path / rel)
    freeze_study(tmp_path, "smoke-v1", allow_missing_image=True)
    write_extra_hashes(tmp_path, "smoke-v1")
    return tmp_path


def test_extra_hashes_cover_injectors_and_runners() -> None:
    """Enjeksiyon ve orkestrasyon kodu kilidin içinde olmalı."""
    hashes = collect_extra_hashes(REPO_ROOT)
    assert "injectors/sdd_protocol.py" in hashes
    assert "runners/hybrid_handoff.py" in hashes
    assert "runners/multi_phase.py" in hashes


def test_non_python_assets_are_locked_too(tmp_path: Path) -> None:
    """Kapsam dosya türüyle sınırlı değil: .json/.yaml/.sh da kilitlenir."""
    repo = _make_frozen_tmp_repo(tmp_path)
    (repo / "injectors" / "policy.yaml").write_text("rule: 1\n", encoding="utf-8")
    (repo / "runners" / "helper.sh").write_text("echo hi\n", encoding="utf-8")
    with pytest.raises(FrozenInputsDriftError, match="injectors/policy.yaml"):
        verify_extra_hashes(repo, "smoke-v1")

    write_extra_hashes(repo, "smoke-v1")
    verify_extra_hashes(repo, "smoke-v1")  # yeni kapsamla yeniden kilitlenince geçer

    (repo / "injectors" / "policy.yaml").write_text("rule: 2\n", encoding="utf-8")
    with pytest.raises(FrozenInputsDriftError, match="injectors/policy.yaml"):
        verify_extra_hashes(repo, "smoke-v1")


def test_broken_extra_hashes_json_asks_for_refreeze(tmp_path: Path) -> None:
    """Geçerli ama sözlük olmayan JSON çökme değil, anlaşılır hata üretmeli."""
    repo = _make_frozen_tmp_repo(tmp_path)
    (repo / "artifacts" / "smoke-v1" / "extra_hashes.json").write_text("[]\n", encoding="utf-8")
    with pytest.raises(FrozenInputsDriftError, match="Yeniden freeze gerekli"):
        verify_extra_hashes(repo, "smoke-v1")


def test_extra_hashes_verify_passes_when_unchanged(tmp_path: Path) -> None:
    repo = _make_frozen_tmp_repo(tmp_path)
    verify_extra_hashes(repo, "smoke-v1")  # istisna yok


def test_injector_change_blocks_run(tmp_path: Path) -> None:
    repo = _make_frozen_tmp_repo(tmp_path)
    target = repo / "injectors" / "sdd_protocol.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
    with pytest.raises(FrozenInputsDriftError, match="injectors/sdd_protocol.py"):
        verify_extra_hashes(repo, "smoke-v1")


def test_runner_change_blocks_run(tmp_path: Path) -> None:
    repo = _make_frozen_tmp_repo(tmp_path)
    target = repo / "runners" / "hybrid_handoff.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
    with pytest.raises(FrozenInputsDriftError, match="runners/hybrid_handoff.py"):
        verify_extra_hashes(repo, "smoke-v1")


def test_missing_extra_hashes_asks_for_refreeze(tmp_path: Path) -> None:
    repo = _make_frozen_tmp_repo(tmp_path)
    (repo / "artifacts" / "smoke-v1" / "extra_hashes.json").unlink()
    with pytest.raises(FrozenInputsDriftError, match="Yeniden freeze gerekli"):
        verify_extra_hashes(repo, "smoke-v1")


def test_run_path_rejects_drift_before_any_docker_or_model_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Koşu yolu, enjeksiyon kilidi kırıksa docker/scheduler çağrısından önce durur.

    `resolve_docker_image` ve `ProviderScheduler` patlatılacak şekilde kurulur; kilit
    kırıkken bu çağrıların **hiç** yapılmadığı assert edilir. Böylece kontrol ileri bir
    noktaya taşınırsa test kırmızıya döner.
    """
    repo = _make_frozen_tmp_repo(tmp_path)
    target = repo / "injectors" / "sdd_protocol.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")

    calls: list[str] = []

    def _boom(name: str):
        def _inner(*_a, **_k):
            calls.append(name)
            raise AssertionError(f"{name} çağrılmamalıydı: kilit kırıkken koşu başlamamalı")

        return _inner

    def _drift(*_a, **_k):
        raise ValueError("Frozen inputs drifted (test)")

    monkeypatch.setattr("experiment.load_or_verify_freeze", _drift)
    monkeypatch.setattr("experiment.resolve_docker_image", _boom("resolve_docker_image"))
    monkeypatch.setattr("experiment.ProviderScheduler", _boom("ProviderScheduler"))

    with pytest.raises(FrozenInputsDriftError):
        _execute_and_evaluate_study(repo, "smoke-v1")

    assert calls == [], f"kilit kırıkken çağrı yapıldı: {calls}"


def _passes(*choices: str | None) -> list[JudgePassAnswer]:
    return [
        JudgePassAnswer(pass_number=i + 1, choice=c, confidence=0.8)
        for i, c in enumerate(choices)
    ]


def _jev(
    items: list[tuple[str, bool, list[JudgePassAnswer]]], *, complete: bool = True
) -> JudgeResult:
    return JudgeResult(
        run_id="golden-test",
        blind_code="golden-test",
        judge_model="jev-1.14.0",
        items=[
            JudgeItemResult(
                item_id=f"item-{i}",
                dimension="solution_performance_security",
                question="q",
                value=value,
                score_fraction=0.7,
                needs_human_review=needs_human,
                passes=passes,
            )
            for i, (value, needs_human, passes) in enumerate(items)
        ],
        complete=complete,
    )


def test_gate_d_requires_two_passes_per_item() -> None:
    assert GATE_D_ITEM_PASSES_REQUIRED == 2


def test_gate_d_passes_with_no_score_threshold() -> None:
    """Puan eşiği yok: iki geçiş de pass ise düşük skor da geçer."""
    jev = _jev([("pass", False, _passes("pass", "pass")), ("pass", False, _passes("pass", "pass"))])
    assert golden_jev_passed(jev) is True
    # score_fraction 0.7 olmasına rağmen geçiyor (eşik yok)


def test_gate_d_fails_when_any_item_is_not_pass() -> None:
    assert golden_jev_passed(_jev([("pass", False, _passes("pass", "pass")), ("fail", False, _passes("pass", "fail"))])) is False
    assert golden_jev_passed(_jev([("partial", False, _passes("partial", "pass"))])) is False


def test_gate_d_fails_when_a_pass_disagrees() -> None:
    """İki bağımsız geçişten biri pass değilse kalem geçmez."""
    assert golden_jev_passed(_jev([("pass", False, _passes("pass", "partial"))])) is False
    assert golden_jev_passed(_jev([("pass", False, _passes("pass", "fail"))])) is False


def test_gate_d_fails_when_single_pass_only() -> None:
    """Tek geçiş kaydı varsa iki bağımsız geçiş kanıtlanmamıştır."""
    assert golden_jev_passed(_jev([("pass", False, _passes("pass"))])) is False
    assert golden_jev_passed(_jev([("pass", False, [])])) is False


def test_gate_d_fails_on_human_review_or_incomplete_or_empty() -> None:
    assert golden_jev_passed(_jev([("pass", True, _passes("pass", "pass"))])) is False
    assert golden_jev_passed(_jev([("pass", False, _passes("pass", "pass"))], complete=False)) is False
    assert golden_jev_passed(_jev([])) is False
    assert golden_jev_passed(None) is False


def _golden_workspace(tmp_path: Path, task_id: str, scripts: tuple[str, ...]) -> tuple[Path, Path]:
    """Altın çözümü geçici workspace'te üretir ve grader çöpünü taklit eder."""
    task = REPO_ROOT / "tasks" / task_id
    ws = tmp_path / f"ws_{task_id}"
    shutil.copytree(task / "starter", ws)
    for script in scripts:
        subprocess.run(["bash", str(task / script)], cwd=ws, capture_output=True, check=True)
    cache = ws / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    (cache / "README.md").write_text("# pytest cache", encoding="utf-8")
    bytecache = ws / "__pycache__"
    bytecache.mkdir(exist_ok=True)
    (bytecache / "junk.pyc").write_bytes(b"junk")
    return task / "starter", ws


@pytest.mark.parametrize(
    ("task_id", "scripts", "needles"),
    [
        (
            "t2_plan_heavy",
            ("solution.sh",),
            ("from workflow.state import can_transition", "_set_status", "def resume"),
        ),
        (
            "t4_handoff_ledger",
            ("solution_p1.sh", "solution_p2.sh"),
            ("invalidate_since", "from_jsonl", "upcast_snapshot"),
        ),
    ],
)
def test_jev_package_is_clean_and_complete(
    tmp_path: Path, task_id: str, scripts: tuple[str, ...], needles: tuple[str, ...]
) -> None:
    """Asıl iddia **son hakem state'i** üzerinde: kesme yok, çöp yok, kablolama var.

    Kesme işaretleri evalcore `_format_blind_state` içinde üretilir; ham pakette aramak
    yeterli değildir (paket sınırı aşarsa sessizce kesilir).
    """
    starter, ws = _golden_workspace(tmp_path, task_id, scripts)
    package = build_jev_package(starter, ws)

    # Ham paket: çöp ve bütçe
    assert ".pytest_cache" not in package
    assert "__pycache__" not in package
    assert len(package) <= JEV_PACKAGE_MAX_CHARS

    # Son state: gerçek hakem girdisi (kesme burada oluşur)
    prompt_md = (REPO_ROOT / "tasks" / task_id / "prompt.md").read_text(encoding="utf-8")
    p2 = REPO_ROOT / "tasks" / task_id / "prompt_p2.md"
    if p2.is_file():
        prompt_md += "\n\n=== PHASE 2 SPECIFICATION ===\n" + p2.read_text(encoding="utf-8")
    empty_deliv = tmp_path / "empty_deliverables"
    empty_deliv.mkdir()
    state = _format_blind_state(prompt_md, package, empty_deliv)

    for marker in ("[patch truncated", "[deliverable truncated", "[state truncated"):
        assert marker not in state, f"{task_id}: son state'te {marker} var"
    for needle in needles:
        assert needle in state, f"{task_id}: son state'te '{needle}' yok"


def test_jev_package_skips_junk_files(tmp_path: Path) -> None:
    starter = tmp_path / "starter"
    ws = tmp_path / "ws"
    (starter / "src").mkdir(parents=True)
    (ws / "src").mkdir(parents=True)
    (starter / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    for junk in (".pytest_cache/README.md", "__pycache__/a.pyc", ".venv/lib/x.py"):
        path = ws / junk
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("junk", encoding="utf-8")

    package = build_jev_package(starter, ws)
    assert "a.py" in package and "x = 2" in package
    assert "junk" not in package
    for marker in (".pytest_cache", "__pycache__", ".venv"):
        assert marker not in package


def test_dry_run_judge_builds_package_without_writing_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--dry-run-judge` paketi kurar, API çağırmaz ve kanıt dosyası yazmaz."""
    starter, ws = _golden_workspace(tmp_path, "t2_plan_heavy", ("solution.sh",))
    captured: dict[str, object] = {}

    def fake_judge_run_blinded(root, study_dir, run_id, task_id, blind_code, **kwargs):
        captured["dry_run"] = kwargs.get("dry_run")
        patch_path = Path(study_dir) / "runs" / run_id / "capture" / "workspace.patch"
        captured["package"] = patch_path.read_text(encoding="utf-8")
        return JudgeResult(
            run_id=run_id,
            blind_code=blind_code,
            judge_model="jev-1.14.0",
            items=[],
            complete=False,
        )

    monkeypatch.setattr("experiment.judge_state_packaged", fake_judge_run_blinded)

    # GERÇEK artifacts dizinine dokunmamak için geçici kök kullanılır
    tmp_root = _task_root(tmp_path / "root", "t2_plan_heavy")
    evidence_path = _golden_jev_evidence_path(tmp_root, "t2_plan_heavy")
    before = evidence_path.read_bytes() if evidence_path.is_file() else None

    run_golden_jev(tmp_root, "t2_plan_heavy", starter, ws, dry_run=True)

    package = str(captured["package"])
    assert captured["dry_run"] is True
    assert ".pytest_cache" not in package
    after = evidence_path.read_bytes() if evidence_path.is_file() else None
    assert after == before, "dry-run kanıt dosyasını değiştirmemeli"
    assert not evidence_path.exists(), "dry-run kanıt yazmamalı"


def test_packager_hash_covers_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Packager parmak izi sabitleri de kapsar: sabit değişince kanıt `stale` olur."""

    root = _task_root(tmp_path)
    _write_evidence(root, "t1_spec_heavy", _evidence_payload(root, "t1_spec_heavy"))
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "ok"
    baseline = packager_sha256()

    monkeypatch.setattr("probes.jev_package.JEV_PACKAGE_MAX_CHARS", JEV_PACKAGE_MAX_CHARS - 1)
    assert packager_sha256() != baseline, "bütçe sabiti hash'e girmiyor"
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "stale"

    monkeypatch.undo()
    assert packager_sha256() == baseline
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "ok"

    # Dışlama listesi de parmak izine girer
    reduced = JEV_PACKAGE_SKIP_DIRS - {".pytest_cache"}
    monkeypatch.setattr("probes.jev_package.JEV_PACKAGE_SKIP_DIRS", reduced)
    assert packager_sha256() != baseline, "dışlama listesi hash'e girmiyor"
    assert load_golden_jev_evidence(root, "t1_spec_heavy")["status"] == "stale"


def test_blind_state_truncates_oversized_package(tmp_path: Path) -> None:
    """Negatif kontrol: bütçeyi aşan paket gerçekten kesiliyor mu (marker üretiyor mu)?

    Bu test olmadan "kesme yok" iddiası, kesme mekanizmasının hâlâ çalıştığını kanıtlamaz.
    """
    deliv = tmp_path / "empty_deliverables"
    deliv.mkdir()
    prompt = "P" * 2_000

    oversized = _format_blind_state(prompt, "X" * 40_000, deliv)
    assert "[patch truncated" in oversized, "40k paket kesilmedi: negatif kontrol işlemiyor"

    small = _format_blind_state(prompt, "Y" * 20_000, deliv)
    assert "[patch truncated" not in small


def test_gate_item_failure_blocks_gate() -> None:
    jev = _jev(
        [
            ("pass", False, _passes("pass", "pass")),
            ("fail", False, _passes("fail", "fail")),
        ]
    )
    # item-1 kapıya giren bir kalem (bilgi amaçlı listede değil)
    jev.items[1].item_id = "t2_cli_json_backward_compat"
    assert golden_jev_passed(jev) is False


def test_informational_items_are_listed_in_checks() -> None:
    """Rapor dökümü: kapı görevinde tüm kalemler kapıya girer; kapsam dışı görevde hiçbiri."""
    jev = _jev([("pass", False, _passes("pass", "pass")), ("pass", False, _passes("pass", "pass"))])
    checks = jev_item_checks(jev)
    assert all(c["counts_toward_gate"] is True for c in checks)
    assert all(c["informational_reason"] is None for c in checks)

    scoped = jev_item_checks(jev, task_counts_toward_gate=False)
    assert all(c["counts_toward_gate"] is False for c in scoped)
    assert all("kapsam dışı" in (c["informational_reason"] or "") for c in scoped)


def test_gate_item_count_is_six() -> None:
    """Kapıya giren kalem sayısı 6: t1 x2 + t2 x2 + t4 x2 (t3 kapsam dışı)."""
    from evalcore.judge import load_task_judge_items

    gate_items: list[str] = []
    for task_id in ("t1_spec_heavy", "t2_plan_heavy", "t4_handoff_ledger"):
        items, _visuals = load_task_judge_items(REPO_ROOT, task_id)
        gate_items.extend(
            item["id"] for item in items if item["id"] not in GATE_D_INFORMATIONAL_ITEMS
        )
    assert len(gate_items) == 6
    assert set(gate_items) == {
        "t1_decimal_quantization_no_float",
        "t1_clean_modular_boundaries",
        "t2_cli_json_backward_compat",
        "t2_modular_dag_state_separation",
        "t4_double_entry_and_immutability",
        "t4_upcasting_and_snapshot_compat",
    }
    assert GATE_D_INFORMATIONAL_ITEMS == {}

def _judge_fixture(tmp_path: Path, patch_text: str = "pkg-A") -> tuple[Path, Path]:
    root = tmp_path / "root"
    (root / "tasks" / "t1_spec_heavy").mkdir(parents=True)
    (root / "tasks" / "t1_spec_heavy" / "prompt.md").write_text("görev", encoding="utf-8")
    run_dir = root / "study" / "runs" / "R1"
    (run_dir / "capture").mkdir(parents=True)
    (run_dir / "deliverables" / "src").mkdir(parents=True)
    # kör paket, arşiv workspace'inden kurulur (deliverables / workspace_final)
    (run_dir / "deliverables" / "src" / "a.py").write_text(patch_text, encoding="utf-8")
    return root, run_dir


def _fake_judge(calls: list[str], existed: list[bool]):
    def _inner(root_, study, run_id, task_id, blind_code, **kwargs):
        cache = jev_cache_dir(study)
        calls.append(blind_code)
        existed.append((cache / f"{blind_code}.pass1.response.json").is_file())
        state_text = kwargs.get("state_text") or package_blind_state(
            root_, task_id, study / "runs" / run_id
        )
        for pass_no in (1, 2):
            (cache / f"{blind_code}.pass{pass_no}.request.json").write_text(
                json.dumps({"model": "jev-1.14.0", "state": state_text, "questions": {}}),
                encoding="utf-8",
            )
            (cache / f"{blind_code}.pass{pass_no}.response.json").write_text(
                json.dumps({"answers": {}}), encoding="utf-8"
            )
        return JudgeResult(
            run_id=run_id, blind_code=blind_code, judge_model="jev-1.14.0", items=[], complete=False
        )

    return _inner


def test_jev_cache_same_package_is_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _run = _judge_fixture(tmp_path)
    calls: list[str] = []
    existed: list[bool] = []
    monkeypatch.setattr("experiment.judge_state_packaged", _fake_judge(calls, existed))

    _first, info1 = judge_blinded_with_fresh_cache(
        root, root / "study", "R1", "t1_spec_heavy", "CODE"
    )
    _second, info2 = judge_blinded_with_fresh_cache(
        root, root / "study", "R1", "t1_spec_heavy", "CODE"
    )
    assert calls == ["CODE", "CODE"]
    assert info1["cache_removed"] == []
    assert info2["cache_removed"] == []
    assert info2["passes"][0]["reused_from_cache"] is True
    assert existed == [False, True]


def test_jev_cache_changed_package_invalidates_old_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, run = _judge_fixture(tmp_path)
    calls: list[str] = []
    existed: list[bool] = []
    monkeypatch.setattr("experiment.judge_state_packaged", _fake_judge(calls, existed))

    judge_blinded_with_fresh_cache(root, root / "study", "R1", "t1_spec_heavy", "CODE")
    # paket değişti (yeni çıktı)
    (run / "deliverables" / "src" / "a.py").write_text("pkg-B farklı içerik", encoding="utf-8")

    _result, info = judge_blinded_with_fresh_cache(
        root, root / "study", "R1", "t1_spec_heavy", "CODE"
    )
    assert len(calls) == 2
    assert set(info["cache_removed"]) == {
        "CODE.pass1.response.json",
        "CODE.pass2.response.json",
    }
    # Eski cevap çağrı ANINDA yoktu: yeniden üretildi
    assert existed == [False, False]
    assert info["passes"][0]["reused_from_cache"] is False


def test_jev_cache_older_response_than_request_is_invalidated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _run = _judge_fixture(tmp_path)
    calls: list[str] = []
    existed: list[bool] = []
    monkeypatch.setattr("experiment.judge_state_packaged", _fake_judge(calls, existed))
    judge_blinded_with_fresh_cache(root, root / "study", "R1", "t1_spec_heavy", "CODE")

    cache = jev_cache_dir(root / "study")
    request = cache / "CODE.pass1.request.json"
    response = cache / "CODE.pass1.response.json"
    os.utime(response, (request.stat().st_mtime - 60, request.stat().st_mtime - 60))

    _result, info = judge_blinded_with_fresh_cache(
        root, root / "study", "R1", "t1_spec_heavy", "CODE"
    )
    assert "CODE.pass1.response.json" in info["cache_removed"]


def test_jev_cache_purge_flag_removes_responses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _run = _judge_fixture(tmp_path)
    calls: list[str] = []
    existed: list[bool] = []
    monkeypatch.setattr("experiment.judge_state_packaged", _fake_judge(calls, existed))
    judge_blinded_with_fresh_cache(root, root / "study", "R1", "t1_spec_heavy", "CODE")

    _result, info = judge_blinded_with_fresh_cache(
        root, root / "study", "R1", "t1_spec_heavy", "CODE", purge=True
    )
    removed = set(info["cache_removed"])
    assert "CODE.pass1.response.json" in removed
    assert "CODE.pass1.request.json" in removed
    assert info["passes"][0]["reused_from_cache"] is False


def test_purge_flag_is_wired_in_cli() -> None:
    out = subprocess.run(
        [str(REPO_ROOT / ".venv/bin/python"), "experiment.py", "validate-golden", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert "--purge-jev-cache" in out


@pytest.mark.parametrize(
    ("run_id", "task_id", "full_file"),
    [
        ("CAL-t2-R0-opus-4", "t2_plan_heavy", "src/workflow/executor.py"),
        ("CAL-t4-R0-opus-2", "t4_handoff_ledger", "src/ledger/engine.py"),
    ],
)
def test_archived_run_state_is_untruncated(run_id: str, task_id: str, full_file: str) -> None:
    """Gerçek bir kalibrasyon koşusunun arşiv workspace'i kesmesiz state üretmeli."""
    run_dir = REPO_ROOT / "artifacts" / "calibration-v1" / "runs" / run_id
    workspace = run_dir / "workspace_final"
    if not workspace.is_dir():
        pytest.skip(f"arşiv yok: {run_id}")

    state = package_blind_state(REPO_ROOT, task_id, run_dir)

    for marker in ("[patch truncated", "[deliverable truncated", "[state truncated"):
        assert marker not in state, f"{run_id}: {marker} hâlâ var"
    assert ".pytest_cache" not in state
    assert "__pycache__" not in state
    assert len(state) < 76_000, "evalcore state sınırına dayandı"

    full_text = (workspace / full_file).read_text(encoding="utf-8")
    assert full_text.strip() in state, f"{run_id}: {full_file} tam olarak pakette yok"


def _rejudge_fixture(tmp_path: Path) -> Path:
    """Tek koşulu olan geçici study kökü."""
    root = tmp_path / "root"
    (root / "specs").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "specs/study.yaml", root / "specs/study.yaml")
    task = root / "tasks" / "t1_spec_heavy"
    task.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "tasks/t1_spec_heavy/task.yaml", task / "task.yaml")
    shutil.copy(REPO_ROOT / "tasks/t1_spec_heavy/prompt.md", task / "prompt.md")

    from datetime import UTC, datetime

    from evalcore.schemas import MatrixRow, RunManifest

    run = root / "artifacts" / "calibration-v1" / "runs" / "R1"
    (run / "deliverables" / "src").mkdir(parents=True)
    (run / "deliverables" / "src" / "a.py").write_text("PAKET-ICERIK\n", encoding="utf-8")
    row = MatrixRow(
        run_id="R1",
        study_id="calibration-v1",
        phase="calibration",
        task_id="t1_spec_heavy",
        condition="R0",
        provider="claude",
        model="claude-sonnet-5-5",
        repeat=1,
    )
    manifest = RunManifest(
        run_id="R1",
        study_id="calibration-v1",
        attempt_id="attempt-1",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
    )
    (run / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    (run / "grade.json").write_text('{"grade": "eski"}', encoding="utf-8")
    (run / "trace.json").write_text('{"trace": "eski"}', encoding="utf-8")
    (run / "judge.json").write_text('{"judge": "eski"}', encoding="utf-8")
    (run / "scorecard.json").write_text(
        json.dumps({"run_id": "R1", "product_score": 5.0}), encoding="utf-8"
    )
    return root


def test_rejudge_archives_previous_judge_and_keeps_grade(tmp_path: Path, monkeypatch) -> None:
    """rejudge: eski judge.json arşivlenir, grade/trace değişmez, temiz state, rapor yenilenir."""
    from types import SimpleNamespace

    root = _rejudge_fixture(tmp_path)
    run = root / "artifacts" / "calibration-v1" / "runs" / "R1"
    grade_before = (run / "grade.json").read_bytes()
    trace_before = (run / "trace.json").read_bytes()
    judge_before = (run / "judge.json").read_bytes()

    captured: dict[str, object] = {}

    def fake_judge_state(root_, study, run_id, task_id, blind_code, **kwargs):
        captured["state"] = kwargs.get("state_text")
        captured["purge"] = kwargs.get("purge")
        (study / "runs" / run_id / "judge.json").write_text('{"judge": "yeni"}', encoding="utf-8")
        return (
            JudgeResult(
                run_id=run_id, blind_code=blind_code, judge_model="jev-1.14.0", items=[], complete=False
            ),
            {},
        )

    def fake_score_study(root_, study_id):
        return [SimpleNamespace(run_id="R1", product_score=7.0)]

    report_calls: list[str] = []

    def fake_report(root_, study_id):
        report_calls.append(study_id)
        return {
            "all_gates_passed": True,
            "scope": {"matrix_complete": True},
            "cells": [{"cell_passed": True}],
            "gate_d": {"status": "passed"},
            "gate_e": {"passed": True},
        }

    monkeypatch.setattr("experiment.judge_state_packaged", fake_judge_state)
    monkeypatch.setattr("experiment.score_study", fake_score_study)
    monkeypatch.setattr("experiment.write_calibration_report", fake_report)

    summary = rejudge_study(root, "calibration-v1", allow_stale_freeze=True)

    assert summary["rejudged_count"] == 1 and summary["skipped_count"] == 0
    assert summary["runs"][0]["old_product_score"] == 5.0
    assert summary["runs"][0]["new_product_score"] == 7.0
    assert summary["runs"][0]["delta"] == 2.0
    assert summary["runs"][0]["state_chars"] > summary["runs"][0]["package_chars"]
    assert summary["runs"][0]["omitted_count"] == 0
    assert summary["all_gates_passed"] is True
    assert report_calls == ["calibration-v1"]

    archived = sorted(run.glob("judge.prev.*.json"))
    assert len(archived) == 1, "eski judge zaman damgalı arşivlenmedi"
    assert archived[0].read_bytes() == judge_before
    assert (run / "judge.json").read_text(encoding="utf-8") == '{"judge": "yeni"}'
    assert (run / "grade.json").read_bytes() == grade_before, "grade.json değişmemeli"
    assert (run / "trace.json").read_bytes() == trace_before, "trace.json değişmemeli"

    state = str(captured["state"])
    assert "[patch truncated" not in state and "[deliverable truncated" not in state
    assert "PAKET-ICERIK" in state


def test_rejudge_task_filter_and_purge(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    root = _rejudge_fixture(tmp_path)
    study = root / "artifacts" / "calibration-v1"
    cache = study / "blind" / "jev_raw"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "CODE.pass1.response.json").write_text("{}", encoding="utf-8")
    (cache / "CODE.pass1.request.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr("experiment.ensure_blind_mapping", lambda *a, **k: {"R1": "CODE"})

    def fake_judge_state(root_, study_dir, run_id, task_id, blind_code, **kwargs):
        return (
            JudgeResult(
                run_id=run_id, blind_code=blind_code, judge_model="jev-1.14.0", items=[], complete=False
            ),
            {},
        )

    monkeypatch.setattr("experiment.judge_state_packaged", fake_judge_state)
    monkeypatch.setattr(
        "experiment.score_study", lambda root_, study_id: [SimpleNamespace(run_id="R1", product_score=6.0)]
    )
    monkeypatch.setattr(
        "experiment.write_calibration_report",
        lambda root_, study_id: {
            "all_gates_passed": False,
            "scope": {"matrix_complete": True},
            "cells": [],
            "gate_d": {"status": "failed"},
            "gate_e": {"passed": True},
        },
    )

    # eşleşmeyen filtre -> koşu atlanır
    summary = rejudge_study(root, "calibration-v1", tasks={"t4_handoff_ledger"}, allow_stale_freeze=True)
    assert summary["rejudged_count"] == 0
    assert summary["skipped_runs"] == ["R1"]

    # filtre eşleşsin ve purge çalışsın (mapping blind code'u rejudge üretir)
    summary = rejudge_study(
        root, "calibration-v1", tasks={"t1_spec_heavy"}, purge_jev_cache=True, allow_stale_freeze=True
    )
    assert summary["rejudged_count"] == 1
    assert summary["runs"][0]["cache_removed"], "purge hiçbir dosya silmedi"
    assert not (cache / "CODE.pass1.response.json").exists(), "purge cache dosyasını silmedi"


def test_rejudge_requires_explicit_stale_freeze(tmp_path: Path) -> None:
    root = _rejudge_fixture(tmp_path)
    with pytest.raises(FrozenInputsDriftError, match="allow-stale-freeze"):
        rejudge_study(root, "calibration-v1")


def test_rejudge_dry_run_writes_nothing(tmp_path: Path, monkeypatch) -> None:
    """--dry-run: hiç yargılama/çağrı yok, dosya yazılmaz, yalnız liste ve paket boyutu."""
    root = _rejudge_fixture(tmp_path)
    run = root / "artifacts" / "calibration-v1" / "runs" / "R1"
    judge_before = (run / "judge.json").read_bytes()

    called: list[str] = []
    monkeypatch.setattr(
        "experiment.judge_state_packaged",
        lambda *a, **k: called.append("judge"),
    )
    monkeypatch.setattr("experiment.score_study", lambda *a, **k: called.append("score"))
    monkeypatch.setattr(
        "experiment.write_calibration_report", lambda *a, **k: called.append("report")
    )

    summary = rejudge_study(root, "calibration-v1", allow_stale_freeze=True, dry_run=True)

    assert summary["dry_run"] is True
    assert summary["rejudged_count"] == 1
    assert summary["runs"][0]["package_chars"] > 0
    assert summary["runs"][0]["state_chars"] > summary["runs"][0]["package_chars"]
    assert summary["runs"][0]["omitted_files"] == []
    assert called == [], "dry-run hiçbir adımı çalıştırmamalı"
    # dry-run blind mapping yazmamalı
    assert not (root / "artifacts" / "calibration-v1" / "blind" / "blind-key.json").exists()
    assert (run / "judge.json").read_bytes() == judge_before
    assert not list(run.glob("judge.prev.*.json"))


def test_archived_runs_package_has_no_omitted_files() -> None:
    """32 arşiv koşusunun HİÇBİRİNDE bütçe nedeniyle dosya atlanmamalı."""
    study = REPO_ROOT / "artifacts" / "calibration-v1" / "runs"
    if not study.is_dir():
        pytest.skip("arşiv yok")
    run_ids = sorted(p.name for p in study.iterdir() if (p / "manifest.json").is_file())
    if not run_ids:
        pytest.skip("koşu yok")

    worst_state = 0
    offenders: list[tuple[str, list[str]]] = []
    for rid in run_ids:
        manifest = json.loads((study / rid / "manifest.json").read_text(encoding="utf-8"))
        state, info = package_blind_state_detailed(REPO_ROOT, manifest["row"]["task_id"], study / rid)
        worst_state = max(worst_state, info["state_chars"])
        if info["omitted"]:
            offenders.append((rid, info["omitted"]))
        assert "[patch truncated" not in state
        assert "[deliverable truncated" not in state
        assert "[state truncated" not in state

    assert offenders == [], f"atlanan dosyalar: {offenders}"
    assert worst_state < 80_000, f"en büyük state çok büyük: {worst_state}"


def test_opus_added_to_t1_in_main_and_calibration() -> None:
    """Opus t1 dilimi: main'de R0/R3 x k4 = 8, kalibrasyonda t1 R0 x k4 = 4."""
    spec = load_study_spec(REPO_ROOT)
    main_blocks = spec["studies"]["main-v1"]["blocks"]
    opus_t1 = [
        b
        for b in main_blocks
        if b["tasks"] == ["t1_spec_heavy"]
        and any(m["id"] == "claude-opus-5-5" for m in b["models"])
    ]
    assert len(opus_t1) == 1
    assert opus_t1[0]["conditions"] == ["R0", "R3"]
    assert int(opus_t1[0]["repetitions"]) == 4

    cal_blocks = spec["studies"]["calibration-v1"]["blocks"]
    cal_opus = next(b for b in cal_blocks if b["id"] == "cal-opus-t1-r0")
    assert cal_opus["tasks"] == ["t1_spec_heavy"]
    assert cal_opus["conditions"] == ["R0"]
    assert int(cal_opus["repetitions"]) == 4

    # plan çıktısıyla sayısal tutarlılık
    rows = build_matrix(REPO_ROOT, "main-v1")
    opus_t1_rows = [
        r
        for r in rows
        if r.task_id == "t1_spec_heavy" and r.model == "claude-opus-5-5"
    ]
    assert len(opus_t1_rows) == 8
    assert sorted({r.condition for r in opus_t1_rows}) == ["R0", "R3"]

    cal_rows = build_matrix(REPO_ROOT, "calibration-v1")
    cal_opus_t1 = [
        r
        for r in cal_rows
        if r.task_id == "t1_spec_heavy" and r.model == "claude-opus-5-5"
    ]
    assert len(cal_opus_t1) == 4


def test_command_json_is_host_only_during_container_run(tmp_path: Path) -> None:
    """Adım sırasında command.json container'ın göremeyeceği host yolunda; sonra capture'a yazılır."""
    attempt = tmp_path / "attempt"
    capture = attempt / "capture"
    capture.mkdir(parents=True)
    seen: dict[str, object] = {}

    def fake_step_runner(spec, cap):
        target = Path(cap) / "command.json"
        seen["is_symlink"] = target.is_symlink()
        seen["resolved"] = target.resolve()
        # evalcore symlink üzerinden yazar (host-only dosyaya gider)
        target.write_text('{"model": "claude-opus-5-5", "effort": "medium"}', encoding="utf-8")
        return "done"

    wrapped = wrap_host_only_command(fake_step_runner)
    assert wrapped(None, capture) == "done"

    assert seen["is_symlink"] is True, "adım sırasında command.json düz dosya olmamalı"
    assert not Path(seen["resolved"]).is_relative_to(capture), "hedef capture (container mount) içinde"
    assert (attempt / "host-only" / "command.json").is_file()

    final = capture / "command.json"
    assert final.is_file() and not final.is_symlink()
    assert json.loads(final.read_text(encoding="utf-8"))["model"] == "claude-opus-5-5"


def test_stable_run_id_survives_new_block(tmp_path: Path) -> None:
    """Yeni blok eklendiğinde mevcut satırların run_id'leri DEĞİŞMEMELİ."""
    import yaml

    specs = tmp_path / "specs"
    specs.mkdir(parents=True)
    spec = yaml.safe_load((REPO_ROOT / "specs/study.yaml").read_text(encoding="utf-8"))
    (specs / "study.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")

    base_rows = build_matrix(tmp_path, "calibration-v1")
    base_ids = {_cell_key(r): stable_run_id(r) for r in base_rows}

    spec2 = yaml.safe_load((specs / "study.yaml").read_text(encoding="utf-8"))
    spec2["studies"]["calibration-v1"]["blocks"].append(
        {
            "id": "extra-block",
            "tasks": ["t3_handoff_policy"],
            "conditions": ["R0"],
            "repetitions": 2,
            "models": [{"id": "claude-opus-5-5", "provider": "claude", "effort": "medium"}],
        }
    )
    (specs / "study.yaml").write_text(yaml.safe_dump(spec2, sort_keys=False), encoding="utf-8")

    grown_rows = build_matrix(tmp_path, "calibration-v1")
    grown_ids = {_cell_key(r): stable_run_id(r) for r in grown_rows}
    for key, rid in base_ids.items():
        assert grown_ids[key] == rid, f"run_id kaydı: {key} {rid} -> {grown_ids[key]}"


def test_stable_run_ids_are_unique() -> None:
    for study in ("calibration-v1", "main-v1", "smoke-v1", "explore-v1"):
        rows = build_matrix(REPO_ROOT, study)
        ids = [stable_run_id(r) for r in rows]
        assert len(set(ids)) == len(ids), study


def _cell_key(row) -> tuple[str, str, str, int]:
    return (row.task_id, row.condition, row.model, int(row.repeat))


def test_calibration_cells_match_archived_matrix() -> None:
    """Yeni matrisin temel 32 hücresi arşivdeki 32 hücreyle birebir aynı olmalı."""
    archive = REPO_ROOT / "artifacts" / "historical" / "refreeze-3" / "calibration" / "matrix.jsonl"
    if not archive.is_file():
        pytest.skip("arşiv matris yok")
    old_cells = {
        (
            json.loads(line)["task_id"],
            json.loads(line)["condition"],
            json.loads(line)["model"],
            int(json.loads(line)["repeat"]),
        )
        for line in archive.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    new_cells = {_cell_key(r) for r in build_matrix(REPO_ROOT, "calibration-v1")}
    assert old_cells <= new_cells, f"kayıp hücre: {sorted(old_cells - new_cells)[:5]}"
    assert len(new_cells - old_cells) == 4, "yalnız 4 yeni hücre (t1/opus) beklenir"


def test_freeze_writes_stable_run_ids(tmp_path: Path) -> None:
    """`freeze_study_stable` matrix.jsonl + lock içine konumdan bağımsız ID yazmalı."""

    specs = tmp_path / "specs"
    specs.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "specs/study.yaml", specs / "study.yaml")
    try:
        summary = freeze_study_stable(tmp_path, "smoke-v1")
    except RuntimeError as exc:  # Docker imajı yoksa ortam kısıtı
        pytest.skip(f"Docker imajı yok: {exc}")

    rows = build_matrix(tmp_path, "smoke-v1")
    expected = sorted(stable_run_id(r) for r in rows)
    written = [
        json.loads(line)["run_id"]
        for line in (tmp_path / "artifacts/smoke-v1/matrix.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert written == expected, "matrix.jsonl stable ID sırası yanlış"
    assert summary["runs"] == len(rows)

    lock = json.loads((tmp_path / "artifacts/smoke-v1/freeze.lock.json").read_text(encoding="utf-8"))
    assert [r["run_id"] for r in lock["matrix"]] == expected


def _blind_fixture(tmp_path: Path, mapping: dict[str, str]) -> Path:
    study = tmp_path / "study"
    (study / "blind").mkdir(parents=True)
    key = study / "blind" / "blind-key.json"
    key.write_text(json.dumps(mapping, indent=2, sort_keys=True), encoding="utf-8")
    (study / "blind" / "blind-key.sha256").write_text(
        hashlib.sha256(key.read_bytes()).hexdigest() + "\n", encoding="utf-8"
    )
    return study


def test_blind_mapping_migration_keeps_codes(tmp_path: Path) -> None:
    study = _blind_fixture(tmp_path, {"CAL-001": "abcd1234", "CAL-002": "ef567890"})
    mapping = migrate_blind_mapping(study, {"CAL-001": "CAL-t4-R0-opus-2"})

    assert mapping["CAL-t4-R0-opus-2"] == "abcd1234", "kod değişmemeli"
    assert mapping["CAL-002"] == "ef567890"
    assert "CAL-001" not in mapping
    assert (study / "blind" / "blind-key.prev.json").is_file()

    key = study / "blind" / "blind-key.json"
    assert (study / "blind" / "blind-key.sha256").read_text().strip() == hashlib.sha256(
        key.read_bytes()
    ).hexdigest()
    again = ensure_blind_mapping(study, sorted(mapping))
    assert again == mapping, "ensure mevcut kodları değiştirmemeli"
    assert ensure_blind_mapping(study, sorted(mapping)) == mapping


def test_blind_mapping_new_stable_id_gets_new_code(tmp_path: Path) -> None:
    study = _blind_fixture(tmp_path, {"CAL-t4-R0-opus-2": "abcd1234"})
    mapping = ensure_blind_mapping(study, ["CAL-t4-R0-opus-2", "CAL-t1-R0-opus-1"])
    assert mapping["CAL-t4-R0-opus-2"] == "abcd1234"
    new_code = mapping["CAL-t1-R0-opus-1"]
    assert len(new_code) == 8 and new_code != "abcd1234"


def test_run_identities_are_consistent() -> None:
    """Dizin adı == manifest.run_id == manifest.row.run_id == judge/scorecard run_id; legacy farklı."""
    runs_dir = REPO_ROOT / "artifacts" / "calibration-v1" / "runs"
    if not runs_dir.is_dir():
        pytest.skip("koşu arşivi yok")
    checked = 0
    for run_dir in sorted(runs_dir.iterdir()):
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        stable = run_dir.name
        assert manifest["run_id"] == stable, f"{stable}: üst düzey run_id eski"
        assert manifest["row"]["run_id"] == stable, f"{stable}: row.run_id eski"
        legacy = manifest["row"].get("legacy_run_id")
        if legacy is not None:
            assert legacy != stable, f"{stable}: legacy_run_id stable ile aynı olmamalı"
        for name in ("judge.json", "scorecard.json"):
            path = run_dir / name
            if path.is_file():
                assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == stable, (
                    f"{stable}: {name} run_id uyuşmuyor"
                )
        checked += 1
    assert checked >= 32


def test_matrix_source_uses_frozen_stable_ids(tmp_path: Path) -> None:
    specs = tmp_path / "specs"; specs.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "specs/study.yaml", specs / "study.yaml")
    try:
        freeze_study_stable(tmp_path, "smoke-v1")
    except RuntimeError as exc:
        pytest.skip(f"Docker imajı yok: {exc}")

    rows, source = matrix_rows_for_study(tmp_path, "smoke-v1")
    assert source == "frozen"
    expected = sorted(stable_run_id(r) for r in build_matrix(tmp_path, "smoke-v1"))
    assert [r.run_id for r in rows] == expected
    assert all(r.run_id.startswith("CAL-") and "t" in r.run_id for r in rows)


def test_matrix_source_falls_back_without_freeze(tmp_path: Path) -> None:
    specs = tmp_path / "specs"; specs.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "specs/study.yaml", specs / "study.yaml")
    rows, source = matrix_rows_for_study(tmp_path, "smoke-v1")
    assert source == "fallback"
    assert {r.run_id for r in rows} == {f"CAL-{i:03d}" for i in range(1, 11)}, "fallback pozisyonel olmalı"


def test_pending_calibration_rows_are_one_contiguous_slice() -> None:
    """Kalibrasyonda eksik satır varsa yalnız EN SON eklenen dilim eksik olabilir.

    Eksikler dağınık olamaz: aynı (görev, koşul, model) hücresinin 1..N tekrarları.
    Dilim tamamlandığında test boş kümeyle geçer (matris tam).
    """
    study = REPO_ROOT / "artifacts" / "calibration-v1"
    lock_path = study / "freeze.lock.json"
    if not lock_path.is_file():
        pytest.skip("freeze.lock yok")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    pending = [
        r for r in lock["matrix"] if not (study / "runs" / r["run_id"] / "manifest.json").is_file()
    ]
    if not pending:
        return
    cells = {(r["task_id"], r["condition"], r["model"]) for r in pending}
    assert len(cells) == 1, f"eksikler tek hücreye ait değil: {cells}"
    repeats = sorted(int(r["repeat"]) for r in pending)
    assert repeats == list(range(1, len(repeats) + 1)), f"tekrarlar bitişik değil: {repeats}"


def _analyze_fixture(tmp_path: Path) -> Path:
    """Mekanizma katmanı için küçük study kökü: 2 dolu koşu + 1 trace'siz koşu."""
    from evalcore.schemas import GateResults, ScoreCard, TraceSummary

    root = tmp_path / "root"
    runs = root / "artifacts" / "calibration-v1" / "runs"
    runs.mkdir(parents=True)

    def card(run_id: str, condition: str, product: float) -> ScoreCard:
        return ScoreCard(
            run_id=run_id,
            study_id="calibration-v1",
            task_id="t1_spec_heavy",
            condition=condition,
            model="claude-opus-5-5",
            repeat=1,
            status="completed",
            gates=GateResults(),
            product_score=product,
        )

    specs = {
        "R1": ("R0", 7.0, {"artifact_compliance": True, "pre_code_order": True, "tdd_compliance_theater": False}),
        "R2": ("R0", 3.0, {"artifact_compliance": False, "pre_code_order": False, "tdd_compliance_theater": True}),
        "R3": ("R1", 5.0, None),  # trace yok: veri eksik -> oran None olmalı
    }
    for run_id, (cond, product, extra) in specs.items():
        slot = runs / run_id
        slot.mkdir()
        (slot / "scorecard.json").write_text(
            card(run_id, cond, product).model_dump_json(indent=2), encoding="utf-8"
        )
        if extra is not None:
            trace = TraceSummary(run_id=run_id, extra=extra)
            (slot / "trace.json").write_text(trace.model_dump_json(indent=2), encoding="utf-8")
    return root


def test_analyze_reads_mechanism_metrics_from_flat_extra(tmp_path: Path) -> None:
    """Regresyon: `probes/sdd_probe.py` metrikleri `extra` içine düz yazar.

    Eski kod `extra["sdd"]` okuduğu için tüm mekanizma oranları 0.0 çıkıyordu.
    """
    from experiment import analyze_study

    root = _analyze_fixture(tmp_path)
    report = analyze_study(root, "calibration-v1")
    cells = {(c["condition"], c["model"]): c for c in report["table3_mechanism_layer"]}

    r0 = cells[("R0", "claude-opus-5-5")]
    assert r0["n"] == 2 and r0["mechanism_n"] == 2
    assert r0["artifact_compliance_rate"] == 0.5, "düz `extra` anahtarı okunmuyor (0.0 maskesi)"
    assert r0["pre_code_order_rate"] == 0.5
    assert r0["tdd_theater_rate"] == 0.5
    assert r0["schema_contamination_rate"] == 0.0, "gerçek sıfır 0.0 olarak kalmalı"

    # Trace'i olmayan koşul: veri yok, 0.0 değil None yazılmalı.
    r1 = cells[("R1", "claude-opus-5-5")]
    assert r1["n"] == 1 and r1["mechanism_n"] == 0
    for key in (
        "artifact_compliance_rate",
        "pre_code_order_rate",
        "schema_contamination_rate",
        "artifact_drift_rate",
        "tdd_red_green_rate",
        "tdd_theater_rate",
        "opus_code_leak_rate",
    ):
        assert r1[key] is None, f"{key} veri yokken None olmalı (0.0 maskesi kaldırıldı)"

    # Rapor yalnız `artifacts/reports/` altına yazılır (specs/ = girdi, artifacts/reports = çıktı).
    assert report["report_paths"] == ["artifacts/reports/calibration-v1_analysis.json"]
    for rel in report["report_paths"]:
        written = json.loads((root / rel).read_text(encoding="utf-8"))
        assert written["table3_mechanism_layer"] == report["table3_mechanism_layer"]
