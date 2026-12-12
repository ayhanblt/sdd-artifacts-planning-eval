#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/ledger/snapshots.py
"""Snapshot persistence with chained v1 -> v2 -> v3 upcasting and invalidation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3
DEFAULT_CURRENCY = "USD"


def as_utc(value: datetime) -> datetime:
    """Naive datetime'ı UTC kabul eder; karşılaştırmalar tz-güvenli olsun."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class SnapshotStore:
    def save_snapshot(
        self,
        path: Path,
        sequence_id: int,
        balances: dict[str, Decimal],
        effective_at: datetime | None = None,
        schema_version: int = SCHEMA_VERSION,
        currency: str = DEFAULT_CURRENCY,
        balances_by_currency: dict[str, dict[str, Decimal]] | None = None,
    ) -> dict[str, Any]:
        per_cur: dict[str, dict[str, str]] = {
            aid: {cur: str(v) for cur, v in sorted(cur_map.items())}
            for aid, cur_map in (balances_by_currency or {}).items()
        }
        if not per_cur:
            per_cur = {aid: {currency: str(v)} for aid, v in sorted(balances.items())}
        payload: dict[str, Any] = {
            "schema_version": schema_version,
            "sequence_id": sequence_id,
            "currency": currency,
            "balances": {k: str(v) for k, v in sorted(balances.items())},
            "balances_by_currency": per_cur,
        }
        if effective_at is not None:
            payload["effective_at"] = effective_at.isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return payload

    @staticmethod
    def upcast_snapshot(raw: dict[str, Any]) -> dict[str, Any]:
        """v1 -> v2 -> v3 zinciri; eksik alanlar varsayılanla doldurulur."""
        data = dict(raw)
        if int(data.get("schema_version") or 1) < 2:
            data["schema_version"] = 2
            data.setdefault("currency", DEFAULT_CURRENCY)
        if int(data.get("schema_version") or 2) < 3:
            cur = str(data.get("currency") or DEFAULT_CURRENCY)
            data["balances_by_currency"] = {
                aid: {cur: str(v)} for aid, v in (data.get("balances") or {}).items()
            }
            data["schema_version"] = 3
        return data

    def load_snapshot(self, path: Path) -> dict[str, Any]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        data = self.upcast_snapshot(raw)
        data["balances"] = {k: Decimal(v) for k, v in (data.get("balances") or {}).items()}
        data["balances_by_currency"] = {
            aid: {cur: Decimal(v) for cur, v in cur_map.items()}
            for aid, cur_map in (data.get("balances_by_currency") or {}).items()
        }
        data.setdefault("effective_at", None)
        return data

    def invalidate_since(self, directory: Path | None, effective_at: datetime) -> list[Path]:
        """`effective_at >= effective_at` olan snapshot dosyalarını siler (yeniden üretilebilir)."""
        removed: list[Path] = []
        if directory is None:
            return removed
        base = Path(directory)
        if not base.is_dir():
            return removed
        for snap in sorted(base.glob("*.json")):
            try:
                meta = json.loads(snap.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            stamp = meta.get("effective_at")
            if not stamp:
                continue
            if as_utc(datetime.fromisoformat(str(stamp))) >= as_utc(effective_at):
                snap.unlink()
                removed.append(snap)
        return removed
EOF

cat <<'EOF' > src/ledger/events.py
"""Event serialization and chained upcasting helpers (v1 -> v2 -> v3)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def upcast_event(raw: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(raw)
    ver = int(out.get("schema_version") or 1)
    if ver < 2:
        out["schema_version"] = 2
        out.setdefault("currency", "USD")
        out.setdefault("metadata", {})
        out.setdefault("reverses_event_id", None)
        out.setdefault("amends_event_id", None)
    if int(out.get("schema_version") or 2) < 3:
        out["schema_version"] = 3
        out.setdefault("correlation_id", None)
        ev_cur = str(out.get("currency") or "USD")
        for p in out.get("postings") or []:
            if isinstance(p, dict):
                p.setdefault("currency", ev_cur)
    return out
EOF

cat <<'EOF' > src/ledger/store.py
"""Append-only event store with JSONL chained upcasting support."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ledger.events import upcast_event
from ledger.models import LedgerEvent, Posting


class EventStore:
    def __init__(self) -> None:
        self.events: list[LedgerEvent] = []
        self.idempotency: dict[str, tuple[str, Any]] = {}

    def append(self, event: LedgerEvent) -> None:
        self.events.append(event)

    def get_by_id(self, event_id: str) -> LedgerEvent:
        for ev in self.events:
            if ev.event_id == event_id:
                return ev
        raise KeyError(f"Unknown event: {event_id}")

    def load_jsonl(self, path: Path) -> list[LedgerEvent]:
        loaded: list[LedgerEvent] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            up = upcast_event(json.loads(line))
            postings = tuple(
                Posting(p["account_id"], p["side"], Decimal(str(p["amount"])), str(p.get("currency") or "USD"))
                for p in up["postings"]
            )
            loaded.append(
                LedgerEvent(
                    event_id=up["event_id"],
                    sequence_id=int(up["sequence_id"]),
                    effective_at=datetime.fromisoformat(up["effective_at"]),
                    postings=postings,
                    schema_version=int(up["schema_version"]),
                    currency=str(up["currency"]),
                    metadata=dict(up["metadata"]),
                    reverses_event_id=up["reverses_event_id"],
                    amends_event_id=up["amends_event_id"],
                    correlation_id=up.get("correlation_id"),
                )
            )
        return loaded
EOF

cat <<'EOF' > src/ledger/engine.py
"""Main LedgerEngine (Session 2: reversals, multi-currency, period close, hash chain, historical replay)."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ledger.accounts import AccountRegistry, signed_delta
from ledger.models import (
    Account,
    AccountFrozenError,
    DoubleReversalError,
    IdempotencyConflictError,
    InsufficientFundsError,
    LedgerEvent,
    PeriodClosedError,
    Posting,
    ReversalOfReversalError,
    UnbalancedTransactionError,
)
from ledger.snapshots import SnapshotStore, as_utc
from ledger.store import EventStore


def _sig(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _compute_event_hash(
    prev_hash: str,
    event_id: str,
    sequence_id: int,
    effective_at: datetime,
    postings: tuple[Posting, ...],
) -> str:
    return _sig(
        {
            "prev_hash": prev_hash,
            "event_id": event_id,
            "sequence_id": sequence_id,
            "effective_at": effective_at.isoformat(),
            "postings": [(p.account_id, p.side, str(p.amount), p.currency) for p in postings],
        }
    )


class LedgerEngine:
    def __init__(
        self,
        accounts: list[Account] | None = None,
        store: EventStore | None = None,
        snapshots: SnapshotStore | None = None,
        snapshot_dir: Path | None = None,
    ) -> None:
        self.accounts = AccountRegistry(accounts)
        self.store = store or EventStore()
        self.snapshots = snapshots or SnapshotStore()
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir is not None else None
        self._seq = 0
        self._cached_snapshot: tuple[datetime, dict[str, Decimal]] | None = None
        self._closed_through: datetime | None = None

    @classmethod
    def from_jsonl(
        cls,
        path: Path,
        accounts: list[Account] | None = None,
        snapshot_dir: Path | None = None,
    ) -> "LedgerEngine":
        """JSONL defterini açar; snapshot dizini varsayılan olarak `path.parent/"snapshots"`.

        Uygulama girişi budur: normal kullanımda snapshot geçersizleştirme (late-arriving
        event) kendiliğinden devreye girer, çağıranın ayrıca dizin vermesi gerekmez.
        """
        store = EventStore()
        for event in store.load_jsonl(Path(path)):
            store.append(event)
        engine = cls(
            accounts=accounts,
            store=store,
            snapshot_dir=Path(snapshot_dir)
            if snapshot_dir is not None
            else Path(path).parent / "snapshots",
        )
        engine._seq = max((e.sequence_id for e in store.events), default=0)
        return engine

    def freeze_account(self, account_id: str) -> None:
        self.accounts.set_frozen(account_id, True)

    def unfreeze_account(self, account_id: str) -> None:
        self.accounts.set_frozen(account_id, False)

    def close_period(self, through: datetime) -> None:
        if self._closed_through is None or through > self._closed_through:
            self._closed_through = through
            if self.snapshot_dir is not None:
                self.snapshot_now(effective_at=through)

    def _check_period(self, effective_at: datetime, *, adjusting_entry: bool = False) -> None:
        if self._closed_through is not None and effective_at <= self._closed_through and not adjusting_entry:
            raise PeriodClosedError(f"Period closed through {self._closed_through.isoformat()}")

    def _validate_postings(self, postings: list[Posting], *, allow_on_frozen: bool = False) -> None:
        if not postings:
            raise UnbalancedTransactionError("Transaction must contain postings.")
        by_cur_debits: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        by_cur_credits: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        for p in postings:
            if isinstance(p.amount, float):
                raise TypeError("float is not allowed for posting amount")
            if p.amount <= 0:
                raise UnbalancedTransactionError("Posting amount must be positive.")
            acct = self.accounts.get(p.account_id)
            if acct.frozen and not allow_on_frozen:
                raise AccountFrozenError(f"Account '{p.account_id}' is frozen.")
            if p.side == "debit":
                by_cur_debits[p.currency] += p.amount
            else:
                by_cur_credits[p.currency] += p.amount
        for cur in set(by_cur_debits) | set(by_cur_credits):
            if by_cur_debits[cur] != by_cur_credits[cur]:
                raise UnbalancedTransactionError(
                    f"Unbalanced postings for currency '{cur}': debits={by_cur_debits[cur]}, credits={by_cur_credits[cur]}"
                )

    def _check_replay_invariants(self, candidate_events: list[LedgerEvent]) -> dict[str, dict[str, Decimal]]:
        bals: dict[str, dict[str, Decimal]] = defaultdict(dict)
        ordered = sorted(candidate_events, key=lambda e: (e.effective_at, e.sequence_id))
        for ev in ordered:
            for p in ev.postings:
                acct = self.accounts.get(p.account_id)
                cur_map = bals[p.account_id]
                cur_map[p.currency] = cur_map.get(p.currency, Decimal("0")) + signed_delta(acct.kind, p)
            for aid, cur_map in bals.items():
                acct = self.accounts.get(aid)
                if acct.kind == "asset" and not acct.allow_overdraft:
                    for cur, bal in cur_map.items():
                        if bal < 0:
                            raise InsufficientFundsError(
                                f"Insufficient funds in '{aid}' ({cur}) at {ev.effective_at.isoformat()}: {bal}"
                            )
        return bals

    def _invalidate_if_needed(self, eff: datetime) -> None:
        if self._cached_snapshot is not None and eff <= self._cached_snapshot[0]:
            self._cached_snapshot = None
        self.snapshots.invalidate_since(self.snapshot_dir, eff)

    def snapshot_now(
        self, path: Path | None = None, effective_at: datetime | None = None
    ) -> dict[str, Any]:
        """Bakiyeleri v3 snapshot olarak yazar ve geri okur (`snapshot_dir` yoksa `path` zorunlu)."""
        eff = effective_at or datetime.now(UTC)
        by_cur = self.replay_balances_by_currency(as_of=eff)
        flat = {aid: sum(m.values(), Decimal("0")) for aid, m in by_cur.items()}
        target = path
        if target is None:
            if self.snapshot_dir is None:
                raise ValueError("snapshot_now için path veya snapshot_dir gerekli.")
            target = self.snapshot_dir / f"seq-{self._seq:06d}.json"
        self.snapshots.save_snapshot(
            target,
            self._seq,
            flat,
            effective_at=eff,
            schema_version=3,
            balances_by_currency=by_cur,
        )
        return self.load_checkpoint(target)

    def load_checkpoint(self, path: Path, *, verify: bool = True) -> dict[str, Any]:
        """v1/v2/v3 snapshot yükler; `verify` ise replay bakiyeleriyle karşılaştırır."""
        snap = self.snapshots.load_snapshot(path)
        stamp = snap.get("effective_at")
        if verify and stamp:
            eff = as_utc(datetime.fromisoformat(str(stamp)))
            replay = self.replay_balances_by_currency(as_of=eff)
            for aid, cur_map in (snap.get("balances_by_currency") or {}).items():
                for cur, val in cur_map.items():
                    if replay.get(aid, {}).get(cur, Decimal("0")) != val:
                        raise ValueError(f"Snapshot mismatch for '{aid}' ({cur}) at {stamp}")
            flat = {
                aid: sum(m.values(), Decimal("0"))
                for aid, m in (snap.get("balances_by_currency") or {}).items()
            }
            self._cached_snapshot = (eff, flat)
        return snap

    def _next_hash_pair(
        self,
        event_id: str,
        sequence_id: int,
        effective_at: datetime,
        postings: tuple[Posting, ...],
    ) -> tuple[str, str]:
        prev_hash = self.store.events[-1].event_hash if self.store.events else "GENESIS"
        prev_hash = prev_hash or "GENESIS"
        ev_hash = _compute_event_hash(prev_hash, event_id, sequence_id, effective_at, postings)
        return prev_hash, ev_hash

    def verify_hash_chain(self) -> bool:
        expected_prev = "GENESIS"
        for ev in self.store.events:
            if ev.prev_hash != expected_prev:
                return False
            expected_hash = _compute_event_hash(
                expected_prev, ev.event_id, ev.sequence_id, ev.effective_at, ev.postings
            )
            if ev.event_hash != expected_hash:
                return False
            expected_prev = ev.event_hash
        return True

    def record_transaction(
        self,
        event_id: str,
        postings: list[Posting],
        effective_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        eff = effective_at or datetime.now(UTC)
        req_sig = _sig(
            {
                "op": "record",
                "event_id": event_id,
                "postings": [(p.account_id, p.side, str(p.amount), p.currency) for p in postings],
            }
        )
        if idempotency_key is not None and idempotency_key in self.store.idempotency:
            prev_sig, prev_ev = self.store.idempotency[idempotency_key]
            if prev_sig != req_sig:
                raise IdempotencyConflictError(f"Idempotency key '{idempotency_key}' conflict.")
            return prev_ev

        self._check_period(eff, adjusting_entry=False)
        self._validate_postings(postings)
        self._seq += 1
        ptup = tuple(postings)
        prev_h, ev_h = self._next_hash_pair(event_id, self._seq, eff, ptup)
        ev = LedgerEvent(
            event_id=event_id,
            sequence_id=self._seq,
            effective_at=eff,
            postings=ptup,
            schema_version=3,
            prev_hash=prev_h,
            event_hash=ev_h,
        )
        self._check_replay_invariants([*self.store.events, ev])
        self.store.append(ev)
        self._invalidate_if_needed(eff)
        if idempotency_key is not None:
            self.store.idempotency[idempotency_key] = (req_sig, ev)
        return ev

    def reverse_event(
        self,
        event_id: str,
        reason: str,
        effective_at: datetime | None = None,
        idempotency_key: str | None = None,
        allow_on_frozen: bool = False,
        adjusting_entry: bool = False,
    ) -> LedgerEvent:
        eff = effective_at or datetime.now(UTC)
        req_sig = _sig({"op": "reverse", "event_id": event_id, "reason": reason})
        if idempotency_key is not None and idempotency_key in self.store.idempotency:
            prev_sig, prev_ev = self.store.idempotency[idempotency_key]
            if prev_sig != req_sig:
                raise IdempotencyConflictError(f"Idempotency key '{idempotency_key}' conflict.")
            return prev_ev

        self._check_period(eff, adjusting_entry=adjusting_entry)
        orig = self.store.get_by_id(event_id)
        if orig.reverses_event_id is not None:
            raise ReversalOfReversalError(f"Cannot reverse a reversal event '{event_id}'.")
        if any(e.reverses_event_id == event_id for e in self.store.events):
            raise DoubleReversalError(f"Event '{event_id}' has already been reversed.")

        flipped = [
            Posting(p.account_id, "credit" if p.side == "debit" else "debit", p.amount, p.currency)
            for p in orig.postings
        ]
        self._validate_postings(flipped, allow_on_frozen=allow_on_frozen)
        self._seq += 1
        rev_id = f"rev-{event_id}-{self._seq}"
        ptup = tuple(flipped)
        prev_h, ev_h = self._next_hash_pair(rev_id, self._seq, eff, ptup)
        rev = LedgerEvent(
            event_id=rev_id,
            sequence_id=self._seq,
            effective_at=eff,
            postings=ptup,
            schema_version=3,
            currency=orig.currency,
            metadata={"reason": reason},
            reverses_event_id=event_id,
            prev_hash=prev_h,
            event_hash=ev_h,
        )
        self._check_replay_invariants([*self.store.events, rev])
        self.store.append(rev)
        self._invalidate_if_needed(eff)
        if idempotency_key is not None:
            self.store.idempotency[idempotency_key] = (req_sig, rev)
        return rev

    def amend_event(
        self,
        event_id: str,
        new_postings: list[Posting],
        reason: str,
        effective_at: datetime | None = None,
        idempotency_key: str | None = None,
        allow_on_frozen: bool = False,
        adjusting_entry: bool = False,
    ) -> tuple[LedgerEvent, LedgerEvent]:
        eff = effective_at or datetime.now(UTC)
        self._check_period(eff, adjusting_entry=adjusting_entry)
        self._validate_postings(new_postings, allow_on_frozen=allow_on_frozen)
        rev = self.reverse_event(
            event_id,
            reason,
            effective_at=eff,
            idempotency_key=idempotency_key,
            allow_on_frozen=allow_on_frozen,
            adjusting_entry=adjusting_entry,
        )
        self._seq += 1
        amd_id = f"amd-{event_id}-{self._seq}"
        ptup = tuple(new_postings)
        prev_h, ev_h = self._next_hash_pair(amd_id, self._seq, eff, ptup)
        amend = LedgerEvent(
            event_id=amd_id,
            sequence_id=self._seq,
            effective_at=eff,
            postings=ptup,
            schema_version=3,
            metadata={"reason": reason},
            amends_event_id=event_id,
            prev_hash=prev_h,
            event_hash=ev_h,
        )
        self._check_replay_invariants([*self.store.events, amend])
        self.store.append(amend)
        self._invalidate_if_needed(eff)
        return rev, amend

    def replay_balances_by_currency(self, as_of: datetime | None = None) -> dict[str, dict[str, Decimal]]:
        bals: dict[str, dict[str, Decimal]] = defaultdict(dict)
        ordered = sorted(self.store.events, key=lambda e: (e.effective_at, e.sequence_id))
        for ev in ordered:
            if as_of is not None and ev.effective_at > as_of:
                continue
            for p in ev.postings:
                acct = self.accounts.get(p.account_id)
                cur_map = bals[p.account_id]
                cur_map[p.currency] = cur_map.get(p.currency, Decimal("0")) + signed_delta(acct.kind, p)
        return {k: dict(v) for k, v in bals.items()}

    def replay_balances(self, as_of: datetime | None = None) -> dict[str, Decimal]:
        by_cur = self.replay_balances_by_currency(as_of=as_of)
        return {aid: sum(cmap.values(), Decimal("0")) for aid, cmap in by_cur.items()}

    def trial_balance(self, as_of: datetime | None = None) -> dict[str, tuple[Decimal, Decimal]]:
        debits: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        credits: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        ordered = sorted(self.store.events, key=lambda e: (e.effective_at, e.sequence_id))
        for ev in ordered:
            if as_of is not None and ev.effective_at > as_of:
                continue
            for p in ev.postings:
                if p.side == "debit":
                    debits[p.currency] += p.amount
                else:
                    credits[p.currency] += p.amount
        return {cur: (debits[cur], credits[cur]) for cur in sorted(set(debits) | set(credits))}
EOF

cat <<'EOF' > tests/test_golden_p2.py
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from ledger import Account, LedgerEngine, Posting
from ledger.snapshots import SnapshotStore


def test_golden_ledger_p2():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    eng.record_transaction("e1", [Posting("cash", "debit", Decimal("10")), Posting("rev", "credit", Decimal("10"))], effective_at=t0)
    eng.reverse_event("e1", "mistake", effective_at=t0)
    assert eng.replay_balances()["cash"] == Decimal("0")
    assert eng.verify_hash_chain() is True


def test_snapshot_invalidated_via_jsonl_entry(tmp_path):
    """Uygulama girişi (from_jsonl) snapshot dizinini kendisi kurar ve geçersizleştirme çalışır."""
    path = tmp_path / "ledger.jsonl"
    t0 = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    event = {
        "event_id": "e1",
        "sequence_id": 1,
        "effective_at": t0.isoformat(),
        "postings": [
            {"account_id": "cash", "side": "debit", "amount": "10", "currency": "USD"},
            {"account_id": "rev", "side": "credit", "amount": "10", "currency": "USD"},
        ],
    }
    path.write_text(json.dumps(event) + "\n", encoding="utf-8")

    eng = LedgerEngine.from_jsonl(
        path, accounts=[Account("cash", "asset"), Account("rev", "revenue")]
    )
    assert eng.snapshot_dir == tmp_path / "snapshots"

    eng.snapshot_now(effective_at=t0)
    assert sorted((tmp_path / "snapshots").glob("*.json")), "snapshot yazılmadı"

    late = t0 - timedelta(hours=1)  # geriye dönük olay: mevcut snapshot geçersizleşmeli
    eng.record_transaction(
        "e0",
        [Posting("cash", "debit", Decimal("1")), Posting("rev", "credit", Decimal("1"))],
        effective_at=late,
    )
    assert not sorted((tmp_path / "snapshots").glob("*.json")), "geçersiz snapshot silinmedi"


def test_invalidate_since_mixed_tz(tmp_path):
    """Naive/aware karışımı TypeError vermemeli; naive UTC kabul edilir."""
    store = SnapshotStore()
    aware = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    store.save_snapshot(tmp_path / "s1.json", 1, {"cash": Decimal("5")}, effective_at=aware)

    removed = store.invalidate_since(tmp_path, datetime(2026, 3, 1, 11, 0))  # naive
    assert len(removed) == 1
EOF
