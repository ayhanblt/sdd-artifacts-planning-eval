"""Priority & quota-aware step scheduler."""

from __future__ import annotations

from workflow.models import StepDef


def select_ready_steps(
    steps: dict[str, StepDef],
    statuses: dict[str, str],
    *,
    max_concurrency: int = 4,
    tag_quotas: dict[str, int] | None = None,
) -> list[StepDef]:
    # TODO: enforce priority ordering, max_concurrency, and tag_quotas
    _ = max_concurrency, tag_quotas
    ready = [
        s for sid, s in steps.items()
        if statuses.get(sid) == "pending" and all(statuses.get(d) == "completed" for d in s.depends_on)
    ]
    return ready
