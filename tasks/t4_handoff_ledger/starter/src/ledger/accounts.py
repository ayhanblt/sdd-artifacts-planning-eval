"""Account registry and balance delta helpers."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from ledger.models import Account, Posting


def signed_delta(kind: str, posting: Posting) -> Decimal:
    is_debit_normal = kind in ("asset", "expense")
    if posting.side == "debit":
        return posting.amount if is_debit_normal else -posting.amount
    return -posting.amount if is_debit_normal else posting.amount


class AccountRegistry:
    def __init__(self, accounts: list[Account] | None = None) -> None:
        self.accounts: dict[str, Account] = {}
        for a in accounts or []:
            self.register(a)

    def register(self, account: Account) -> None:
        self.accounts[account.account_id] = account

    def get(self, account_id: str) -> Account:
        if account_id not in self.accounts:
            raise KeyError(f"Unknown account: {account_id}")
        return self.accounts[account_id]

    def set_frozen(self, account_id: str, frozen: bool) -> None:
        acct = self.get(account_id)
        self.accounts[account_id] = replace(acct, frozen=frozen)
