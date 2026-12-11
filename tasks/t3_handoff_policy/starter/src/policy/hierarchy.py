"""Resource tree hierarchy."""

from __future__ import annotations

from policy.models import UnknownResourceError


class ResourceHierarchy:
    def __init__(self) -> None:
        self._parents: dict[str, str | None] = {}

    def add_resource(self, resource_id: str, parent_id: str | None = None) -> None:
        if parent_id is not None and parent_id not in self._parents:
            raise UnknownResourceError(f"Unknown parent resource: {parent_id}")
        self._parents[resource_id] = parent_id

    def ancestors(self, resource_id: str) -> list[str]:
        if resource_id not in self._parents:
            raise UnknownResourceError(f"Unknown resource: {resource_id}")
        chain: list[str] = []
        cur: str | None = resource_id
        while cur is not None:
            chain.append(cur)
            cur = self._parents[cur]
        chain.reverse()
        return chain
