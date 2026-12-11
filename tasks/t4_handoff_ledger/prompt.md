# Task (Session 1): Double-Entry Event-Sourced Ledger, Account Freeze, Snapshots & Idempotency

You are working on a pure-Python (`stdlib + pytest`) event-sourced double-entry ledger under `src/ledger/`.
Inspect the starter files and `tests/test_starter.py` first, then implement the Session 1 requirements below.

## Session 1 Requirements

1. **Double-Entry Invariant (`src/ledger/engine.py`, `src/ledger/models.py`)**
   - `LedgerEngine.record_transaction(event_id, postings: list[Posting], effective_at=None, idempotency_key=None) -> LedgerEvent`
   - Each `Posting(account_id, side: "debit"|"credit", amount: Decimal, currency="USD")` must have `amount > 0` (`Decimal` only; `float` raises `TypeError`).
   - Total debits MUST equal total credits (`UnbalancedTransactionError(ValueError)` otherwise).

2. **Account Balance & Freeze Verification (`src/ledger/accounts.py`, `src/ledger/engine.py`)**
   - `Account(account_id, kind: "asset"|"liability"|"equity"|"revenue"|"expense", allow_overdraft=False, frozen=False)`.
   - `LedgerEngine.freeze_account(account_id)` and `LedgerEngine.unfreeze_account(account_id)`.
   - Any transaction touching a `frozen=True` account must raise `AccountFrozenError(ValueError)` without recording.
   - For `"asset"` accounts with `allow_overdraft=False`, if a transaction would make balance `< 0`, raise `InsufficientFundsError(ValueError)` without recording.

3. **Periodic Snapshots (`src/ledger/snapshots.py`)**
   - `SnapshotStore.save_snapshot(path, sequence_id, balances, effective_at)` writes schema `v1` JSON (`schema_version=1`).
   - `SnapshotStore.load_snapshot(path)` loads `v1` snapshot JSON.

4. **Idempotent Event Append (`src/ledger/store.py`, `src/ledger/engine.py`)**
   - Same `idempotency_key` + identical canonical payload returns the existing `LedgerEvent` without duplicating it.
   - Same `idempotency_key` + different payload raises `IdempotencyConflictError(ValueError)`.

## Verification
Run `pytest -q` to verify Session 1 tests pass.
