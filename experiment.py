"""Experiment entry point, Gate 0 env-pin verification, and CLI for `sdd-artifacts-planning-eval`."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import inspect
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
from evalcore.config import ASSETS_DIR, build_matrix, load_rubric_spec, load_study_spec
from evalcore.injectors.registry import register_injector
from evalcore.judge import ensure_blind_mapping
from evalcore.probes.builtin import register_probe_analyzer
from evalcore.runner import (
    collect_study_hashes,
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
    JudgeResult,
    MatrixRow,
    RunManifest,
    ScoreCard,
    TraceSummary,
)
from evalcore.scoring import compute_pass_at_1, compute_pass_pow_k, compute_scorecard

from injectors.sdd_protocol import SddProtocolInjector
from probes.blinding_filter import (
    BlindingBreachError,
    build_clean_blind_state,
    compose_blind_state,
    judge_state_packaged,
    package_blind_state,
    package_blind_state_detailed,
)
from probes.jev_package import build_jev_package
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
    # Ana matris kadar kalibrasyon, smoke ve keşif study'lerindeki modeller de pinli olmalı
    # (explore-v1: claude-haiku-5-5, gpt-6-luna dâhil).
    study_models: set[str] = set()
    for study in (study_spec.get("studies") or {}).values():
        for blk in study.get("blocks") or []:
            for m in blk.get("models") or []:
                study_models.add(str(m["id"]))
    pinned_models = {str(v) for v in models_cfg.values() if str(v).strip()}
    unknown_models = study_models - pinned_models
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


def matrix_rows_for_study(root: Path, study_id: str) -> tuple[list[MatrixRow], str]:
    """Koşulacak satırların TEK kaynağı: freeze varsa `lock.matrix` (stable ID), yoksa fallback.

    evalcore `build_matrix` satırları seed ile karıştırıp pozisyonel ID veriyor; freeze ise
    konumdan bağımsız stable ID yazıyor. İkisini karıştırmak aynı hücreleri ikinci kez koşturuyordu.
    """
    try:
        lock = load_or_verify_freeze(root, study_id)
    except FileNotFoundError:
        lock = None
    except ValueError as exc:
        raise FrozenInputsDriftError(f"Freeze doğrulanamadı: {exc}") from exc
    if lock is not None:
        return list(lock.matrix), "frozen"
    spec = load_study_spec(root)
    rows = _balanced_matrix(build_matrix(root, study_id), int(spec["studies"][study_id]["seed"]))
    return rows, "fallback"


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
    purge_jev_cache: bool = False,
) -> list[ScoreCard]:
    rows, matrix_source = matrix_rows_for_study(root, study_id)
    if matrix_source == "frozen":
        verify_extra_hashes(root, study_id)
    sdir = study_dir(root, study_id)
    print(
        f"[MATRIX] study={study_id} source={matrix_source} rows={len(rows)} "
        f"(frozen stable ID'ler)"
        if matrix_source == "frozen"
        else f"[MATRIX] study={study_id} source=fallback rows={len(rows)} (freeze yok: build_matrix)",
        flush=True,
    )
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
    try:
        lock = load_or_verify_freeze(root, study_id)
        if matrix_source == "frozen":
            rows = list(lock.matrix)
        cli_versions = dict(lock.cli_versions or {})
    except FileNotFoundError:
        # freeze yok (fallback): sürüm bilgisini study runtime'ından al
        runtime = (load_study_spec(root).get("runtime") or {})
        cli_versions = dict(runtime.get("cli_versions") or {})
        if runtime.get("claude_cli_version") and "claude" not in cli_versions:
            cli_versions["claude"] = str(runtime["claude_cli_version"])
        if runtime.get("codex_cli_version") and "codex" not in cli_versions:
            cli_versions["codex"] = str(runtime["codex_cli_version"])
    scheduler.execute_matrix(
        root,
        study_id,
        rows,
        cli_versions=cli_versions,
        claude_cli_version=cli_versions.get("claude"),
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
            judge_blinded_with_fresh_cache(
                root,
                sdir,
                rid,
                manifest.row.task_id,
                mapping[rid],
                dry_run=dry_run_judge,
                purge=purge_jev_cache,
            )

    return score_study(root, study_id)


# Rapor yolları: `specs/` yalnız GİRDİDİR (evalcore freeze hash'i tüm specs/ ağacını kapsar).
# Üretilen her rapor `artifacts/reports/` altına yazılır; böylece rapor yazımı freeze kilidini kırmaz.
REPORTS_DIR = Path("artifacts") / "reports"
HARNESS_REPORT_NAME = "harness-support.json"
CALIBRATION_REPORT_NAME = "calibration-report.json"
GOLDEN_JEV_DIRNAME = "golden-jev"
GOLDEN_JEV_SUBDIR = REPORTS_DIR / GOLDEN_JEV_DIRNAME


EXTRA_HASH_DIRS = ("injectors", "runners")
EXTRA_HASH_FILENAME = "extra_hashes.json"


class FrozenInputsDriftError(RuntimeError):
    """Freeze sonrası enjeksiyon (injectors/) veya orkestrasyon (runners/) kodu değişmiş."""


def collect_extra_hashes(root: Path) -> dict[str, str]:
    """Freeze kilidinin kapsamadığı enjeksiyon/orkestrasyon girdilerinin SHA-256'ları.

    `evalcore.collect_study_hashes` bu iki dizini hash'lemediği için ayrı kilitlenir.
    Kapsam dosya türüyle sınırlı DEĞİLDİR: `injectors/` ve `runners/` altındaki davranışı
    etkileyen her dosya (`.py`, `.json`, `.yaml`, `.sh`, şablon vb.) kilitlenir; yalnız
    `__pycache__`, nokta dosyaları ve derlenmiş önbellek artıkları (`.pyc`, `.pyo`) hariç.
    Hem freeze hem doğrulama bu tek fonksiyonu kullanır (kopyala-yapıştır liste yok).
    """
    hashes: dict[str, str] = {}
    for rel_dir in EXTRA_HASH_DIRS:
        base = root / rel_dir
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if "__pycache__" in p.parts or p.name.startswith("."):
                continue
            if p.suffix in (".pyc", ".pyo"):
                continue
            hashes[str(p.relative_to(root))] = _sha256_file(p)
    return hashes


def write_extra_hashes(root: Path, study_id: str) -> dict[str, str]:
    """`artifacts/<study>/extra_hashes.json` yazar (freeze komutu kullanır)."""
    hashes = collect_extra_hashes(root)
    sdir = study_dir(root, study_id)
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / EXTRA_HASH_FILENAME).write_text(
        json.dumps(hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return hashes


def verify_extra_hashes(root: Path, study_id: str) -> dict[str, str]:
    """Koşu başlamadan enjeksiyon/orkestrasyon kilidini doğrular; uyuşmazsa koşuyu durdurur."""
    path = study_dir(root, study_id) / EXTRA_HASH_FILENAME
    if not path.is_file():
        raise FrozenInputsDriftError(
            f"'{study_id}' için {EXTRA_HASH_FILENAME} yok: enjeksiyon kilidi doğrulanamıyor. "
            f"Yeniden freeze gerekli -> .venv/bin/python experiment.py freeze --study {study_id}"
        )
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FrozenInputsDriftError(
            f"'{study_id}' için {EXTRA_HASH_FILENAME} okunamadı ({exc}). "
            f"Yeniden freeze gerekli -> .venv/bin/python experiment.py freeze --study {study_id}"
        ) from exc
    if not isinstance(recorded, dict):
        raise FrozenInputsDriftError(
            f"'{study_id}' için {EXTRA_HASH_FILENAME} beklenen biçimde değil "
            f"({type(recorded).__name__}); sözlük bekleniyordu. "
            f"Yeniden freeze gerekli -> .venv/bin/python experiment.py freeze --study {study_id}"
        )
    current = collect_extra_hashes(root)
    changed = sorted(
        key for key in set(recorded) | set(current) if recorded.get(key) != current.get(key)
    )
    if changed:
        raise FrozenInputsDriftError(
            f"Enjeksiyon/orkestrasyon kodu freeze sonrası değişti ({len(changed)} dosya): "
            + ", ".join(changed)
            + f". Koşu başlatılmadı. Yeniden freeze -> "
            f".venv/bin/python experiment.py freeze --study {study_id}"
        )
    return current


def reports_root(root: Path) -> Path:
    """`artifacts/reports/` dizinini (gerekirse oluşturup) döndürür."""
    path = root / REPORTS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path
GOLDEN_JEV_SCHEMA_VERSION = 2
# Paketleme mantığı değişince eski kanıt otomatik geçersiz olsun: sürüm + kod parmak izi.
GOLDEN_JEV_PACKAGE_VERSION = 2

def packager_sha256() -> str:
    """Paketleme kodunun + sabitlerinin parmak izi; değişirse eski kanıt `stale` olur."""
    h = hashlib.sha256()
    # Sabitler de parmak izine girer: eşik/dışlama listesi değişirse kanıt bayatlar.
    from probes import jev_package as packaging

    h.update(repr((
        GOLDEN_JEV_PACKAGE_VERSION,
        packaging.JEV_PACKAGE_MAX_CHARS,
        tuple(sorted(packaging.JEV_PACKAGE_SKIP_DIRS)),
        tuple(sorted(packaging.JEV_PACKAGE_SKIP_SUFFIXES)),
        tuple(sorted(packaging.JEV_PACKAGE_SKIP_NAMES)),
    )).encode("utf-8"))
    h.update(b"\0")
    for fn in (packaging.build_jev_package, packaging._jev_excluded, packaging._line_counts):
        h.update(inspect.getsource(fn).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


# Kapı D kuralı — PROTOCOL.md §4.2 (12 Aralık 2026, 2. revizyon).
# score_fraction ve product_score için EŞİK YOK; ikisi de yalnız raporlanır.
GATE_D_ITEM_PASSES_REQUIRED = 2

# Kapıya GİRMEYEN kalemler. 12-13 Aralık 2026'da iki kalem (t2_modular_dag_state_separation,
# t4_upcasting_and_snapshot_compat) geçici olarak kapı dışındaydı; kesik kanıt düzeltildikten
# sonra temiz paketle iki geçişte de `pass` aldıkları için 13 Aralık'ta kapıya GERİ ALINDI.
# Liste artık boş: kapıya 6 kalem giriyor; yalnız `t3_handoff_policy` görev kapsamı dışı olduğu
# için onun 2 kalemi bilgi amaçlı raporlanır.
GATE_D_INFORMATIONAL_ITEMS: dict[str, str] = {}


def golden_jev_passed(jev: JudgeResult | None) -> bool:
    """Kapı D kuralı: Jev tam + her kalemde iki bağımsız geçiş de `pass` + insan incelemesi yok.

    Puan eşiği yoktur: Jev olasılıksal skor ürettiği için `score_fraction`/`product_score`
    yalnız raporlanır (PROTOCOL.md §4.2, 12 Aralık 2026 revizyonu).
    """
    if jev is None or not jev.complete or not jev.items:
        return False
    gate_items = [item for item in jev.items if item.item_id not in GATE_D_INFORMATIONAL_ITEMS]
    if not gate_items:
        return False
    for item in gate_items:
        if item.value != "pass" or item.needs_human_review:
            return False
        choices = [str(p.choice).lower() for p in item.passes if p.choice]
        if len(choices) < GATE_D_ITEM_PASSES_REQUIRED:
            return False
        if any(choice != "pass" for choice in choices):
            return False
    return True


def jev_item_checks(
    jev: JudgeResult | None, *, task_counts_toward_gate: bool = True
) -> list[dict[str, Any]]:
    """Rapor için kalem bazlı döküm: geçişler, insan incelemesi ve kapıya girip girmediği."""
    if jev is None:
        return []
    out: list[dict[str, Any]] = []
    for item in jev.items:
        choices = [str(p.choice).lower() if p.choice else None for p in item.passes]
        informational_reason = None
        if not task_counts_toward_gate:
            informational_reason = "görev bu hafta kapsam dışı (out_of_scope)"
        elif item.item_id in GATE_D_INFORMATIONAL_ITEMS:
            informational_reason = GATE_D_INFORMATIONAL_ITEMS[item.item_id]
        out.append(
            {
                "item_id": item.item_id,
                "value": item.value,
                "score_fraction": item.score_fraction,
                "pass_choices": choices,
                "needs_human_review": item.needs_human_review,
                "both_passes_pass": len(choices) >= GATE_D_ITEM_PASSES_REQUIRED
                and all(c == "pass" for c in choices),
                "counts_toward_gate": informational_reason is None,
                "informational_reason": informational_reason,
            }
        )
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def task_fingerprint(task_dir: Path) -> str:
    """Görev dosyalarının (prompt + starter + grader + solution) birleşik SHA-256'sı."""
    h = hashlib.sha256()
    for p in sorted(task_dir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        h.update(str(p.relative_to(task_dir)).encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _rubric_path(root: Path) -> Path:
    custom = root / "specs" / "rubric-global.yaml"
    return custom if custom.is_file() else Path(ASSETS_DIR) / "rubric-global.yaml"


def rubric_fingerprint(root: Path) -> str:
    path = _rubric_path(root)
    return _sha256_file(path) if path.is_file() else "missing"


def _golden_jev_evidence_path(root: Path, task_id: str) -> Path:
    """Gate D'nin gerçek kör Jev kanıt dosyası (altın çözüm başına tek JSON)."""
    return root / GOLDEN_JEV_SUBDIR / f"{task_id}.json"


def load_golden_jev_evidence(root: Path, task_id: str) -> dict[str, Any]:
    """Jev kanıtını görev/rubrik sürümüne bağlı olarak yükler.

    Dönen `status`: `ok` · `missing` · `stale` (görev/rubrik değişmiş) · `invalid`.
    `stale`/`invalid` kanıt **geçmiş sayılmaz**.
    """
    path = _golden_jev_evidence_path(root, task_id)
    if not path.is_file():
        return {"status": "missing", "jev": None, "reason": "kanıt dosyası yok"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "invalid", "jev": None, "reason": f"okunamadı: {exc}"}
    if not isinstance(data, dict) or data.get("schema_version") != GOLDEN_JEV_SCHEMA_VERSION:
        return {
            "status": "stale",
            "jev": None,
            "reason": "kanıt biçimi eski (paket sürümü alanı yok; tarihsel kayıt korunur)",
        }
    if data.get("package_schema_version") != GOLDEN_JEV_PACKAGE_VERSION:
        return {
            "status": "stale",
            "jev": None,
            "reason": (
                "paketleme sürümü değişmiş "
                f"(kanıt: {data.get('package_schema_version')!r}, beklenen: {GOLDEN_JEV_PACKAGE_VERSION})"
            ),
        }
    if data.get("packager_sha256") != packager_sha256():
        return {
            "status": "stale",
            "jev": None,
            "reason": "paketleme kodu değişmiş (packager parmak izi uyuşmuyor)",
        }
    current_task = task_fingerprint(root / "tasks" / task_id)
    current_rubric = rubric_fingerprint(root)
    if (
        data.get("task_fingerprint") != current_task
        or data.get("rubric_sha256") != current_rubric
    ):
        return {
            "status": "stale",
            "jev": None,
            "reason": "görev veya rubrik değişmiş; Jev kanıtı eskimiş",
            "recorded_task_fingerprint": data.get("task_fingerprint"),
            "current_task_fingerprint": current_task,
            "recorded_rubric_sha256": data.get("rubric_sha256"),
            "current_rubric_sha256": current_rubric,
        }
    try:
        jev = JudgeResult.model_validate(data.get("jev") or {})
    except (ValueError, TypeError) as exc:
        return {"status": "invalid", "jev": None, "reason": f"şema geçersiz: {exc}"}
    return {"status": "ok", "jev": jev, "reason": "görev ve rubrik sürümü güncel"}


JEV_PASSES = (1, 2)


def jev_cache_dir(study_path: Path) -> Path:
    return study_path / "blind" / "jev_raw"


def prepare_jev_cache(
    cache_dir: Path, prefix: str, expected_state_sha: str, *, purge: bool = False
) -> dict[str, Any]:
    """Önbelleği tazele: paket değişmişse veya cevap istekten eskiyse cevabı geçersiz say.

    evalcore yanıtları `blind_code` anahtarıyla yeniden kullanır (`judge.py:345-349`); paket
    değişse bile aynı anahtar döndüğü için eski cevap sessizce dönebiliyordu.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    removed: list[str] = []
    for pass_no in JEV_PASSES:
        request = cache_dir / f"{prefix}.pass{pass_no}.request.json"
        response = cache_dir / f"{prefix}.pass{pass_no}.response.json"
        if purge:
            for path in (request, response):
                if path.is_file():
                    path.unlink()
                    removed.append(path.name)
            continue
        if not response.is_file():
            continue
        stale = not request.is_file()
        if not stale:
            try:
                cached_state = json.loads(request.read_text(encoding="utf-8")).get("state")
            except (OSError, ValueError):
                cached_state = None
            stale = (
                not isinstance(cached_state, str)
                or hashlib.sha256(str(cached_state).encode("utf-8")).hexdigest()
                != expected_state_sha
                or response.stat().st_mtime < request.stat().st_mtime
            )
        if stale:
            response.unlink()
            removed.append(response.name)
    return {
        "removed": removed,
        "expected_state_sha256": expected_state_sha,
        "purge": purge,
    }


def judge_blinded_with_fresh_cache(
    root: Path,
    study_path: Path,
    run_id: str,
    task_id: str,
    blind_code: str,
    *,
    dry_run: bool = False,
    purge: bool = False,
    state_text: str | None = None,
) -> tuple[JudgeResult, dict[str, Any]]:
    """Kesmesiz paket state'i kurar, eski cevap dönmesini engeller ve iz kaydeder."""
    cache_dir = jev_cache_dir(study_path)
    run_dir = study_path / "runs" / run_id
    state = state_text if state_text is not None else package_blind_state(root, task_id, run_dir)
    state_sha = hashlib.sha256(state.encode("utf-8")).hexdigest()
    existed_before = {
        pass_no: (cache_dir / f"{blind_code}.pass{pass_no}.response.json").is_file()
        for pass_no in JEV_PASSES
    }
    prep = prepare_jev_cache(cache_dir, blind_code, state_sha, purge=purge)
    result = judge_state_packaged(
        root,
        study_path,
        run_id,
        task_id,
        blind_code,
        state_text=state,
        dry_run=dry_run,
    )
    passes: list[dict[str, Any]] = []
    api_truncated = False
    for pass_no in JEV_PASSES:
        request = cache_dir / f"{blind_code}.pass{pass_no}.request.json"
        if request.is_file():
            try:
                sent_state = json.loads(request.read_text(encoding="utf-8")).get("state")
            except (OSError, ValueError):
                sent_state = None
            if isinstance(sent_state, str) and hashlib.sha256(
                sent_state.encode("utf-8")
            ).hexdigest() != state_sha:
                api_truncated = True
        response = cache_dir / f"{blind_code}.pass{pass_no}.response.json"
        passes.append(
            {
                "pass": pass_no,
                "response_generated_utc": (
                    datetime.fromtimestamp(response.stat().st_mtime, UTC)
                    .isoformat()
                    .replace("+00:00", "Z")
                    if response.is_file()
                    else None
                ),
                "reused_from_cache": bool(
                    existed_before[pass_no] and response.name not in prep["removed"]
                ),
            }
        )
    info = {
        "package_sha256": state_sha,
        "state_chars": len(state),
        "api_state_truncated": api_truncated,
        "cache_removed": prep["removed"],
        "passes": passes,
        "dry_run": dry_run,
    }
    return result, info


def run_golden_jev(
    root: Path,
    task_id: str,
    starter: Path,
    workspace: Path,
    *,
    dry_run: bool = False,
    purge_cache: bool = False,
) -> JudgeResult:
    """Altın çözüm için GERÇEK kör Jev yolunu çalıştırır — model/API çağrısı YAPAR.

    Yalnız `validate-golden --with-jev` ile, ücretli çağrı yetkisi verildiğinde çalıştırılır.
    Paket `build_jev_package` ile kurulur (çöp hariç, kesme yok); `dry_run=True` yalnız
    paketleme yolunu çalıştırır, API çağırmaz ve kanıt dosyası **yazmaz**.
    Kanıt `artifacts/reports/golden-jev/<task>.json` olarak görev/rubrik parmak iziyle saklanır.
    """
    synth_study = root / GOLDEN_JEV_SUBDIR
    run_dir = synth_study / "runs" / task_id
    if run_dir.exists():
        shutil.rmtree(run_dir)
    (run_dir / "capture").mkdir(parents=True, exist_ok=True)
    # Tüm içerik tek pakette: aynı kaynağı iki kez (patch + deliverables) göndermek
    # 76k'lık hakem bütçesini boşa harcıyordu.
    (run_dir / "deliverables").mkdir(parents=True, exist_ok=True)
    package = build_jev_package(starter, workspace)
    (run_dir / "capture" / "workspace.patch").write_text(package, encoding="utf-8")
    golden_state = compose_blind_state(root, task_id, package)

    jev, cache_info = judge_blinded_with_fresh_cache(
        root,
        synth_study,
        run_id=task_id,
        task_id=task_id,
        blind_code=f"golden-{task_id}",
        dry_run=dry_run,
        purge=purge_cache,
        state_text=golden_state,
    )
    if dry_run:
        return jev
    evidence = {
        "schema_version": GOLDEN_JEV_SCHEMA_VERSION,
        "package_schema_version": GOLDEN_JEV_PACKAGE_VERSION,
        "packager_sha256": packager_sha256(),
        "package_chars": len(package),
        "package_sha256": cache_info["package_sha256"],
        "jev_passes": cache_info["passes"],
        "jev_cache_removed": cache_info["cache_removed"],
        "package_included_files": package.count("=== FILE: "),
        "task_id": task_id,
        "task_fingerprint": task_fingerprint(root / "tasks" / task_id),
        "rubric_sha256": rubric_fingerprint(root),
        "generated_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "jev": json.loads(jev.model_dump_json()),
    }
    out = _golden_jev_evidence_path(root, task_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return jev


def is_gate_task(task_cfg: dict[str, Any]) -> bool:
    """Kapsam dışı (`status: out_of_scope_*`) görevler kapı hesabına girmez."""
    return not str(task_cfg.get("status", "")).startswith("out_of_scope")


def gate_d_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Kapı D özeti. Deterministik hata, `jev_not_run` etiketiyle maskelenmez."""
    gate_results = [r for r in results if r.get("counts_toward_gate", True)]
    det_fail = [r["task_id"] for r in gate_results if r.get("deterministic_tests_passed") is False]
    jev_failed = [r["task_id"] for r in gate_results if r.get("jev_status") == "failed"]
    jev_invalid = [r["task_id"] for r in gate_results if r.get("jev_status") == "invalid"]
    jev_missing = [r["task_id"] for r in gate_results if r.get("jev_status") == "not_run"]
    jev_stale = [r["task_id"] for r in gate_results if r.get("jev_status") == "stale"]

    if not gate_results:
        status = "no_tasks"
    elif all(r.get("ok") for r in gate_results):
        status = "passed"
    elif det_fail or jev_failed or jev_invalid:
        status = "failed"
    elif jev_missing:
        status = "jev_not_run"
    elif jev_stale:
        status = "jev_stale"
    else:
        status = "failed"

    detail = {
        "deterministic_failures": det_fail,
        "jev_failed_tasks": jev_failed,
        "jev_invalid_tasks": jev_invalid,
        "jev_not_run_tasks": jev_missing,
        "jev_stale_tasks": jev_stale,
    }
    return {"status": status, "detail": detail}


def validate_golden_solutions(
    root: Path = REPO_ROOT,
    *,
    with_jev: bool = False,
    dry_run_judge: bool = False,
    purge_jev_cache: bool = False,
    force_rejudge: bool = False,
) -> dict[str, Any]:
    """Gate D — altın çözüm: deterministik testler + **gerçek kör Jev 10/10**.

    Sentetik `pass` üretilmez (PROTOCOL.md §4.2 Kapı D). Jev kanıtı yoksa veya görev/rubrik
    değiştiği için eskimişse görev geçmiş sayılmaz. Kapsam dışı görevler (`status:
    out_of_scope_*`) koşulur ama **bilgi amaçlı** raporlanır, kapıyı etkilemez.
    """
    spec = load_study_spec(root)
    rubric = load_rubric_spec(root)
    results: list[dict[str, Any]] = []

    for tcfg in spec.get("tasks", []):
        tid = tcfg["id"]
        counts_toward_gate = is_gate_task(tcfg)
        task_dir = root / "tasks" / tid
        starter = task_dir / "starter"
        grader_py = task_dir / "grader" / "grade.py"
        if not starter.is_dir() or not grader_py.is_file():
            results.append(
                {
                    "task_id": tid,
                    "ok": False,
                    "counts_toward_gate": counts_toward_gate,
                    "deterministic_tests_passed": False,
                    "jev_status": "not_run",
                    "error": "Missing starter or grader",
                }
            )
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
            failed_phase = ""
            if is_regime_b:
                p1_proc = subprocess.run(
                    ["bash", str(task_dir / "solution_p1.sh")],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if p1_proc.returncode != 0:
                    failed_phase = f"solution_p1.sh failed: {p1_proc.stderr}"
                else:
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
                        failed_phase = f"solution_p2.sh failed: {p2_proc.stderr}"
            else:
                sol_proc = subprocess.run(
                    ["bash", str(task_dir / "solution.sh")],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if sol_proc.returncode != 0:
                    failed_phase = f"solution.sh failed: {sol_proc.stderr}"

            if failed_phase:
                results.append(
                    {
                        "task_id": tid,
                        "ok": False,
                        "counts_toward_gate": counts_toward_gate,
                        "deterministic_tests_passed": False,
                        "jev_status": "not_run",
                        "error": failed_phase,
                    }
                )
                continue

            grade_res = g_mod.grade(
                run_id=f"golden-{tid}",
                workspace=ws,
                deliverables=deliv,
                task_dir=task_dir,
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

            deterministic_ok = bool(
                grade_res.gates.all_passed and all(c.passed for c in grade_res.checks)
            )
            evidence = load_golden_jev_evidence(root, tid)
            evidence_source = "reused" if evidence["status"] == "ok" else "not_regenerated"
            if (evidence["status"] != "ok" or force_rejudge) and with_jev:
                run_golden_jev(
                    root,
                    tid,
                    starter,
                    ws,
                    dry_run=dry_run_judge,
                    purge_cache=purge_jev_cache,
                )
                if dry_run_judge:
                    evidence_source = "dry_run"
                else:
                    evidence = load_golden_jev_evidence(root, tid)
                    evidence_source = "regenerated" if not force_rejudge else "regenerated_forced"

            jev = evidence.get("jev")
            jev_ok = False
            product_score: float | None = None
            if jev is not None:
                card = compute_scorecard(dummy_manifest, grade_res, None, jev, rubric)
                product_score = card.product_score
                jev_ok = golden_jev_passed(jev)
                jev_status = "passed" if jev_ok else "failed"
            else:
                jev_status = {
                    "missing": "not_run",
                    "stale": "stale",
                    "invalid": "invalid",
                }.get(str(evidence.get("status")), "not_run")

            p1_ok = True if p1_metrics is None else bool(p1_metrics.get("passed", False))
            deterministic_passed = bool(deterministic_ok and p1_ok)
            task_ok = bool(deterministic_passed and jev_ok)
            results.append(
                {
                    "task_id": tid,
                    "ok": task_ok,
                    "counts_toward_gate": counts_toward_gate,
                    "deterministic_tests_passed": deterministic_passed,
                    "jev_status": jev_status,
                    "jev_evidence_source": evidence_source,
                    "jev_item_checks": jev_item_checks(
                        jev, task_counts_toward_gate=counts_toward_gate
                    ),
                    "jev_evidence": {
                        "status": evidence.get("status"),
                        "reason": evidence.get("reason"),
                        "path": str(_golden_jev_evidence_path(root, tid).relative_to(root)),
                    },
                    "product_score": product_score,
                    "gates": grade_res.gates.model_dump(),
                    "phase1_metrics": p1_metrics,
                    "checks": [c.model_dump() for c in grade_res.checks],
                }
            )

    summary = gate_d_summary(results)
    gate_results = [r for r in results if r.get("counts_toward_gate", True)]
    sources = [str(r.get("jev_evidence_source", "unknown")) for r in results]
    evidence_summary = {
        key: sources.count(key)
        for key in ("reused", "regenerated", "regenerated_forced", "dry_run", "not_regenerated")
    }

    gate_items_summary: list[dict[str, Any]] = []
    informational_items: list[dict[str, Any]] = []
    for res in results:
        for chk in res.get("jev_item_checks") or []:
            entry = {
                "task_id": res["task_id"],
                "item_id": chk["item_id"],
                "value": chk["value"],
                "counts_toward_gate": chk["counts_toward_gate"],
                "reason": chk["informational_reason"],
            }
            (gate_items_summary if chk["counts_toward_gate"] else informational_items).append(entry)
    item_scope = {
        "gate_item_count": len(gate_items_summary),
        "gate_items": gate_items_summary,
        "informational_item_count": len(informational_items),
        "informational_items": informational_items,
        "informational_rule": dict(GATE_D_INFORMATIONAL_ITEMS),
        "out_of_scope_tasks": [
            res["task_id"] for res in results if not res.get("counts_toward_gate", True)
        ],
    }
    all_ok = bool(gate_results) and all(r.get("ok") for r in gate_results)
    return {
        "all_ok": all_ok,
        "gate_d_status": summary["status"],
        "gate_d_detail": summary["detail"],
        "jev_evidence_summary": evidence_summary,
        "gate_d_item_scope": item_scope,
        "gate_d_rule": {
            "requires": "jev.complete + her kalemde value=pass + iki geçişte de choice=pass "
            "+ needs_human_review=false",
            "score_thresholds": "none (score_fraction ve product_score yalnız raporlanır)",
            "passes_required_per_item": GATE_D_ITEM_PASSES_REQUIRED,
        },
        "jev_evidence_dir": str(GOLDEN_JEV_SUBDIR),
        "freeze_blocker": (
            None
            if all_ok
            else "Kapı D: altın çözüm için gerçek kör Jev 10/10 kanıtı yok veya eskimiş "
            "(validate-golden --with-jev ile üretilmeli; freeze öncesi zorunlu)."
        ),
        "passed_count": sum(1 for r in gate_results if r.get("ok")),
        "total_count": len(gate_results),
        "informational_tasks": [r["task_id"] for r in results if not r.get("counts_toward_gate", True)],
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


MECHANISM_KEYS = (
    "artifact_compliance_rate",
    "pre_code_order_rate",
    "schema_contamination_rate",
    "artifact_drift_rate",
    "tdd_red_green_rate",
    "tdd_theater_rate",
    "opus_code_leak_rate",
)

MECHANISM_SOURCES = {
    "artifact_compliance_rate": "artifact_compliance",
    "pre_code_order_rate": "pre_code_order",
    "schema_contamination_rate": "schema_contamination",
    "artifact_drift_rate": "artifact_drift",
    "tdd_red_green_rate": "tdd_red_green_verified",
    "tdd_theater_rate": "tdd_compliance_theater",
    "opus_code_leak_rate": "opus_code_leak",
}


def _mechanism_rates(metas: list[dict[str, Any]]) -> dict[str, float | None]:
    """Mekanizma oranları. Veri yoksa (metas boş) oran None — 0.0 maskesi yok.

    `probes/sdd_probe.py` metrikleri trace `extra` içine DÜZ yazar; eski kod `extra["sdd"]`
    okuduğu için tüm oranlar 0.0 görünüyordu.
    """
    if not metas:
        return {key: None for key in MECHANISM_KEYS}
    n = len(metas)
    return {
        rate_key: round(sum(1 for m in metas if m.get(src_key)) / n, 3)
        for rate_key, src_key in MECHANISM_SOURCES.items()
    }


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
        metas = [traces[c.run_id].extra for c in grp if c.run_id in traces]
        table3.append(
            {
                "model": model,
                "condition": cond,
                "n": len(grp),
                "mechanism_n": len(metas),
                **_mechanism_rates(metas),
            }
        )

    report = {
        "study_id": study_id,
        "total_cards": len(cards),
        "table1_frontier_summary": table1,
        "table3_mechanism_layer": table3,
    }
    # specs/ = girdi, artifacts/reports = çıktı kuralı: analiz de buraya yazılır.
    out_path = reports_root(root) / f"{study_id}_analysis.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["report_paths"] = [str(out_path.relative_to(root))]
    return report


def write_harness_support_report(root: Path, study_id: str = "smoke-v1") -> dict[str, Any]:
    """Inspect Gate 1 smoke runs and write `artifacts/reports/harness-support.json`."""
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
            sdd_meta = dict(trace.extra) if trace else {}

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

            blinding = verify_run_blinding(root, manifest.row.task_id, slot)
            checks: dict[str, bool] = {
                "not_infra_error": manifest.status != "infra_error",
                "blinding_zero_leak": bool(blinding.get("verified")),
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
                    "blind_state_sha256": blinding.get("blind_state_sha256"),
                    "blinding_reason": blinding.get("reason"),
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
    out_path = reports_root(root) / HARNESS_REPORT_NAME
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def _study_expected_cells(spec: dict[str, Any], study_id: str) -> dict[tuple[str, str, str], int]:
    """`study.yaml`dan (task, condition, model) -> beklenen tekrar sayısı; sabit sayı yok."""
    studies = spec.get("studies") or {}
    if study_id not in studies:
        raise KeyError(f"study '{study_id}' specs/study.yaml içinde yok")
    expected: dict[tuple[str, str, str], int] = {}
    for block in studies[study_id].get("blocks") or []:
        reps = int(block.get("repetitions", 1))
        for tid in block.get("tasks") or []:
            for cond in block.get("conditions") or []:
                for model in block.get("models") or []:
                    expected[(str(tid), str(cond), str(model["id"]))] = reps
    return expected


def verify_run_blinding(root: Path, task_id: str, run_dir: Path) -> dict[str, Any]:
    """Koşunun Jev girdisinde `.sdd/` veya `/capture/` sızıntısı olmadığını yeniden doğrular.

    `judge_run_blinded` ile aynı soyma/kontrol yolunu kullanır; sonucu
    `harness-support.json` içine `blinding_zero_leak` olarak yazar.
    """
    patch = run_dir / "capture" / "workspace.patch"
    deliverables = run_dir / "deliverables"
    if not patch.is_file() and not deliverables.is_dir():
        return {
            "verified": False,
            "reason": "körlük girdisi yok (capture/workspace.patch + deliverables)",
            "blind_state_sha256": None,
        }
    try:
        state_text, _ = build_clean_blind_state(root, task_id, run_dir)
    except BlindingBreachError as exc:
        return {"verified": False, "reason": f"sızıntı: {exc}", "blind_state_sha256": None}
    except (OSError, UnicodeDecodeError) as exc:
        return {"verified": False, "reason": f"körlük girdisi okunamadı: {exc}", "blind_state_sha256": None}
    return {
        "verified": True,
        "reason": "0 .sdd/capture sızıntısı",
        "blind_state_sha256": hashlib.sha256(state_text.encode("utf-8")).hexdigest(),
    }


def collect_gate_e_evidence(root: Path) -> dict[str, Any]:
    """Kapı E — capture ve körlük smoke kanıtı (`artifacts/reports/harness-support.json`)."""
    spec = load_study_spec(root)
    expected_smoke = sum(_study_expected_cells(spec, "smoke-v1").values())
    hs_path = root / REPORTS_DIR / HARNESS_REPORT_NAME
    summary: dict[str, Any] = {}
    if hs_path.is_file():
        try:
            summary = json.loads(hs_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            summary = {}
    runs = summary.get("runs", [])
    missing = [
        r.get("run_id")
        for r in runs
        if not (r.get("checks") or {}).get("sdd_timeline_present")
        or not (r.get("checks") or {}).get("judge_complete")
        or not (r.get("checks") or {}).get("blinding_zero_leak")
    ]
    missing_blinding = [
        r.get("run_id") for r in runs if not (r.get("checks") or {}).get("blinding_zero_leak")
    ]
    passed = bool(
        hs_path.is_file()
        and summary.get("study_id") == "smoke-v1"
        and int(summary.get("total_count", 0) or 0) == expected_smoke
        and summary.get("all_passed") is True
        and not missing
    )
    return {
        "gate": "E",
        "source": str(REPORTS_DIR / HARNESS_REPORT_NAME),
        "expected_smoke_runs": expected_smoke,
        "observed_smoke_runs": int(summary.get("total_count", 0) or 0),
        "missing_capture_or_blinding_runs": missing,
        "runs_without_blinding_evidence": missing_blinding,
        "blinding_verified_runs": sum(
            1 for r in runs if (r.get("checks") or {}).get("blinding_zero_leak")
        ),
        "passed": passed,
        "detail": (
            "capture ve körlük smoke eksiksiz"
            if passed
            else "capture/körlük smoke kanıtı eksik, eski veya farklı study'ye ait"
        ),
    }


def build_calibration_report(
    cards: list[ScoreCard],
    expected: dict[tuple[str, str, str], int],
    *,
    study_id: str,
    gate_d: dict[str, Any],
    gate_e: dict[str, Any],
) -> dict[str, Any]:
    """Kapı 2 raporu — matris tamlığı zorunlu (PROTOCOL.md §4.2).

    Eksik hücre veya eksik tekrar geçmiş sayılmaz: `all_gates_passed` yalnız beklenen
    tüm hücreler `n == beklenen tekrar` ve geçerli skor sayısı eşitse, Kapı D ve Kapı E
    de geçtiyse true olur.
    """
    by_tcm: dict[tuple[str, str, str], list[ScoreCard]] = defaultdict(list)
    for card in cards:
        by_tcm[(card.task_id, card.condition, card.model)].append(card)

    cells: list[dict[str, Any]] = []
    missing_cells: list[dict[str, Any]] = []
    incomplete_cells: list[dict[str, Any]] = []
    all_cells_ok = True

    for key in sorted(expected):
        tid, cond, model = key
        reps = expected[key]
        grp = by_tcm.get(key, [])
        scores = [c.product_score for c in grp if c.product_score is not None]
        avg = round(mean(scores), 3) if scores else None
        passes = sum(1 for c in grp if c.passed is True)
        pass_rate = round(passes / len(grp), 4) if grp else 0.0

        # PROTOCOL.md §4.2: kapılar HER model × görev hücresinde geçerlidir
        # (taban 3.5, tavan < 7.5, geçme oranı ≤ 2/4). Modele özel muafiyet yok.
        floor_min = 3.5
        gate_a = avg is not None and avg < 7.5
        gate_b = len(grp) > 0 and pass_rate <= 0.5
        gate_c = avg is not None and avg >= floor_min
        complete = len(grp) == reps and len(scores) == reps
        p4 = compute_pass_pow_k(grp, k=4) if grp else {"unbiased_pass_pow_k": None}
        cell_ok = bool(complete and gate_a and gate_b and gate_c)

        if not grp:
            missing_cells.append(
                {"task_id": tid, "condition": cond, "model": model, "expected_n": reps, "observed_n": 0}
            )
        elif not complete:
            incomplete_cells.append(
                {
                    "task_id": tid,
                    "condition": cond,
                    "model": model,
                    "expected_n": reps,
                    "observed_n": len(grp),
                    "valid_scores": len(scores),
                    "reason": "kanıt eksik",
                }
            )
        if not cell_ok:
            all_cells_ok = False

        cells.append(
            {
                "task_id": tid,
                "condition": cond,
                "model": model,
                "expected_n": reps,
                "n": len(grp),
                "complete": complete,
                "evidence_status": "ok" if complete else "kanıt eksik",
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

    gate_d_passed = bool(gate_d.get("passed"))
    gate_e_passed = bool(gate_e.get("passed"))
    all_gates = bool(expected) and all_cells_ok and gate_d_passed and gate_e_passed

    return {
        "study_id": study_id,
        "generated_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "total_cards": len(cards),
        "scope": {
            "expected_cell_count": len(expected),
            "observed_cell_count": len(by_tcm),
            "missing_cell_count": len(missing_cells),
            "incomplete_cell_count": len(incomplete_cells),
            "matrix_complete": not missing_cells and not incomplete_cells,
        },
        "missing_cells": missing_cells,
        "incomplete_cells": incomplete_cells,
        "gate_d": gate_d,
        "gate_d_golden_all_10": gate_d_passed,
        "gate_e": gate_e,
        "all_gates_passed": all_gates,
        "cells": cells,
    }


def write_calibration_report(root: Path, study_id: str = "calibration-v1") -> dict[str, Any]:
    """Kapı 2 (A/B/C) + Kapı D + Kapı E raporunu yazar -> `artifacts/reports/calibration-report.json`."""
    spec = load_study_spec(root)
    expected = _study_expected_cells(spec, study_id)

    sdir = study_dir(root, study_id)
    runs_dir = sdir / "runs"
    cards: list[ScoreCard] = []
    if runs_dir.is_dir():
        for slot in sorted(runs_dir.iterdir()):
            sc = slot / "scorecard.json"
            if sc.is_file():
                cards.append(ScoreCard.model_validate_json(sc.read_text(encoding="utf-8")))

    golden = validate_golden_solutions(root)
    gate_d = {
        "gate": "D",
        "status": golden.get("gate_d_status"),
        "passed": bool(golden.get("all_ok")),
        "jev_evidence_dir": golden.get("jev_evidence_dir"),
        "detail": golden.get("freeze_blocker")
        or "deterministik testler + gerçek kör Jev 10/10",
    }
    gate_e = collect_gate_e_evidence(root)

    report = build_calibration_report(
        cards, expected, study_id=study_id, gate_d=gate_d, gate_e=gate_e
    )
    (reports_root(root) / CALIBRATION_REPORT_NAME).write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


MODEL_SLUGS = {
    "claude-opus-5-5": "opus",
    "claude-sonnet-5-5": "sonnet",
    "claude-haiku-5-5": "haiku",
    "gpt-6.2-sol": "sol",
    "gpt-6-luna": "luna",
}


def stable_run_id(row: MatrixRow) -> str:
    """Konumdan bağımsız run ID'si: task/koşul/model/tekrar.

    evalcore `build_matrix` satırları seed ile karıştırıp ID'leri sırayla veriyor; bir blok
    eklenince tüm ID'ler kayıyordu (CAL-001 başka hücreye düşüyordu). Bu şema, satır kümesi
    değişse bile eski satırların ID'sini korur.
    """
    prefix = "CAL" if str(row.phase) == "calibration" else "RUN"
    task_token = str(row.task_id).split("_")[0]
    model_token = MODEL_SLUGS.get(str(row.model), str(row.model).replace(".", ""))
    return f"{prefix}-{task_token}-{row.condition}-{model_token}-{int(row.repeat)}"


def migrate_blind_mapping(
    study_dir: Path, old_to_new: dict[str, str], drop: set[str] | None = None
) -> dict[str, str]:
    """blind-key.json'u eski ID'den stable ID'ye taşır; KODLAR değişmez.

    Yeniden adlandırılan koşular eski blind kodlarını korur (aynı koşu, aynı kod). Eski anahtarlar
    düşer, taşınmayan (ör. gelecekte eklenecek) anahtarlar aynen kalır. Yedek: `blind-key.prev.json`.
    """
    blind_dir = study_dir / "blind"
    key_path = blind_dir / "blind-key.json"
    sha_path = blind_dir / "blind-key.sha256"
    if not key_path.is_file():
        raise FileNotFoundError(f"blind-key.json yok: {key_path}")
    if sha_path.is_file():
        expected = sha_path.read_text(encoding="utf-8").strip()
        actual = _sha256_file(key_path)
        if expected != actual:
            raise ValueError("Blind mapping integrity violation: blind-key.sha256 mismatch!")

    mapping = json.loads(key_path.read_text(encoding="utf-8"))
    backup = blind_dir / "blind-key.prev.json"
    backup.write_text(key_path.read_text(encoding="utf-8"), encoding="utf-8")

    migrated: dict[str, str] = {}
    for old_id, new_id in old_to_new.items():
        code = mapping.get(old_id)
        if code is None:
            continue
        if new_id in migrated and migrated[new_id] != code:
            raise ValueError(f"blind kod çakışması: {new_id}")
        if new_id in mapping and mapping[new_id] != code:
            raise ValueError(f"hedef ID zaten farklı kodla kayıtlı: {new_id}")
        migrated[new_id] = code

    retired = set(drop or set()) | set(old_to_new)
    new_mapping = {key: code for key, code in mapping.items() if key not in retired}
    new_mapping.update(migrated)

    key_path.write_text(
        json.dumps(new_mapping, indent=2, sort_keys=True), encoding="utf-8"
    )
    sha_path.write_text(_sha256_file(key_path) + "\n", encoding="utf-8")
    return new_mapping


def freeze_study_stable(root: Path, study_id: str) -> dict[str, Any]:
    """Core freeze'un üstüne konumdan bağımsız run ID'leri yazar (evalcore değişmez)."""
    lock = freeze_study(root, study_id)
    rows = build_matrix(root, study_id)
    for row in rows:
        row.run_id = stable_run_id(row)
    rows.sort(key=lambda r: r.run_id)
    ids = [r.run_id for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"stable_run_id çakışması: {study_id} ({len(ids) - len(set(ids))} çift)")

    lock = lock.model_copy(update={"matrix": rows})
    sdir = study_dir(root, study_id)
    (sdir / "matrix.jsonl").write_text(
        "".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8"
    )
    (sdir / "freeze.lock.json").write_text(lock.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return {
        "study_id": study_id,
        "runs": len(rows),
        "docker_image_id": lock.docker_image_id,
        "file_hashes": len(collect_study_hashes(root)),
        "first_ids": ids[:3],
        "last_ids": ids[-3:],
    }


def rejudge_study(
    root: Path,
    study_id: str = "calibration-v1",
    *,
    tasks: set[str] | None = None,
    purge_jev_cache: bool = False,
    allow_stale_freeze: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Mevcut koşuları YERİNDE yeniden yargılar; ajan koşusu tekrar edilmez.

    grade.json ve trace.json aynen kalır; eski judge.json `judge.prev.json` olarak arşivlenir.
    Sonunda `score_study` ve `write_calibration_report` çalışır.
    """
    freeze_note: str | None = None
    try:
        load_or_verify_freeze(root, study_id)
    except (FileNotFoundError, ValueError) as exc:
        if not allow_stale_freeze:
            raise FrozenInputsDriftError(
                f"Freeze doğrulanamadı ({exc}). Yeni ajan verisi üretilmiyorsa "
                "`--allow-stale-freeze` ile açık onay verilebilir (risk: kilit sapması kabul edilir)."
            ) from exc
        freeze_note = str(exc)
        print(
            f"[FREEZE] --allow-stale-freeze: kilit sapması kabul edildi -> {exc}",
            file=sys.stderr,
        )

    sdir = study_dir(root, study_id)
    runs_dir = sdir / "runs"
    if not runs_dir.is_dir():
        raise FileNotFoundError(f"Koşu dizini yok: {runs_dir}")

    run_ids = sorted(p.name for p in runs_dir.iterdir() if (p / "manifest.json").is_file())
    # dry-run hiçbir şey yazmamalı: blind mapping (blind-key.json) yalnız gerçek yargılamada kurulur.
    mapping = {} if dry_run else ensure_blind_mapping(sdir, run_ids)

    rejudged: list[dict[str, Any]] = []
    skipped: list[str] = []
    for rid in run_ids:
        rdir = runs_dir / rid
        manifest = RunManifest.model_validate_json(
            (rdir / "manifest.json").read_text(encoding="utf-8")
        )
        task_id = manifest.row.task_id
        if tasks and task_id not in tasks:
            skipped.append(rid)
            continue

        old_score: float | None = None
        sc_path = rdir / "scorecard.json"
        if sc_path.is_file():
            try:
                old_score = ScoreCard.model_validate_json(
                    sc_path.read_text(encoding="utf-8")
                ).product_score
            except (OSError, ValueError):
                # eski/eksik şema: yalnız product_score alanını oku (delta için yeterli)
                try:
                    raw_score = json.loads(sc_path.read_text(encoding="utf-8")).get(
                        "product_score"
                    )
                    old_score = float(raw_score) if raw_score is not None else None
                except (OSError, ValueError, TypeError):
                    old_score = None

        judge_path = rdir / "judge.json"
        state, pack_info = package_blind_state_detailed(root, task_id, rdir)
        if dry_run:
            rejudged.append(
                {
                    "run_id": rid,
                    "task_id": task_id,
                    "model": manifest.row.model,
                    "old_product_score": old_score,
                    "package_chars": pack_info["chars"],
                    "state_chars": pack_info["state_chars"],
                    "omitted_files": pack_info["omitted"],
                    "omitted_count": len(pack_info["omitted"]),
                    "cache_removed": [],
                    "dry_run": True,
                }
            )
            continue

        if judge_path.is_file():
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
            shutil.copy2(judge_path, rdir / f"judge.prev.{stamp}.json")

        _result, info = judge_blinded_with_fresh_cache(
            root, sdir, rid, task_id, mapping[rid], purge=purge_jev_cache, state_text=state
        )
        rejudged.append(
            {
                "run_id": rid,
                "task_id": task_id,
                "model": manifest.row.model,
                "old_product_score": old_score,
                "package_chars": pack_info["chars"],
                "state_chars": pack_info["state_chars"],
                "omitted_files": pack_info["omitted"],
                "omitted_count": len(pack_info["omitted"]),
                "api_state_truncated": info.get("api_state_truncated", False),
                "cache_removed": info["cache_removed"],
            }
        )

    if dry_run:
        return {
            "study_id": study_id,
            "dry_run": True,
            "rejudged_count": len(rejudged),
            "skipped_count": len(skipped),
            "skipped_runs": skipped,
            "freeze_note": freeze_note,
            "purge_jev_cache": purge_jev_cache,
            "runs": rejudged,
            "omitted_file_runs": sum(1 for row in rejudged if row.get("omitted_files")),
            "all_gates_passed": None,
            "report_path": None,
        }

    cards = score_study(root, study_id)
    by_run = {card.run_id: card.product_score for card in cards}
    for row in rejudged:
        row["new_product_score"] = by_run.get(row["run_id"])
        old = row["old_product_score"]
        new = row["new_product_score"]
        row["delta"] = None if (old is None or new is None) else round(new - old, 3)

    report = write_calibration_report(root, study_id)
    api_truncations = sum(1 for row in rejudged if row.get("api_state_truncated"))
    omitted_runs = sum(1 for row in rejudged if row.get("omitted_files"))
    return {
        "study_id": study_id,
        "rejudged_count": len(rejudged),
        "skipped_count": len(skipped),
        "skipped_runs": skipped,
        "freeze_note": freeze_note,
        "dry_run": False,
        "purge_jev_cache": purge_jev_cache,
        "runs": rejudged,
        "omitted_file_runs": omitted_runs,
        "api_state_truncated_runs": api_truncations,
        "all_gates_passed": report["all_gates_passed"],
        "matrix_complete": report["scope"]["matrix_complete"],
        "cells_passed": sum(1 for c in report["cells"] if c["cell_passed"]),
        "cells_total": len(report["cells"]),
        "gate_d_status": report["gate_d"]["status"],
        "gate_e_passed": report["gate_e"]["passed"],
        "report_path": str((root / REPORTS_DIR / CALIBRATION_REPORT_NAME).relative_to(root)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="sdd-artifacts-planning-eval CLI (Bölüm 05)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check-env", help="Run Gate 0 env-pin checks (PROTOCOL.md §1.2)")
    p_golden = sub.add_parser(
        "validate-golden", help="Verify golden solutions: deterministic tests + real blind Jev (Gate D)"
    )
    p_golden.add_argument(
        "--with-jev",
        action="store_true",
        help="Run the real blind Jev path (paid/model calls) and store artifacts/reports/golden-jev evidence",
    )
    p_golden.add_argument(
        "--force-rejudge",
        action="store_true",
        help="Ignore existing golden evidence and re-run judging (use with --with-jev)",
    )
    p_golden.add_argument(
        "--purge-jev-cache",
        action="store_true",
        help="Purge cached Jev pass responses for the golden evidence (default: off)",
    )
    p_golden.add_argument(
        "--dry-run-judge",
        action="store_true",
        help="Build the Jev package without any API call (packaging check; no evidence written)",
    )

    p_freeze = sub.add_parser("freeze", help="Freeze study specs & hashes")
    p_freeze.add_argument("--study", default="main-v1")

    for cname in ("smoke", "calibrate", "run"):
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
        pc.add_argument(
            "--purge-jev-cache",
            action="store_true",
            help="Delete cached Jev pass responses for this study (default: off)",
        )

    p_rej = sub.add_parser(
        "rejudge", help="Re-judge existing runs in place (no agent runs; uses archived workspaces)"
    )
    p_rej.add_argument("--study", default="calibration-v1")
    p_rej.add_argument(
        "--tasks",
        default=None,
        help="Comma-separated task ids to re-judge (default: all runs in the study)",
    )
    p_rej.add_argument("--purge-jev-cache", action="store_true")
    p_rej.add_argument(
        "--dry-run",
        action="store_true",
        help="List runs/packages only; no judging, no writes (no API calls)",
    )
    p_rej.add_argument(
        "--allow-stale-freeze",
        action="store_true",
        help="Proceed even if freeze lock is missing/stale (no new agent data is produced)",
    )

    p_ana = sub.add_parser("analyze", help="Generate PROTOCOL.md §8 analysis tables")
    p_ana.add_argument("--study", default="main-v1")

    p_rec = sub.add_parser(
        "recompute-sdd",
        help="Arşiv koşulardan SDD timeline/metriklerini yeniden üret (ajan koşusu/API yok)",
    )
    p_rec.add_argument("--study", default="main-v1")
    p_rec.add_argument("--task", default=None)
    p_rec.add_argument("--condition", default=None)
    p_rec.add_argument("--model", default=None)
    p_rec.add_argument(
        "--write",
        action="store_true",
        help="Düzeltilmiş timeline/metrikleri yaz (eski dosyalar zaman damgalı arşivlenir); "
        "varsayılan yalnız rapor üretir",
    )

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
        res = validate_golden_solutions(
            REPO_ROOT,
            with_jev=bool(args.with_jev),
            dry_run_judge=bool(getattr(args, "dry_run_judge", False)),
            purge_jev_cache=bool(getattr(args, "purge_jev_cache", False)),
            force_rejudge=bool(getattr(args, "force_rejudge", False)),
        )
        print(json.dumps(res, indent=2))
        return 0 if res["all_ok"] else 1

    if args.cmd == "freeze":
        summary = freeze_study_stable(REPO_ROOT, args.study)
        extra_hashes = write_extra_hashes(REPO_ROOT, args.study)
        print(
            f"Frozen {args.study}: {summary['runs']} runs, image={summary['docker_image_id']}, "
            f"extra_hashes={len(extra_hashes)}, ids={summary['first_ids']}..{summary['last_ids']}"
        )
        return 0

    if args.cmd in ("smoke", "calibrate", "run"):
        study_map = {
            "smoke": "smoke-v1",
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
                purge_jev_cache=bool(getattr(args, "purge_jev_cache", False)),
            )
        except FrozenInputsDriftError as exc:
            print(f"[FREEZE DRIFT] {exc}", file=sys.stderr)
            return 2
        except BlindingBreachError as exc:
            print(f"[BLINDING BREACH] {exc}", file=sys.stderr)
            return 3
        print(f"Completed {sid}: {study_status(REPO_ROOT, sid)}, scored={len(cards)}")
        if args.cmd == "smoke":
            hrep = write_harness_support_report(REPO_ROOT, sid)
            print(f"[Gate 1 Harness Support] {hrep['passed_count']}/{hrep['total_count']} mechanical checks passed -> artifacts/reports/harness-support.json")
            return 0 if hrep["all_passed"] else 1
        if args.cmd == "calibrate":
            crep = write_calibration_report(REPO_ROOT, sid)
            print(f"[Gate 2B Calibration] all_gates_passed={crep['all_gates_passed']} ({crep['total_cards']} runs) -> artifacts/reports/calibration-report.json")
            return 0 if crep["all_gates_passed"] else 1
        return 0

    if args.cmd == "rejudge":
        task_filter = (
            {t.strip() for t in str(args.tasks).split(",") if t.strip()} if args.tasks else None
        )
        try:
            summary = rejudge_study(
                REPO_ROOT,
                args.study,
                tasks=task_filter,
                purge_jev_cache=bool(args.purge_jev_cache),
                allow_stale_freeze=bool(args.allow_stale_freeze),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        except FrozenInputsDriftError as exc:
            print(f"[REJUDGE BLOCKED] {exc}", file=sys.stderr)
            return 2
        print(json.dumps(summary, indent=2))
        if summary.get("dry_run"):
            for row in summary["runs"]:
                files = row.get("omitted_files") or []
                print(
                    f"  {row['run_id']:<8} | {row['task_id']:<20} | paket {row['package_chars']:>6} "
                    f"| state {row['state_chars']:>6} | atlanan dosya ({len(files)}): "
                    f"{', '.join(files) if files else '-'}"
                )
            print(
                f"[REJUDGE DRY-RUN] {summary['rejudged_count']} koşu listelendi, "
                f"{summary['skipped_count']} atlandı, atlanan dosya olan koşu: "
                f"{summary['omitted_file_runs']} (hiçbir yargılama/çağrı/dosya yazımı yapılmadı)"
            )
            return 0
        if summary.get("omitted_file_runs") or summary.get("api_state_truncated_runs"):
            print(
                f"[REJUDGE UYARI] atlanan dosya olan koşu: {summary['omitted_file_runs']} | "
                f"API'de state kesilmiş koşu: {summary['api_state_truncated_runs']}",
                file=sys.stderr,
            )
        print(
            f"[REJUDGE] {summary['rejudged_count']} koşu yeniden yargılandı, "
            f"{summary['skipped_count']} atlandı | hücre {summary['cells_passed']}/"
            f"{summary['cells_total']} | gate_d={summary['gate_d_status']} "
            f"gate_e={summary['gate_e_passed']} all_gates={summary['all_gates_passed']}"
        )
        return 0

    if args.cmd == "recompute-sdd":
        from probes.sdd_recompute import recompute_study

        rep = recompute_study(
            REPO_ROOT,
            args.study,
            write=bool(args.write),
            only_task=args.task,
            only_condition=args.condition,
            only_model=args.model,
        )
        summary = {k: v for k, v in rep.items() if k != "runs"}
        print(json.dumps(summary, indent=2))
        print(f"[recompute-sdd] runs={rep['run_count']} changed={rep['changed_run_count']} -> {rep['report_path']}")
        return 0

    if args.cmd == "analyze":
        rep = analyze_study(REPO_ROOT, args.study)
        print(json.dumps(rep, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
