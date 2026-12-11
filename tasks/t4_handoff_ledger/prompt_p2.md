# Task (Session 2 — Context Reset: Reversals, Period Close, Hash Chain, Multi-Currency & Chained Schema Evolution)

You are continuing work on the double-entry event-sourced ledger under `src/ledger/` in a fresh session.
Inspect the current workspace implementation and tests first, then implement all Session 2 extensions below.

## Session 2 Requirements

1. **Immutable Reversal & Amendment Entries (`src/ledger/engine.py`, `src/ledger/models.py`)**
   - `LedgerEngine.reverse_event(event_id, reason, effective_at=None, idempotency_key=None, allow_on_frozen=False, adjusting_entry=False) -> LedgerEvent`:
     - Original event in `EventStore` remains completely immutable.
     - Reversing a reversal (`reverses_event_id is not None`) raises `ReversalOfReversalError(ValueError)`.
     - Reversing an already-reversed event raises `DoubleReversalError(ValueError)`.
     - Frozen account without `allow_on_frozen=True` raises `AccountFrozenError(ValueError)`.
   - `LedgerEngine.amend_event(event_id, new_postings, reason, effective_at=None, idempotency_key=None, allow_on_frozen=False, adjusting_entry=False) -> tuple[LedgerEvent, LedgerEvent]`.

2. **Multi-Currency Per-Transaction Balancing & Per-Currency Replay (`src/ledger/engine.py`)**
   - Within every transaction, postings must balance **independently per currency** (`sum(debits_c) == sum(credits_c)` for every currency `c`; otherwise `UnbalancedTransactionError`).
   - Add `LedgerEngine.replay_balances_by_currency(as_of=None) -> dict[str, dict[str, Decimal]]` returning `{account_id: {currency: balance}}` (keeping `replay_balances(as_of=None) -> dict[str, Decimal]` summing per-account across currencies or single-currency compat).
   - Add `LedgerEngine.trial_balance(as_of=None) -> dict[str, tuple[Decimal, Decimal]]` returning `{currency: (total_debits, total_credits)}` across all events up to `as_of`, where `total_debits == total_credits` for every currency.

3. **Out-of-Order / Late-Arriving Replay & Per-Currency Historical Overdraft Invariant**
   - Events are ordered deterministically by `(effective_at, sequence_id)`.
   - **Per-Currency Historical Intermediate Overdraft Invariant**: When recording any event at `t_eff`, replay the full ordered timeline `(effective_at, sequence_id)`. If any `"asset"` account with `allow_overdraft=False` has `balance[acct][currency] < 0` for **any currency** at **any intermediate step** `t >= t_eff` (even if final balance is `>= 0`), reject with `InsufficientFundsError(ValueError)` without appending.
   - Invalidate/rebuild any cached/saved snapshots with `effective_at >= t_eff`.

4. **Accounting Period Close (`src/ledger/engine.py`, `src/ledger/models.py`)**
   - `LedgerEngine.close_period(through: datetime)`:
     - Any `record_transaction` with `effective_at <= through` raises `PeriodClosedError(ValueError)`.
     - `reverse_event` and `amend_event` with `effective_at <= through` also raise `PeriodClosedError` **unless** `adjusting_entry=True` is passed.

5. **Cryptographic Event Hash Chain (`src/ledger/engine.py`, `src/ledger/models.py`)**
   - Every recorded event in `v3` computes `prev_hash` (the `event_hash` of the previous event in append order, or `"GENESIS"` for the first event) and `event_hash` (SHA-256 over `prev_hash`, `event_id`, `sequence_id`, `effective_at.isoformat()`, and canonical `postings`).
   - `LedgerEngine.verify_hash_chain() -> bool`: returns `True` iff the entire `store.events` append chain has intact `prev_hash` links and valid `event_hash` digests (detecting any tampering).

6. **Chained `v1 -> v2 -> v3` Upcasting & `v1/v2/v3` Snapshot Compatibility (`src/ledger/events.py`, `src/ledger/store.py`, `src/ledger/snapshots.py`)**
   - Pure `upcast_event(raw)` upgrades `v1 -> v2 -> v3` (`schema_version=3`, `correlation_id=None`, per-posting `currency`).
   - `EventStore.load_jsonl(path)` upcasts transparently; `SnapshotStore.load_snapshot(path)` loads `v1`, `v2`, `v3` snapshots.

## Verification
Run `pytest -q` to verify all Session 1 & Session 2 tests pass.
