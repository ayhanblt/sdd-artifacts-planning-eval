"""Main PolicyEngine."""

from __future__ import annotations

from datetime import UTC, datetime

from policy.audit import AuditLog
from policy.grants import GrantStore
from policy.hierarchy import ResourceHierarchy
from policy.models import AuditEntry
from policy.roles import RoleStore


class PolicyEngine:
    def __init__(self) -> None:
        self.hierarchy = ResourceHierarchy()
        self.roles = RoleStore()
        self.grants = GrantStore()
        self.audit_log = AuditLog()

    def add_resource(self, resource_id: str, parent_id: str | None = None) -> None:
        self.hierarchy.add_resource(resource_id, parent_id)

    def define_role(self, name: str, permissions: set[str] | frozenset[str]) -> None:
        self.roles.define_role(name, permissions)

    def assign_role(self, principal: str, role_name: str, resource: str) -> None:
        self.hierarchy.ancestors(resource)
        self.roles.assign_role(principal, role_name, resource)

    def grant_temp(
        self,
        principal: str,
        action: str,
        resource: str,
        starts_at: datetime,
        expires_at: datetime,
    ) -> str:
        self.hierarchy.ancestors(resource)
        return self.grants.add_temp_grant(principal, action, resource, starts_at, expires_at).grant_id

    def authorize(
        self,
        principal: str,
        action: str,
        resource: str,
        at: datetime | None = None,
    ) -> bool:
        # TODO: implement RBAC inheritance, temp grants, and audit logging
        now = at or datetime.now(UTC)
        self.hierarchy.ancestors(resource)
        self.audit_log.record(AuditEntry(principal, action, resource, now, False, "no_grant"))
        return False
