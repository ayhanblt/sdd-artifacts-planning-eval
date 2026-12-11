"""DAG validation and topological ordering."""

from __future__ import annotations

from workflow.models import StepDef


def validate_dag(steps: list[StepDef]) -> dict[str, StepDef]:
    # TODO: validate unknown dependencies and detect cycles
    return {s.id: s for s in steps}


def topological_order(steps: list[StepDef]) -> list[str]:
    validate_dag(steps)
    return [s.id for s in steps]
