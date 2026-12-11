"""Harness-independent `.sdd/` ConditionInjector with native Plan Mode disabled and zero hooks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from evalcore.injectors.base import ConditionInjector, InjectionContext, InjectionRecord


def load_conditions_spec(root: Path) -> dict[str, dict[str, Any]]:
    """Load condition definitions from `specs/conditions.yaml`."""
    path = root / "specs" / "conditions.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Missing conditions spec: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    conds = data.get("conditions")
    if not isinstance(conds, dict):
        raise TypeError(f"Invalid `conditions` mapping in {path}")
    return {str(k): dict(v) for k, v in conds.items()}


def build_phase_prompt(
    root: Path,
    condition_id: str,
    base_prompt: str,
    *,
    phase: int = 1,
    hybrid_role: str | None = None,
) -> str:
    """Build deterministic, harness-independent prompt for a given condition and phase."""
    conds = load_conditions_spec(root)
    if condition_id not in conds:
        raise KeyError(f"Unknown condition_id '{condition_id}' in specs/conditions.yaml")
    cfg = conds[condition_id]

    prefix = ""
    if condition_id == "R3_HYBRID":
        if hybrid_role == "phase_a":
            prefix = str(
                cfg.get("hybrid_phase_a_session2_prefix" if phase >= 2 else "hybrid_phase_a_prefix")
                or ""
            ).strip()
        elif hybrid_role == "phase_b":
            prefix = str(cfg.get("hybrid_phase_b_prefix") or "").strip()
    else:
        if phase >= 2:
            prefix = str(cfg.get("session2_prefix") or "").strip()
        else:
            prefix = str(cfg.get("prompt_prefix") or "").strip()

    suffix = str(cfg.get("prompt_suffix") or "").strip()
    parts = [p for p in (prefix, base_prompt.strip(), suffix) if p]
    return "\n\n".join(parts) + "\n"


class SddProtocolInjector(ConditionInjector):
    """Injects harness-independent `.sdd/` prompt protocols without hooks or native Plan Mode."""

    kind: str = "sdd_protocol"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        _ = workspace, control
        params = dict(ctx.condition_spec.get("params") or {})
        cond_id = str(params.get("condition_id") or ctx.row.condition or "R0")
        conds = load_conditions_spec(ctx.root)
        cfg = conds.get(cond_id, {})

        prefix = str(cfg.get("prompt_prefix") or "").strip()
        suffix = str(cfg.get("prompt_suffix") or "").strip()

        return InjectionRecord(
            cleanup_before_diff=[".sdd"],
            prompt_prefix=prefix,
            prompt_suffix=suffix,
            extra_denied_tools=["EnterPlanMode", "ExitPlanMode"],
            extra_hooks={},
            metadata={
                "condition_id": cond_id,
                "condition_name": cfg.get("name", cond_id),
                "native_plan_mode_disabled": True,
                "hooks_enabled": False,
                "allowed_sdd_files": list(cfg.get("allowed_sdd_files") or []),
                "required_sdd_files": list(cfg.get("required_sdd_files") or []),
            },
        )
