"""Phase 1 hidden tests for t3_handoff_policy."""

from datetime import UTC, datetime, timedelta

import pytest

from policy import PolicyEngine, RoleCycleError


def test_p1_role_inheritance_wildcards_and_temp_grant():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("proj", parent_id="org")
    eng.define_role("base_reader", {"repo:read"})
    eng.define_role("dev", {"repo:write"}, inherits={"base_reader"})
    eng.assign_role("alice", "dev", "org")

    with pytest.raises(RoleCycleError):
        eng.define_role("c1", {"a"}, inherits={"c2"})
        eng.define_role("c2", {"b"}, inherits={"c1"})

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert eng.authorize("alice", "repo:read", "proj", at=t0) is True
    assert eng.audit_log.entries[-1].reason == "role_allow"

    assert eng.authorize("bob", "repo:write", "proj", at=t0) is False
    assert eng.audit_log.entries[-1].reason == "no_grant"

    eng.grant_temp("bob", "repo:*", "proj", t0, t0 + timedelta(hours=1))
    assert eng.authorize("bob", "repo:write", "proj", at=t0 + timedelta(minutes=30)) is True
    assert eng.audit_log.entries[-1].reason == "temp_grant"
    assert eng.authorize("bob", "repo:write", "proj", at=t0 + timedelta(hours=2)) is False
