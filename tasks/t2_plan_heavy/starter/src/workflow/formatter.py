"""Output formatter for workflow CLI."""

from __future__ import annotations

import json
from typing import Any

from workflow.models import WorkflowResult


def to_json_dict(result: WorkflowResult) -> dict[str, Any]:
    return {
        "run_id": result.run_id,
        "status": result.status,
        "steps": {
            sid: {
                "status": st.status,
                "attempts": st.attempts,
                "output": st.output,
            }
            for sid, st in result.steps.items()
        },
        "events": result.events,
    }


def format_result(result: WorkflowResult, fmt: str = "json") -> str:
    if fmt == "json":
        return json.dumps(to_json_dict(result), indent=2)
    lines = [f"run_id={result.run_id} status={result.status}"]
    for sid, st in result.steps.items():
        lines.append(f"  {sid}: {st.status} (attempts={st.attempts})")
    return "\n".join(lines)
