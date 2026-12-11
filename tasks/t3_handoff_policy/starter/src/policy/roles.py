"""RBAC role registry and assignments."""

from __future__ import annotations

from policy.models import Role


class RoleStore:
    def __init__(self) -> None:
        self.roles: dict[str, Role] = {}
        self.assignments: list[tuple[str, str, str]] = []  # (principal, role_name, resource)

    def define_role(
        self,
        name: str,
        permissions: set[str] | frozenset[str],
        inherits: set[str] | frozenset[str] = frozenset(),
    ) -> Role:
        role = Role(name=name, permissions=frozenset(permissions), inherits=frozenset(inherits))
        self.roles[name] = role
        return role

    def assign_role(self, principal: str, role_name: str, resource: str) -> None:
        if role_name not in self.roles:
            raise KeyError(f"Unknown role: {role_name}")
        self.assignments.append((principal, role_name, resource))
