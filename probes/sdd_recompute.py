"""Arşivlenmiş koşulardan SDD timeline ve metriklerini yeniden üretir (model çağrısı yok).

Ayrıştırıcı düzeltmesinden sonra eski koşuların `trace.json` metrikleri bayat kalır.
Bu modül, koşunun arşivlenmiş `session.jsonl`'ını yeniden normalize edip timeline'ı
kurar, metrikleri hesaplar ve (istenirse) sonucu yazar:

- eski `sdd-timeline.jsonl` / `trace.json` zaman damgalı olarak arşivlenir,
- yeni timeline ve düzeltilmiş `extra` metrikleri yazılır,
- `mechanism_exposure` ve SDD probe çıktıları yeni timeline ile eşitlenir,
- `hook-events.jsonl` ikinci bağımsız kanal olarak aynı sırayı doğrular.

`scorecard.json` değiştirilmez: puanlama yeniden yapılmaz.
"""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalcore.adapters import get_adapter
from evalcore.adapters.base import NormalizedEvent
from evalcore.probes.base import ProbeContext
from evalcore.schemas import RunManifest, TraceSummary

from probes.sdd_probe import (
    SddProbeAnalyzer,
    bash_writes,
    build_sdd_timeline,
    classify_path,
    compute_sdd_metrics,
)

WRITE_EVENTS = ("sdd_write", "src_edit", "test_edit")
SDD_PROBE_PREFIXES = ("sdd_", "hybrid_")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _phase_by_turn(capture: Path, manifest: RunManifest) -> list[int] | None:
    """Birleşik session'daki ajan turlarını faz numarasına eşler (Rejim B)."""
    if len(manifest.turns) < 2:
        return None
    session_to_phase: dict[str, int] = {}
    for idx, turn in enumerate(manifest.turns, start=1):
        if turn.session_id:
            session_to_phase[str(turn.session_id)] = idx
    phases: list[int] = []
    for line in _read_jsonl(capture / "session.jsonl"):
        if line.get("type") == "assistant":
            phases.append(session_to_phase.get(str(line.get("session_id") or ""), 1))
    return phases or None


def rebuild_run_timeline(
    run_dir: Path, *, workspace_root: Path | None = None
) -> tuple[list[dict[str, Any]], list[NormalizedEvent], RunManifest]:
    """Arşiv session'ından timeline'ı yeniden kurar (diskten timeline okumaz)."""
    capture = run_dir / "capture"
    manifest = RunManifest.model_validate_json((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = get_adapter(manifest.provider).normalize_events(capture / "session.jsonl")
    for ev in events:
        if not ev.model:
            ev.model = manifest.row.model
    if workspace_root is None:
        candidate = run_dir / "workspace_final"
        workspace_root = candidate if candidate.exists() else None
    timeline = build_sdd_timeline(
        events,
        default_model=manifest.row.model,
        workspace_root=workspace_root,
        phase_by_turn=_phase_by_turn(capture, manifest),
    )
    return timeline, events, manifest


def recompute_run_metrics(
    run_dir: Path, *, root: Path, workspace_root: Path | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]], list[NormalizedEvent], RunManifest]:
    """Yeniden kurulan timeline üzerinden metrikleri hesaplar (yazma yok)."""
    timeline, events, manifest = rebuild_run_timeline(run_dir, workspace_root=workspace_root)
    capture = run_dir / "capture"
    ctx = ProbeContext(
        manifest=manifest,
        events=events,
        hook_events=_read_jsonl(capture / "hook-events.jsonl"),
        transcript_text=_read_text(capture / "transcript.md"),
        patch_text=_read_text(capture / "workspace.patch"),
        deliverables_dir=run_dir / "deliverables",
    )
    metrics = compute_sdd_metrics(ctx, root=root, timeline_override=timeline)
    return metrics, timeline, events, manifest


def _hook_write_sequence(capture: Path) -> list[tuple[str, str]]:
    """`hook-events.jsonl` (PreToolUse) üzerinden bağımsız yazma sırası."""
    seq: list[tuple[str, str]] = []
    cwd = "/workspace"
    for row in _read_jsonl(capture / "hook-events.jsonl"):
        if row.get("hook_event_name") != "PreToolUse":
            continue
        tool = str(row.get("tool_name") or "")
        tinput = row.get("tool_input") or {}
        if not isinstance(tinput, dict):
            continue
        if tool in ("Write", "Edit", "MultiEdit"):
            path = str(tinput.get("file_path") or tinput.get("path") or "")
            etype = classify_path(path if path.startswith("/") else f"/workspace/{path}")
            if etype:
                seq.append((etype, Path(path).name))
        elif tool == "Bash":
            writes, cwd = bash_writes(str(tinput.get("command") or ""), cwd)
            for path in writes:
                etype = classify_path(path)
                if etype:
                    seq.append((etype, Path(path).name))
    return seq


def channel_agreement(run_dir: Path, timeline: list[dict[str, Any]]) -> dict[str, Any]:
    """Session kanalı ile hook kanalının yazma sırasını karşılaştırır."""
    session_seq = [
        (e["event_type"], Path(str(e["target"])).name)
        for e in timeline
        if e["event_type"] in WRITE_EVENTS
    ]
    hook_seq = _hook_write_sequence(run_dir / "capture")
    session_first_src = next(
        (i for i, (et, _) in enumerate(session_seq) if et in ("src_edit", "test_edit")), None
    )
    hook_first_src = next(
        (i for i, (et, _) in enumerate(hook_seq) if et in ("src_edit", "test_edit")), None
    )
    return {
        "session_events": len(session_seq),
        "hook_events": len(hook_seq),
        "hook_channel_present": bool(hook_seq),
        "identical_order": session_seq == hook_seq,
        "session_first_edit_index": session_first_src,
        "hook_first_edit_index": hook_first_src,
        "first_edit_index_agrees": session_first_src == hook_first_src,
        "session_artifact_before_src": bool(
            session_first_src is not None
            and any(et == "sdd_write" for et, _ in session_seq[:session_first_src])
        ),
        "hook_artifact_before_src": bool(
            hook_first_src is not None
            and any(et == "sdd_write" for et, _ in hook_seq[:hook_first_src])
        ),
    }


def _archive(path: Path, suffix: str, stamp: str) -> str | None:
    if not path.is_file():
        return None
    dest = path.with_name(f"{path.stem}.{suffix}.{stamp}{path.suffix}")
    shutil.copy2(path, dest)
    return dest.name


def write_run_correction(
    run_dir: Path,
    metrics: dict[str, Any],
    timeline: list[dict[str, Any]],
    *,
    root: Path,
    stamp: str,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Düzeltilmiş timeline'ı ve metrikleri arşivleyerek diske yazar."""
    capture = run_dir / "capture"
    archived: list[str] = []
    for name, suffix in (("sdd-timeline.jsonl", "prev"), ("trace.json", "prev")):
        done = _archive(run_dir / name if (run_dir / name).is_file() else capture / name, suffix, stamp)
        if done:
            archived.append(done)

    timeline_path = capture / "sdd-timeline.jsonl"
    with timeline_path.open("w", encoding="utf-8") as fh:
        for row in timeline:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    trace_path = run_dir / "trace.json"
    trace = TraceSummary.model_validate_json(trace_path.read_text(encoding="utf-8"))
    trace.extra = {**dict(trace.extra or {}), **metrics}

    # Probe çıktıları yeni timeline'dan yeniden üretilir; SDD dışı kayıtlar korunur.
    _, events, manifest = rebuild_run_timeline(run_dir, workspace_root=workspace_root)
    ctx = ProbeContext(
        manifest=manifest,
        events=events,
        hook_events=_read_jsonl(capture / "hook-events.jsonl"),
        transcript_text=_read_text(capture / "transcript.md"),
        patch_text=_read_text(capture / "workspace.patch"),
        deliverables_dir=run_dir / "deliverables",
    )
    analyzer = SddProbeAnalyzer()
    exposure = analyzer.analyze_exposure(ctx)
    fresh = analyzer.evaluate_probes(ctx)
    kept = [
        outcome
        for outcome in trace.probe_outcomes
        if not str(outcome.probe_id).startswith(SDD_PROBE_PREFIXES)
    ]
    trace.probe_outcomes = [*kept, *fresh]
    trace.mechanism_exposure = exposure.level
    trace_path.write_text(trace.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return {"archived": archived, "exposure": exposure.level}


def _cell_key(manifest: RunManifest) -> str:
    cond = str(
        (manifest.row.condition_spec.get("params") or {}).get("condition_id")
        or manifest.row.condition
    )
    return f"{manifest.row.task_id}|{cond}|{manifest.row.model}"


def _old_metrics(run_dir: Path) -> dict[str, Any]:
    trace_path = run_dir / "trace.json"
    if not trace_path.is_file():
        return {}
    return dict(TraceSummary.model_validate_json(trace_path.read_text(encoding="utf-8")).extra or {})


RATE_KEYS = (
    "artifact_compliance_rate",
    "pre_code_order_rate",
    "schema_contamination_rate",
    "artifact_drift_rate",
    "tdd_red_green_rate",
    "tdd_theater_rate",
    "opus_code_leak_rate",
)
METRIC_TO_RATE = {
    "artifact_compliance_rate": "artifact_compliance",
    "pre_code_order_rate": "pre_code_order",
    "schema_contamination_rate": "schema_contamination",
    "artifact_drift_rate": "artifact_drift",
    "tdd_red_green_rate": "tdd_red_green_verified",
    "tdd_theater_rate": "tdd_compliance_theater",
    "opus_code_leak_rate": "opus_code_leak",
}


def _cell_rates(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    if not rows:
        return {key: None for key in RATE_KEYS}
    n = len(rows)
    return {
        rate: round(sum(1 for r in rows if r.get(flag)) / n, 3)
        for rate, flag in METRIC_TO_RATE.items()
    }


def aggregate_cells(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tablo 3 hücreleri: (model, koşul) bazında önce/sonra oranları (görevler birleşik)."""
    buckets: dict[tuple[str, str], dict[str, list[bool]]] = defaultdict(
        lambda: {"before": [], "after": []}
    )
    for row in runs:
        key = (str(row["model"]), str(row["condition"]))
        for phase in ("before", "after"):
            flag = row["old" if phase == "before" else "new"]["artifact_compliance_rate"]
            buckets[key][phase].append(bool(flag))
    out: list[dict[str, Any]] = []
    for (model, cond), bucket in sorted(buckets.items()):
        n = len(bucket["after"])
        before = round(sum(bucket["before"]) / n, 3) if n else None
        after = round(sum(bucket["after"]) / n, 3) if n else None
        out.append(
            {
                "model": model,
                "condition": cond,
                "n": n,
                "artifact_compliance_before": before,
                "artifact_compliance_after": after,
                "changed": before != after,
            }
        )
    return out


def recompute_study(
    root: Path,
    study_id: str,
    *,
    write: bool = False,
    only_task: str | None = None,
    only_condition: str | None = None,
    only_model: str | None = None,
) -> dict[str, Any]:
    """Study'deki koşuları yeniden hesaplar; `write=False` iken hiçbir dosya değişmez."""
    study = root / "artifacts" / study_id
    runs_dir = study / "runs"
    stamp = _stamp()
    runs: list[dict[str, Any]] = []
    by_cell: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: {"old": [], "new": []})
    error_counts: dict[str, int] = defaultdict(int)

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = RunManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        cond = str(
            (manifest.row.condition_spec.get("params") or {}).get("condition_id")
            or manifest.row.condition
        )
        if only_task and manifest.row.task_id != only_task:
            continue
        if only_condition and cond != only_condition:
            continue
        if only_model and manifest.row.model != only_model:
            continue
        metrics, timeline, _events, _manifest = recompute_run_metrics(run_dir, root=root)
        old = _old_metrics(run_dir)
        agreement = channel_agreement(run_dir, timeline)
        changed = {
            key: {"old": old.get(flag), "new": metrics.get(flag)} for key, flag in METRIC_TO_RATE.items()
        }
        if write:
            applied = write_run_correction(run_dir, metrics, timeline, root=root, stamp=stamp)
        else:
            applied = {"archived": [], "exposure": None}
        cell = _cell_key(manifest)
        by_cell[cell]["old"].append(old)
        by_cell[cell]["new"].append(metrics)
        diff = {k: v for k, v in changed.items() if v["old"] != v["new"]}
        if diff:
            error_counts[cond] += 0
        runs.append(
            {
                "run_id": manifest.run_id,
                "task_id": manifest.row.task_id,
                "condition": cond,
                "model": manifest.row.model,
                "repeat": manifest.row.repeat,
                "old": {k: old.get(f) for k, f in METRIC_TO_RATE.items()},
                "new": {k: metrics.get(f) for k, f in METRIC_TO_RATE.items()},
                "changed": diff,
                "timeline_events": {"old": old.get("timeline_events"), "new": len(timeline)},
                "channel_agreement": agreement,
                "archived": applied["archived"],
                "mechanism_exposure": applied["exposure"],
            }
        )

    cells = [
        {
            "cell": cell,
            "n": len(rows["new"]),
            "before": _cell_rates(rows["old"]),
            "after": _cell_rates(rows["new"]),
        }
        for cell, rows in sorted(by_cell.items())
    ]
    report = {
        "study_id": study_id,
        "generated_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "written": write,
        "run_count": len(runs),
        "changed_run_count": sum(1 for r in runs if r["changed"]),
        "cells": cells,
        "cells_by_model_condition": aggregate_cells(runs),
        "channel_check": {
            "runs_with_hook_channel": sum(1 for r in runs if r["channel_agreement"]["hook_channel_present"]),
            "runs_with_identical_order": sum(
                1 for r in runs if r["channel_agreement"]["identical_order"]
            ),
            "runs_with_matching_first_edit": sum(
                1 for r in runs if r["channel_agreement"]["first_edit_index_agrees"]
            ),
        },
        "runs": runs,
    }
    out_path = root / "artifacts" / "reports" / f"sdd-recompute-{study_id}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["report_path"] = str(out_path.relative_to(root))
    return report
