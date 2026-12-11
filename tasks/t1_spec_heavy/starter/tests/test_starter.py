"""Starter smoke tests for BillingEngine."""

from decimal import Decimal

import pytest

from billing import (
    BillingEngine,
    Jurisdiction,
    OrderLine,
    Product,
    UnsupportedCurrencyError,
)
from billing.catalog import Catalog
from billing.currency import quantize_amount
from billing.tax import TaxRegistry


def test_starter_simple_invoice():
    cat = Catalog([Product("SKU-1", "Widget", "general", Decimal("10.00"))])
    tax = TaxRegistry([Jurisdiction("US-CA", Decimal("0.10"))])
    engine = BillingEngine(cat, tax)
    inv = engine.create_invoice("cust-1", [OrderLine("SKU-1", 2)], "US-CA", "USD")
    assert inv.subtotal_net == Decimal("20.00")
    assert inv.total_tax == Decimal("2.00")
    assert inv.total_amount == Decimal("22.00")


def test_starter_unsupported_currency():
    with pytest.raises(UnsupportedCurrencyError):
        quantize_amount(Decimal("10.00"), "XYZ")
