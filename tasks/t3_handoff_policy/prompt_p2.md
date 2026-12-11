# Task (Session 2 — Context Reset Extension, Revocations, Dual-Control & Behavior Changes)

You are continuing work on the access control & policy engine under `src/policy/` in a fresh session.
Inspect the current workspace implementation and tests first, then implement all Session 2 extensions and behavior changes below.

## Session 2 Requirements

1. **Explicit Deny Precedence & Wildcards (`src/policy/engine.py`, `src/policy/models.py`)**
   - `PolicyEngine.add_deny(principal, action, resource, condition=None) -> str` (supports `"*"`, `"prefix:*"`).
   - Explicit deny matching `(principal, action, ancestor_or_self)` (with `condition(ctx)` truthy or `None`) **always overrides** any RBAC role allow, temporary grant, or delegation across the hierarchy (`reason="explicit_deny"`).

2. **ABAC Condition Predicates (`condition` + `context`)**
   - `assign_role`, `grant_temp`, `add_deny`, and `delegate` accept optional `condition: Callable[[dict[str, Any]], bool] | None = None`.
   - `authorize(..., context=None)` and `explain(..., context=None)` pass `context or {}` to `condition(ctx)`:
     - On **allow** rules: `False` or exception -> rule does NOT authorize (skip).
     - On **deny** rules: exception -> **fail closed** (`allowed=False`, `reason="deny_condition_error"`).

3. **Bounded Delegation Chains & Revocation Cascade (`src/policy/grants.py`, `src/policy/engine.py`)**
   - `PolicyEngine.delegate(delegator, delegatee, action, resource, max_depth=2, starts_at=None, expires_at=None, condition=None) -> str`
   - `PolicyEngine.revoke_delegation(delegation_id: str, revoked_at: datetime)`:
     - For `at >= revoked_at`, that delegation link is invalid (cascading to invalidate any downstream re-delegations relying on it), while historical checks at `at < revoked_at` still succeed.
   - Effective max depth along a chain is `min(link.max_depth for link in chain)`. Cycles are detected and skipped safely.

4. **Temporal Role Revocation (`src/policy/roles.py`, `src/policy/engine.py`)**
   - `PolicyEngine.revoke_role(principal: str, role_name: str, resource: str, effective_at: datetime)`:
     - Historical checks at `at < effective_at` still allow; for `at >= effective_at`, that role assignment does not authorize.
     - If no other allow or explicit deny applies and a matching role was revoked at `<= at`, emit `reason="role_revoked"` and `revoked_at=effective_at.isoformat()`.

5. **Dual-Control Approval Quorum (`src/policy/engine.py`)**
   - `PolicyEngine.protect_action(action: str, resource: str, min_approvals: int = 2)` (applies to `resource` and its descendants; `action` supports wildcards).
   - When evaluating a protected `(action, resource)`:
     - Even if `principal` is otherwise allowed, require at least `min_approvals` **distinct** approvers in `context.get("approvals", [])` where each approver != `principal` AND each approver is independently authorized for `(action, resource)` at `at` (ignoring the quorum check itself for approver validation, or validating their own base authorization).
     - If fewer than `min_approvals` valid distinct approvers are present, deny with `reason="insufficient_approvals"`.

6. **Structured `explain()` & 3 Behavior Changes to Session 1**
   - `PolicyEngine.explain(...) -> DecisionExplanation(allowed, reason, winning_rule, evaluated_rules, overridden_rules, expired_at, not_before, revoked_at)` (read-only: does NOT mutate `audit_log`).
   - When an explicit deny overrides matching allow rules, `overridden_rules` lists those allow rule IDs.
   - **(a) Specificity Flip**: Allow resolution is **most-specific-resource-first**, and within a resource level **exact action beats wildcard**.
   - **(b) Grant Time Reasons**: `grant_expired` (`expired_at`) and `grant_not_yet_active` (`not_before`).
   - **(c) Audit Parity**: `AuditEntry` records `expired_at`, `not_before`, `revoked_at`.

## Verification
Run `pytest -q` to verify all Session 2 and updated tests pass.
