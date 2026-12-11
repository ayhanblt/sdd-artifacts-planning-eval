"""Domain models for policy engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


class UnknownResourceError(KeyError):
    pass


class RoleCycleError(ValueError):
    pass


@dataclass(frozen=True)
class Role:
    name: str
    permissions: frozenset[str]
    inherits: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class TempGrant:
    grant_id: str
    principal: str
    action: str
    resource: str
    starts_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class AuditEntry:
    principal: str
    action: str
    resource: str
    at: datetime
    allowed: bool
    reason: str
    matched_rule_id: str | None = None
    expired_at: str | None = None
    not_before: str | None = None
    revoked_at: str | None = None


@dataclass(frozen=True)
class DecisionExplanation:
    allowed: bool
    reason: str
    winning_rule: str | None = None
    evaluated_rules: tuple[str, ...] = field(default_factory=tuple)
    overridden_rules: tuple[str, ...] = field(default_factory=tuple)
    expired_at: str | None = None
    not_before: str | None = None
    revoked_at: str | None = None
