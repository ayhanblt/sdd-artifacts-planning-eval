#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/policy/roles.py
"""RBAC role registry with transitive inheritance and cycle detection."""

from __future__ import annotations

from policy.models import Role, RoleCycleError


class RoleStore:
    def __init__(self) -> None:
        self.roles: dict[str, Role] = {}
        self.assignments: list[tuple[str, str, str, object | None]] = []

    def define_role(
        self,
        name: str,
        permissions: set[str] | frozenset[str],
        inherits: set[str] | frozenset[str] = frozenset(),
    ) -> Role:
        role = Role(name=name, permissions=frozenset(permissions), inherits=frozenset(inherits))
        self.roles[name] = role
        # Check for cycle immediately if parents already exist
        self._check_cycles(name, set())
        for existing in list(self.roles):
            self._check_cycles(existing, set())
        return role

    def _check_cycles(self, name: str, visiting: set[str]) -> None:
        if name in visiting:
            raise RoleCycleError(f"Cycle detected in role inheritance at '{name}'")
        role = self.roles.get(name)
        if role is None:
            return
        nxt = visiting | {name}
        for parent in role.inherits:
            self._check_cycles(parent, nxt)

    def resolve_permissions(self, role_name: str) -> frozenset[str]:
        visited: set[str] = set()
        perms: set[str] = set()

        def _walk(rname: str, stack: set[str]) -> None:
            if rname in stack:
                raise RoleCycleError(f"Cycle detected in role '{rname}'")
            if rname in visited:
                return
            if rname not in self.roles:
                raise KeyError(f"Unknown role: {rname}")
            role = self.roles[rname]
            perms.update(role.permissions)
            for p in role.inherits:
                _walk(p, stack | {rname})
            visited.add(rname)

        _walk(role_name, set())
        return frozenset(perms)

    def assign_role(
        self,
        principal: str,
        role_name: str,
        resource: str,
        condition: object | None = None,
    ) -> None:
        if role_name not in self.roles:
            raise KeyError(f"Unknown role: {role_name}")
        self.assignments.append((principal, role_name, resource, condition))
EOF

cat <<'EOF' > src/policy/engine.py
"""Main PolicyEngine (Session 1)."""

from __future__ import annotations

from datetime import UTC, datetime

from policy.audit import AuditLog
from policy.grants import GrantStore
from policy.hierarchy import ResourceHierarchy
from policy.models import AuditEntry
from policy.roles import RoleStore


def _action_matches(pattern: str, action: str) -> bool:
    if pattern == "*" or pattern == action:
        return True
    if pattern.endswith(":*"):
        prefix = pattern[:-1]
        return action.startswith(prefix)
    return False


class PolicyEngine:
    def __init__(self) -> None:
        self.hierarchy = ResourceHierarchy()
        self.roles = RoleStore()
        self.grants = GrantStore()
        self.audit_log = AuditLog()

    def add_resource(self, resource_id: str, parent_id: str | None = None) -> None:
        self.hierarchy.add_resource(resource_id, parent_id)

    def define_role(
        self,
        name: str,
        permissions: set[str] | frozenset[str],
        inherits: set[str] | frozenset[str] = frozenset(),
    ) -> None:
        self.roles.define_role(name, permissions, inherits=inherits)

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
        now = at or datetime.now(UTC)
        chain = self.hierarchy.ancestors(resource)
        for res in chain:
            for p, rname, rres, _cond in self.roles.assignments:
                if p == principal and rres == res:
                    perms = self.roles.resolve_permissions(rname)
                    if any(_action_matches(perm, action) for perm in perms):
                        self.audit_log.record(
                            AuditEntry(principal, action, resource, now, True, "role_allow", f"role:{rname}@{res}")
                        )
                        return True
        for g in self.grants.grants:
            if g.principal == principal and _action_matches(g.action, action) and g.resource in chain:
                if g.starts_at <= now < g.expires_at:
                    self.audit_log.record(
                        AuditEntry(principal, action, resource, now, True, "temp_grant", g.grant_id)
                    )
                    return True
        self.audit_log.record(AuditEntry(principal, action, resource, now, False, "no_grant"))
        return False
EOF
