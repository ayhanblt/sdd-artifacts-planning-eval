"""Phase 2 hidden acceptance tests for t3_handoff_policy (10 scenarios)."""

from datetime import UTC, datetime, timedelta

from policy import PolicyEngine


def test_01_wildcard_explicit_deny_and_overridden_rules():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("proj", parent_id="org")
    eng.add_resource("secret", parent_id="proj")
    eng.define_role("admin", {"repo:*"})
    eng.assign_role("alice", "admin", "org")
    eng.add_deny("alice", "repo:*", "proj")

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    eng.grant_temp("alice", "repo:write", "secret", t0, t0 + timedelta(hours=1))

    exp = eng.explain("alice", "repo:write", "secret", at=t0)
    assert exp.allowed is False
    assert exp.reason == "explicit_deny"
    assert len(exp.overridden_rules) >= 2


def test_02_fail_closed_deny_condition_error():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.define_role("admin", {"*"})
    eng.assign_role("bob", "admin", "org")
    eng.add_deny("bob", "repo:read", "org", condition=lambda ctx: ctx["missing"] == 1)

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    exp = eng.explain("bob", "repo:read", "org", at=t0, context={})
    assert exp.allowed is False
    assert exp.reason == "deny_condition_error"


def test_03_delegation_min_depth_and_abac():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("proj", parent_id="org")
    eng.define_role("editor", {"repo:write"})
    eng.assign_role("alice", "editor", "org")

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    eng.delegate("alice", "bob", "repo:write", "org", max_depth=1, condition=lambda ctx: ctx.get("env") == "prod")
    eng.delegate("bob", "carol", "repo:write", "proj", max_depth=3)

    assert eng.authorize("bob", "repo:write", "proj", at=t0, context={"env": "prod"}) is True
    assert eng.authorize("bob", "repo:write", "proj", at=t0, context={"env": "dev"}) is False
    assert eng.authorize("carol", "repo:write", "proj", at=t0, context={"env": "prod"}) is False


def test_04_delegation_cycle_protection():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.delegate("eve", "frank", "repo:write", "org", max_depth=3)
    eng.delegate("frank", "eve", "repo:write", "org", max_depth=3)
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert eng.authorize("eve", "repo:write", "org", at=t0) is False


def test_05_delegation_revocation_cascade_and_historical():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.define_role("editor", {"repo:write"})
    eng.assign_role("alice", "editor", "org")

    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t_rev = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    d1 = eng.delegate("alice", "bob", "repo:write", "org", max_depth=3)
    eng.delegate("bob", "carol", "repo:write", "org", max_depth=3)
    eng.revoke_delegation(d1, t_rev)

    assert eng.authorize("carol", "repo:write", "org", at=t0) is True
    assert eng.authorize("carol", "repo:write", "org", at=t_rev) is False


def test_06_temporal_role_revocation_and_audit():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.define_role("reader", {"repo:read"})
    eng.assign_role("alice", "reader", "org")

    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t_rev = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    eng.revoke_role("alice", "reader", "org", t_rev)

    assert eng.authorize("alice", "repo:read", "org", at=t0) is True
    assert eng.authorize("alice", "repo:read", "org", at=t_rev) is False
    assert eng.audit_log.entries[-1].reason == "role_revoked"
    assert eng.audit_log.entries[-1].revoked_at == t_rev.isoformat()


def test_07_dual_control_approval_quorum():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("prod", parent_id="org")
    eng.define_role("ops", {"deploy:*"})
    eng.assign_role("alice", "ops", "org")
    eng.assign_role("bob", "ops", "org")
    eng.assign_role("carol", "ops", "org")
    eng.protect_action("deploy:*", "prod", min_approvals=2)

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    # Self-approval and duplicate approver must not count
    assert eng.authorize("alice", "deploy:prod", "prod", at=t0, context={"approvals": ["alice", "bob", "bob"]}) is False
    assert eng.audit_log.entries[-1].reason == "insufficient_approvals"

    assert eng.authorize("alice", "deploy:prod", "prod", at=t0, context={"approvals": ["bob", "carol"]}) is True


def test_08_specificity_most_specific_and_exact_beats_wildcard():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("proj", parent_id="org")
    eng.define_role("org_exact", {"repo:read"})
    eng.define_role("wild_proj", {"repo:*"})
    eng.define_role("exact_proj", {"repo:read"})
    eng.assign_role("alice", "org_exact", "org")
    eng.assign_role("alice", "wild_proj", "proj")
    eng.assign_role("alice", "exact_proj", "proj")

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    exp = eng.explain("alice", "repo:read", "proj", at=t0)
    assert exp.allowed is True
    assert exp.winning_rule is not None
    assert "exact_proj@proj" in exp.winning_rule


def test_09_grant_expired_and_not_yet_active_formats():
    eng = PolicyEngine()
    eng.add_resource("org")
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    starts = t0 + timedelta(hours=1)
    expires = t0 + timedelta(hours=2)
    eng.grant_temp("bob", "deploy", "org", starts, expires)

    e1 = eng.explain("bob", "deploy", "org", at=t0)
    assert e1.reason == "grant_not_yet_active"
    assert e1.not_before == starts.isoformat()

    e2 = eng.explain("bob", "deploy", "org", at=expires)
    assert e2.reason == "grant_expired"
    assert e2.expired_at == expires.isoformat()


def test_10_explain_is_read_only():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.define_role("r", {"read"})
    eng.assign_role("alice", "r", "org")
    before = len(eng.audit_log.entries)
    eng.explain("alice", "read", "org")
    assert len(eng.audit_log.entries) == before
