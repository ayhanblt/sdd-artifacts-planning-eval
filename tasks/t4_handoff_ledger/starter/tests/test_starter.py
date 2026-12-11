"""Starter smoke tests for LedgerEngine."""

from decimal import Decimal

from ledger import Account, LedgerEngine, Posting


def test_starter_accounts():
    eng = LedgerEngine([Account("cash", "asset"), Account("rev", "revenue")])
    assert eng.accounts.get("cash").kind == "asset"
    assert Posting("cash", "debit", Decimal("10")).amount == Decimal("10")
