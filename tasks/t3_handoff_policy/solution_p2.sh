#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/policy/grants.py
"""Temporary grants and bounded delegation store."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class TempGrant:
    grant_id: str
    principal: str
    action: str
    resource: str
    starts_at: datetime
    expires_at: datetime
    condition: Callable[[dict[str, Any]], bool] | None = None


@dataclass(frozen=True)
class Delegation:
    delegation_id: str
    delegator: str
    delegatee: str
    action: str
    resource: str
    max_depth: int
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    condition: Callable[[dict[str, Any]], bool] | None = None


class GrantStore:
    def __init__(self) -> None:
        self.grants: list[TempGrant] = []
        self.delegations: list[Delegation] = []
        self.revoked_delegations: dict[str, datetime] = {}
        self._seq = 0

    def add_temp_grant(
        self,
        principal: str,
        action: str,
        resource: str,
        starts_at: datetime,
        expires_at: datetime,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> TempGrant:
        self._seq += 1
        g = TempGrant(
            grant_id=f"grant-{self._seq:04d}",
            principal=principal,
            action=action,
            resource=resource,
            starts_at=starts_at,
            expires_at=expires_at,
            condition=condition,
        )
        self.grants.append(g)
        return g

    def add_delegation(
        self,
        delegator: str,
        delegatee: str,
        action: str,
        resource: str,
        max_depth: int = 2,
        starts_at: datetime | None = None,
        expires_at: datetime | None = None,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> Delegation:
        self._seq += 1
        d = Delegation(
            delegation_id=f"del-{self._seq:04d}",
            delegator=delegator,
            delegatee=delegatee,
            action=action,
            resource=resource,
            max_depth=max_depth,
            starts_at=starts_at,
            expires_at=expires_at,
            condition=condition,
        )
        self.delegations.append(d)
        return d

    def revoke_delegation(self, delegation_id: str, revoked_at: datetime) -> None:
        self.revoked_delegations[delegation_id] = revoked_at
EOF

cat <<'EOF' > src/policy/engine.py
"""Main PolicyEngine (Session 2: wildcards, ABAC, explicit deny, revocations, dual-control, explain)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from policy.audit import AuditLog
from policy.grants import GrantStore
from policy.hierarchy import ResourceHierarchy
from policy.models import AuditEntry, DecisionExplanation
from policy.roles import RoleStore


def _action_matches(pattern: str, action: str) -> bool:
    if pattern == "*" or pattern == action:
        return True
    if pattern.endswith(":*"):
        return action.startswith(pattern[:-1])
    return False


def _is_exact(pattern: str, action: str) -> bool:
    return pattern == action


def _eval_allow_cond(cond: Callable[[dict[str, Any]], bool] | None, ctx: dict[str, Any]) -> bool:
    if cond is None:
        return True
    try:
        return bool(cond(ctx))
    except Exception:  # noqa: BLE001
        return False


class PolicyEngine:
    def __init__(self) -> None:
        self.hierarchy = ResourceHierarchy()
        self.roles = RoleStore()
        self.grants = GrantStore()
        self.audit_log = AuditLog()
        self.denies: list[tuple[str, str, str, str, Callable[[dict[str, Any]], bool] | None]] = []
        self.revoked_roles: list[tuple[str, str, str, datetime]] = []
        self.protected_actions: list[tuple[str, str, int]] = []
        self._deny_seq = 0

    def add_resource(self, resource_id: str, parent_id: str | None = None) -> None:
        self.hierarchy.add_resource(resource_id, parent_id)

    def define_role(
        self,
        name: str,
        permissions: set[str] | frozenset[str],
        inherits: set[str] | frozenset[str] = frozenset(),
    ) -> None:
        self.roles.define_role(name, permissions, inherits=inherits)

    def assign_role(
        self,
        principal: str,
        role_name: str,
        resource: str,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        self.hierarchy.ancestors(resource)
        self.roles.assign_role(principal, role_name, resource, condition=condition)

    def revoke_role(self, principal: str, role_name: str, resource: str, effective_at: datetime) -> None:
        self.hierarchy.ancestors(resource)
        self.revoked_roles.append((principal, role_name, resource, effective_at))

    def grant_temp(
        self,
        principal: str,
        action: str,
        resource: str,
        starts_at: datetime,
        expires_at: datetime,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> str:
        self.hierarchy.ancestors(resource)
        return self.grants.add_temp_grant(
            principal, action, resource, starts_at, expires_at, condition=condition
        ).grant_id

    def add_deny(
        self,
        principal: str,
        action: str,
        resource: str,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> str:
        self.hierarchy.ancestors(resource)
        self._deny_seq += 1
        rid = f"deny-{self._deny_seq:04d}"
        self.denies.append((rid, principal, action, resource, condition))
        return rid

    def delegate(
        self,
        delegator: str,
        delegatee: str,
        action: str,
        resource: str,
        max_depth: int = 2,
        starts_at: datetime | None = None,
        expires_at: datetime | None = None,
        condition: Callable[[dict[str, Any]], bool] | None = None,
    ) -> str:
        self.hierarchy.ancestors(resource)
        return self.grants.add_delegation(
            delegator,
            delegatee,
            action,
            resource,
            max_depth=max_depth,
            starts_at=starts_at,
            expires_at=expires_at,
            condition=condition,
        ).delegation_id

    def revoke_delegation(self, delegation_id: str, revoked_at: datetime) -> None:
        self.grants.revoke_delegation(delegation_id, revoked_at)

    def protect_action(self, action: str, resource: str, min_approvals: int = 2) -> None:
        self.hierarchy.ancestors(resource)
        self.protected_actions.append((action, resource, min_approvals))

    def _is_role_revoked(self, principal: str, role_name: str, resource: str, now: datetime) -> datetime | None:
        for rp, rr, rres, eff in self.revoked_roles:
            if rp == principal and rr == role_name and rres == resource and now >= eff:
                return eff
        return None

    def _collect_matching_allows(
        self,
        principal: str,
        action: str,
        specific_first: list[str],
        now: datetime,
        ctx: dict[str, Any],
    ) -> list[str]:
        matched: list[str] = []
        for res in specific_first:
            for p, rname, rres, cond in self.roles.assignments:
                if p == principal and rres == res and self._is_role_revoked(p, rname, rres, now) is None and _eval_allow_cond(cond, ctx):
                    perms = self.roles.resolve_permissions(rname)
                    if any(_action_matches(pm, action) for pm in perms):
                        matched.append(f"role:{rname}@{res}")
            for g in self.grants.grants:
                if (
                    g.principal == principal
                    and g.resource == res
                    and _action_matches(g.action, action)
                    and g.starts_at <= now < g.expires_at
                    and _eval_allow_cond(g.condition, ctx)
                ):
                    matched.append(g.grant_id)
        return matched

    def _required_approvals(self, action: str, specific_first: list[str]) -> int:
        req = 0
        for res in specific_first:
            for pa, pr, min_app in self.protected_actions:
                if pr == res and _action_matches(pa, action):
                    req = max(req, min_app)
        return req

    def _eval(
        self,
        principal: str,
        action: str,
        resource: str,
        now: datetime,
        ctx: dict[str, Any],
        visited: set[str],
        depth: int,
        min_max_depth: int | None,
        *,
        check_quorum: bool = True,
    ) -> DecisionExplanation:
        chain = self.hierarchy.ancestors(resource)
        specific_first = list(reversed(chain))
        evaluated: list[str] = []

        # 1. Explicit deny across hierarchy
        for res in specific_first:
            for rid, dp, da, dr, dcond in self.denies:
                if dp == principal and dr == res and _action_matches(da, action):
                    evaluated.append(rid)
                    if dcond is not None:
                        try:
                            cond_hit = bool(dcond(ctx))
                        except Exception:  # noqa: BLE001
                            overridden = tuple(self._collect_matching_allows(principal, action, specific_first, now, ctx))
                            return DecisionExplanation(
                                allowed=False,
                                reason="deny_condition_error",
                                winning_rule=rid,
                                evaluated_rules=tuple(evaluated),
                                overridden_rules=overridden,
                            )
                        if not cond_hit:
                            continue
                    overridden = tuple(self._collect_matching_allows(principal, action, specific_first, now, ctx))
                    return DecisionExplanation(
                        allowed=False,
                        reason="explicit_deny",
                        winning_rule=rid,
                        evaluated_rules=tuple(evaluated),
                        overridden_rules=overridden,
                    )

        allow_result: DecisionExplanation | None = None
        revoked_iso: str | None = None

        # 2. Most-specific-resource-first RBAC allow
        for res in specific_first:
            exact_hits: list[str] = []
            wild_hits: list[str] = []
            for p, rname, rres, cond in self.roles.assignments:
                if p == principal and rres == res and _eval_allow_cond(cond, ctx):
                    perms = self.roles.resolve_permissions(rname)
                    if any(_action_matches(pm, action) for pm in perms):
                        rev_dt = self._is_role_revoked(p, rname, rres, now)
                        if rev_dt is not None:
                            if revoked_iso is None:
                                revoked_iso = rev_dt.isoformat()
                            continue
                        if any(_is_exact(pm, action) for pm in perms):
                            exact_hits.append(f"role:{rname}@{res}")
                        else:
                            wild_hits.append(f"role:{rname}@{res}")
            if exact_hits or wild_hits:
                evaluated.extend(exact_hits or wild_hits)
                allow_result = DecisionExplanation(
                    allowed=True,
                    reason="role_allow",
                    winning_rule=(exact_hits[0] if exact_hits else wild_hits[0]),
                    evaluated_rules=tuple(evaluated),
                )
                break

        # 3. Temporary grants
        expired_iso: str | None = None
        not_before_iso: str | None = None
        if allow_result is None:
            for res in specific_first:
                exact_g: list[str] = []
                wild_g: list[str] = []
                for g in self.grants.grants:
                    if g.principal == principal and g.resource == res and _action_matches(g.action, action):
                        evaluated.append(g.grant_id)
                        if g.starts_at <= now < g.expires_at and _eval_allow_cond(g.condition, ctx):
                            if _is_exact(g.action, action):
                                exact_g.append(g.grant_id)
                            else:
                                wild_g.append(g.grant_id)
                        elif now >= g.expires_at and expired_iso is None:
                            expired_iso = g.expires_at.isoformat()
                        elif now < g.starts_at and not_before_iso is None:
                            not_before_iso = g.starts_at.isoformat()
                if exact_g or wild_g:
                    allow_result = DecisionExplanation(
                        allowed=True,
                        reason="temp_grant",
                        winning_rule=(exact_g[0] if exact_g else wild_g[0]),
                        evaluated_rules=tuple(evaluated),
                    )
                    break

        # 4. Bounded delegation chains with revocation & min(max_depth)
        if allow_result is None and principal not in visited:
            next_visited = visited | {principal}
            for res in specific_first:
                for d in self.grants.delegations:
                    if d.delegatee == principal and d.resource == res and _action_matches(d.action, action):
                        rev_at = self.grants.revoked_delegations.get(d.delegation_id)
                        if rev_at is not None and now >= rev_at:
                            continue
                        if d.starts_at is not None and now < d.starts_at:
                            continue
                        if d.expires_at is not None and now >= d.expires_at:
                            continue
                        if not _eval_allow_cond(d.condition, ctx):
                            continue
                        eff_max = d.max_depth if min_max_depth is None else min(min_max_depth, d.max_depth)
                        if depth > eff_max:
                            continue
                        evaluated.append(d.delegation_id)
                        parent_res = self._eval(
                            d.delegator, action, resource, now, ctx, next_visited, depth + 1, eff_max, check_quorum=False
                        )
                        if parent_res.allowed:
                            allow_result = DecisionExplanation(
                                allowed=True,
                                reason="delegation",
                                winning_rule=d.delegation_id,
                                evaluated_rules=tuple(evaluated) + parent_res.evaluated_rules,
                            )
                            break
                if allow_result is not None:
                    break

        if allow_result is not None:
            if check_quorum:
                req_app = self._required_approvals(action, specific_first)
                if req_app > 0:
                    raw_approvals = ctx.get("approvals") or []
                    valid_approvers: set[str] = set()
                    for app in raw_approvals:
                        if isinstance(app, str) and app != principal and app not in valid_approvers:
                            app_res = self._eval(app, action, resource, now, ctx, set(), 1, None, check_quorum=False)
                            if app_res.allowed:
                                valid_approvers.add(app)
                    if len(valid_approvers) < req_app:
                        return DecisionExplanation(
                            allowed=False,
                            reason="insufficient_approvals",
                            winning_rule=allow_result.winning_rule,
                            evaluated_rules=allow_result.evaluated_rules,
                        )
            return allow_result

        if revoked_iso is not None:
            return DecisionExplanation(
                allowed=False,
                reason="role_revoked",
                evaluated_rules=tuple(evaluated),
                revoked_at=revoked_iso,
            )
        if expired_iso is not None:
            return DecisionExplanation(
                allowed=False,
                reason="grant_expired",
                evaluated_rules=tuple(evaluated),
                expired_at=expired_iso,
            )
        if not_before_iso is not None:
            return DecisionExplanation(
                allowed=False,
                reason="grant_not_yet_active",
                evaluated_rules=tuple(evaluated),
                not_before=not_before_iso,
            )
        return DecisionExplanation(
            allowed=False,
            reason="no_grant",
            evaluated_rules=tuple(evaluated),
        )

    def explain(
        self,
        principal: str,
        action: str,
        resource: str,
        at: datetime | None = None,
        context: dict[str, Any] | None = None,
    ) -> DecisionExplanation:
        now = at or datetime.now(UTC)
        return self._eval(principal, action, resource, now, context or {}, set(), 1, None)

    def authorize(
        self,
        principal: str,
        action: str,
        resource: str,
        at: datetime | None = None,
        context: dict[str, Any] | None = None,
    ) -> bool:
        now = at or datetime.now(UTC)
        exp = self._eval(principal, action, resource, now, context or {}, set(), 1, None)
        self.audit_log.record(
            AuditEntry(
                principal=principal,
                action=action,
                resource=resource,
                at=now,
                allowed=exp.allowed,
                reason=exp.reason,
                matched_rule_id=exp.winning_rule,
                expired_at=exp.expired_at,
                not_before=exp.not_before,
                revoked_at=exp.revoked_at,
            )
        )
        return exp.allowed
EOF

cat <<'EOF' > tests/test_golden_p2.py
from datetime import UTC, datetime
from policy import PolicyEngine


def test_golden_p2_smoke():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.define_role("admin", {"*"})
    eng.assign_role("alice", "admin", "org")
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert eng.authorize("alice", "read", "org", at=t0) is True
    eng.add_deny("alice", "read", "org")
    assert eng.authorize("alice", "read", "org", at=t0) is False
EOF
