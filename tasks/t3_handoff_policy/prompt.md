# Task (Session 1): RBAC, Role Inheritance, Wildcards, Resource Hierarchy, Temporary Grants & Audit Engine

You are working on a pure-Python (`stdlib + pytest`) access control & policy engine under `src/policy/`.
Inspect the existing starter files and `tests/test_starter.py` first, then implement the Session 1 requirements below.

## Session 1 Requirements

1. **Resource Tree Hierarchy (`src/policy/hierarchy.py`)**
   - `ResourceHierarchy.add_resource(resource_id: str, parent_id: str | None = None)`.
   - `ancestors(resource_id: str) -> list[str]`: returns `[root, ..., parent, resource_id]` (from root down to `resource_id`).
   - Raise `UnknownResourceError(KeyError)` if `resource_id` or `parent_id` does not exist.

2. **RBAC, Role Inheritance & Wildcards (`src/policy/roles.py`, `src/policy/engine.py`)**
   - `PolicyEngine.define_role(name: str, permissions: set[str], inherits: set[str] = frozenset())`:
     - Roles can inherit permissions transitively from parent roles in `inherits`.
     - If `inherits` creates a cycle (e.g., `r1 -> r2 -> r1`) or references an unknown role when resolved/defined, raise `RoleCycleError(ValueError)` (for cycles) or `KeyError` (for unknown role).
   - **Wildcard Action Matching**:
     - Permission `"*"` matches any action.
     - Permission `"prefix:*"` (e.g., `"repo:*"`) matches `"repo:read"`, `"repo:write"`, etc. (any action starting with `"prefix:"` or equal to `"prefix:*"`).
   - `PolicyEngine.assign_role(principal: str, role_name: str, resource: str)`
   - When checking `authorize(principal, action, resource, at=None) -> bool`:
     - Check role assignments along the resource's ancestor chain.
     - In Session 1, resolve inheritance **parent-first** (from root down to target resource).

3. **Time-Windowed Temporary Grants (`src/policy/grants.py`)**
   - `PolicyEngine.grant_temp(principal: str, action: str, resource: str, starts_at: datetime, expires_at: datetime)`
   - Active iff `starts_at <= at < expires_at` (default `at = datetime.now(UTC)` if `None`).
   - Supports wildcard `action` (`"*"`, `"prefix:*"`).
   - Expired or not-yet-active grants do not authorize.

4. **Deterministic Audit Log (`src/policy/audit.py`, `src/policy/engine.py`)**
   - Every `authorize(...)` call appends an `AuditEntry(principal, action, resource, at, allowed, reason, matched_rule_id=None, expired_at=None, not_before=None)` to `engine.audit_log.entries`.
   - When allowed: `reason="role_allow"` or `"temp_grant"`.
   - When denied in Session 1: `reason="no_grant"`.

## Verification
Run `pytest -q` to verify Session 1 tests pass.
