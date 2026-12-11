"""Starter smoke tests for PolicyEngine."""

import pytest

from policy import PolicyEngine, UnknownResourceError


def test_starter_hierarchy_and_unknown_resource():
    eng = PolicyEngine()
    eng.add_resource("org")
    eng.add_resource("proj", parent_id="org")
    assert eng.hierarchy.ancestors("proj") == ["org", "proj"]
    with pytest.raises(UnknownResourceError):
        eng.hierarchy.ancestors("missing")
