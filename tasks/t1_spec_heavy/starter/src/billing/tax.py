"""Jurisdiction tax calculation."""

from __future__ import annotations

from decimal import Decimal

from billing.currency import quantize_amount
from billing.models import Jurisdiction, Product


class TaxRegistry:
    def __init__(self, jurisdictions: list[Jurisdiction] | None = None) -> None:
        self._items: dict[str, Jurisdiction] = {}
        for j in jurisdictions or []:
            self.add(j)

    def add(self, j: Jurisdiction) -> None:
        self._items[j.code] = j

    def get(self, code: str) -> Jurisdiction:
        if code not in self._items:
            raise KeyError(f"Unknown jurisdiction: {code}")
        return self._items[code]


def compute_line_tax(
    product: Product,
    gross_amount: Decimal,
    net_amount: Decimal,
    jurisdiction: Jurisdiction,
    currency: str,
) -> Decimal:
    # TODO: implement exempt_categories and pre_discount vs post_discount tax_order
    _ = product, gross_amount
    return quantize_amount(net_amount * jurisdiction.rate, currency)
