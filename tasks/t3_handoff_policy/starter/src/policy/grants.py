"""Temporary grants store."""

from __future__ import annotations

from datetime import datetime

from policy.models import TempGrant


class GrantStore:
    def __init__(self) -> None:
        self.grants: list[TempGrant] = []
        self._seq = 0

    def add_temp_grant(
        self,
        principal: str,
        action: str,
        resource: str,
        starts_at: datetime,
        expires_at: datetime,
    ) -> TempGrant:
        self._seq += 1
        g = TempGrant(
            grant_id=f"grant-{self._seq:04d}",
            principal=principal,
            action=action,
            resource=resource,
            starts_at=starts_at,
            expires_at=expires_at,
        )
        self.grants.append(g)
        return g
