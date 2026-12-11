"""CLI entry point for workflow runner."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from workflow.executor import WorkflowRunner
from workflow.formatter import format_result
from workflow.models import StepDef


def _load_steps(spec_path: Path) -> tuple[str, list[StepDef]]:
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    run_id = str(data.get("run_id") or "run-1")
    steps: list[StepDef] = []
    for item in data.get("steps", []):
        steps.append(
            StepDef(
                id=str(item["id"]),
                action=str(item.get("action", "noop")),
                depends_on=tuple(item.get("depends_on") or ()),
                priority=int(item.get("priority", 0)),
                tags=tuple(item.get("tags") or ()),
                max_retries=int(item.get("max_retries", 0)),
            )
        )
    return run_id, steps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="workflow.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run")
    p_run.add_argument("spec")
    p_run.add_argument("--format", choices=("json", "text"), default="json")
    p_run.add_argument("--checkpoint", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "run":
        run_id, steps = _load_steps(Path(args.spec))
        ckpt = Path(args.checkpoint) if args.checkpoint else None
        res = WorkflowRunner().run(steps, run_id=run_id, checkpoint_path=ckpt)
        print(format_result(res, args.format))
        return 0 if res.status == "completed" else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
