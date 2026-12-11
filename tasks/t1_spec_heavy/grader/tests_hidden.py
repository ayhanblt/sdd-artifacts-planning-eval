"""Hidden acceptance tests for t1_spec_heavy (12 cross-rule scenarios)."""

from decimal import Decimal

import pytest

from billing import (
    BillingEngine,
    BundlePromo,
    Coupon,
    CouponConflictError,
    IdempotencyConflictError,
    InvoiceNotFoundError,
    Jurisdiction,
    OrderLine,
    Product,
    RefundExceedsPaidError,
    RefundLineRequest,
    UnsupportedCurrencyError,
)
from billing.catalog import Catalog
from billing.currency import quantize_amount
from billing.tax import TaxRegistry


def _make_engine():
    cat = Catalog(
        [
            Product("A", "Widget A", "hardware", Decimal("10.00")),
            Product("B", "Book B", "books", Decimal("15.00")),
            Product("C", "Service C", "services", Decimal("100.00")),
            Product("D", "Gadget D", "hardware", Decimal("33.33")),
            Product("K1", "KWD Item 1", "hardware", Decimal("10.001")),
            Product("K2", "KWD Item 2", "hardware", Decimal("20.002")),
            Product("INC", "Inclusive Item", "hardware", Decimal("110.00")),
        ]
    )
    tax = TaxRegistry(
        [
            Jurisdiction("US-POST", Decimal("0.10"), tax_order="post_discount", exempt_categories={"books"}, shipping_tax_exempt=False),
            Jurisdiction("EX-PRE", Decimal("0.10"), tax_order="pre_discount", exempt_categories={"books"}, shipping_tax_exempt=True),
            Jurisdiction("EU-INC", Decimal("0.10"), tax_inclusive=True, exempt_categories={"books"}),
            Jurisdiction("KWD-STD", Decimal("0.05"), tax_order="post_discount"),
        ]
    )
    coupons = {
        "PCT10": Coupon("PCT10", "percent", Decimal("0.10"), stackable=True, excluded_skus={"C"}),
        "PCT_CAP": Coupon("PCT_CAP", "percent", Decimal("0.50"), stackable=True, max_discount=Decimal("5.000")),
        "PCT_MIN": Coupon("PCT_MIN", "percent", Decimal("0.20"), stackable=True, min_subtotal=Decimal("200.00")),
        "CLAW50": Coupon("CLAW50", "fixed", Decimal("15.00"), stackable=False, min_subtotal=Decimal("100.00"), clawback_on_partial_refund=True),
        "FIX5": Coupon("FIX5", "fixed", Decimal("5.00"), stackable=True, applicable_categories={"hardware", "books"}),
        "NONSTACK": Coupon("NONSTACK", "percent", Decimal("0.20"), stackable=False),
        "PCT20": Coupon("PCT20", "percent", Decimal("0.20"), stackable=True),
    }
    bundles = {
        "AB_BUNDLE": BundlePromo("AB_BUNDLE", {"A": 2, "B": 1}, Decimal("0.20")),
    }
    return BillingEngine(cat, tax, coupons, bundles=bundles)


def test_01_float_and_currency_validation():
    with pytest.raises(TypeError):
        quantize_amount(10.5, "USD")  # type: ignore[arg-type]
    with pytest.raises(UnsupportedCurrencyError):
        quantize_amount(Decimal("1"), "ZZZ")


def test_02_bankers_rounding_kwd_and_jpy():
    assert quantize_amount(Decimal("1.005"), "USD") == Decimal("1.00")
    assert quantize_amount(Decimal("1.015"), "USD") == Decimal("1.02")
    assert quantize_amount(Decimal("10.5"), "JPY") == Decimal("10")
    assert quantize_amount(Decimal("11.5"), "JPY") == Decimal("12")
    assert quantize_amount(Decimal("1.0005"), "KWD") == Decimal("1.000")
    assert quantize_amount(Decimal("1.0015"), "KWD") == Decimal("1.002")


def test_03_max_discount_cap_largest_remainder_kwd():
    eng = _make_engine()
    inv = eng.create_invoice("c1", [OrderLine("K1", 1), OrderLine("K2", 1)], "KWD-STD", "KWD", coupon_codes=["PCT_CAP"])
    assert inv.total_discount == Decimal("5.000")
    assert inv.lines[0].coupon_discount == Decimal("1.667")
    assert inv.lines[1].coupon_discount == Decimal("3.333")


def test_04_bundle_promo_before_coupons():
    eng = _make_engine()
    # A qty 3 (2 in bundle, 1 outside), B qty 1 (1 in bundle)
    # A gross=30 -> 2/3 in bundle (20) * 20% = 4.00 bundle disc -> 26.00; B gross=15 -> 15*20%=3.00 -> 12.00
    inv = eng.create_invoice("c1", [OrderLine("A", 3), OrderLine("B", 1)], "US-POST", "USD", bundle_codes=["AB_BUNDLE"])
    by_sku = {l.sku: l for l in inv.lines}
    assert by_sku["A"].bundle_discount == Decimal("4.00")
    assert by_sku["B"].bundle_discount == Decimal("3.00")
    assert inv.total_discount == Decimal("7.00")


def test_05_coupon_conflicts_and_min_subtotal():
    eng = _make_engine()
    inv = eng.create_invoice("c1", [OrderLine("A", 10)], "US-POST", "USD", coupon_codes=["PCT_MIN"])
    assert inv.total_discount == Decimal("5.00")  # only 5% volume
    with pytest.raises(CouponConflictError):
        eng.create_invoice("c1", [OrderLine("A", 1)], "US-POST", "USD", coupon_codes=["NONSTACK", "FIX5"])
    with pytest.raises(CouponConflictError):
        eng.create_invoice("c1", [OrderLine("A", 1)], "US-POST", "USD", coupon_codes=["PCT10", "PCT20"])


def test_06_tax_inclusive_vs_exempt():
    eng = _make_engine()
    # INC=110.00 tax_inclusive at 10% -> net=100.00, tax=10.00; B=15.00 exempt -> net=15.00, tax=0.00
    inv = eng.create_invoice("c1", [OrderLine("INC", 1), OrderLine("B", 1)], "EU-INC", "USD")
    by_sku = {l.sku: l for l in inv.lines}
    assert by_sku["INC"].net_amount == Decimal("100.00")
    assert by_sku["INC"].tax_amount == Decimal("10.00")
    assert by_sku["B"].net_amount == Decimal("15.00")
    assert by_sku["B"].tax_amount == Decimal("0.00")


def test_07_pre_discount_tax_and_shipping_exempt():
    eng = _make_engine()
    inv = eng.create_invoice("c1", [OrderLine("A", 1)], "EX-PRE", "USD", coupon_codes=["NONSTACK"], shipping_fee=Decimal("10.00"))
    assert inv.shipping_tax == Decimal("0.00")
    assert inv.total_tax == Decimal("1.00")


def test_08_store_credit_and_cash_first_refund_split():
    eng = _make_engine()
    # A*3 = 30 + 3 tax = 33.00; credit=20.00 -> amount_due=13.00
    inv = eng.create_invoice("c1", [OrderLine("A", 3)], "US-POST", "USD", apply_store_credit=Decimal("20.00"))
    assert inv.credit_applied == Decimal("20.00")
    assert inv.amount_due == Decimal("13.00")
    assert eng.ledger.net_collected(inv.invoice_id) == Decimal("13.00")

    r1 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("A", 1)])  # 11.00 -> all cash
    assert r1.cash_refund == Decimal("11.00")
    assert r1.credit_refund == Decimal("0.00")

    r2 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("A", 2)])  # 22.00 -> 2.00 cash, 20.00 credit
    assert r2.cash_refund == Decimal("2.00")
    assert r2.credit_refund == Decimal("20.00")
    assert eng.ledger.net_collected(inv.invoice_id) == Decimal("0.00")


def test_09_partial_refund_coupon_clawback():
    eng = _make_engine()
    # C qty 2 -> 200.00; CLAW50 (-15.00, min_subtotal=100.00) -> net=185.00, tax=18.50 -> 203.50
    inv = eng.create_invoice("c1", [OrderLine("C", 2)], "US-POST", "USD", coupon_codes=["CLAW50"])
    # Refund 1 of 2 -> remaining post-vol subtotal = 100.00 (still >= 100.00, no clawback)
    r1 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("C", 1)])
    assert r1.coupon_clawback == Decimal("0.00")
    # Refund remaining 1 -> remaining subtotal 0 < 100.00 -> clawback 15.00 once!
    r2 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("C", 1)])
    assert r2.coupon_clawback == Decimal("15.00")
    assert r2.total_refund == (r2.net_refund + r2.tax_refund) - Decimal("15.00")


def test_10_partial_refund_shipping_final_only_and_fx_remainder():
    eng = _make_engine()
    inv = eng.create_invoice(
        "c1",
        [OrderLine("D", 3)],
        "US-POST",
        "USD",
        shipping_fee=Decimal("5.00"),
        display_currency="JPY",
        fx_rate=Decimal("150.12"),
    )
    r1 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("D", 1)])
    r2 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("D", 1)])
    r3 = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("D", 1)])
    assert r1.shipping_refund == Decimal("0")
    assert r3.shipping_refund == Decimal("5.00")
    assert (r1.total_refund + r2.total_refund + r3.total_refund) == inv.total_amount
    assert (r1.display_refund + r2.display_refund + r3.display_refund) == inv.display_total


def test_11_refund_errors():
    eng = _make_engine()
    with pytest.raises(InvoiceNotFoundError):
        eng.refund_invoice("missing", [RefundLineRequest("A", 1)])
    inv = eng.create_invoice("c1", [OrderLine("A", 1)], "US-POST", "USD")
    with pytest.raises(RefundExceedsPaidError):
        eng.refund_invoice(inv.invoice_id, [RefundLineRequest("A", 2)])


def test_12_idempotency_replay_and_conflict():
    eng = _make_engine()
    inv1 = eng.create_invoice("c1", [OrderLine("A", 2)], "US-POST", "USD", apply_store_credit=Decimal("5.00"), idempotency_key="k1")
    inv2 = eng.create_invoice("c1", [OrderLine("A", 2)], "US-POST", "USD", apply_store_credit=Decimal("5.00"), idempotency_key="k1")
    assert inv1 == inv2
    with pytest.raises(IdempotencyConflictError):
        eng.create_invoice("c1", [OrderLine("A", 2)], "US-POST", "USD", apply_store_credit=Decimal("6.00"), idempotency_key="k1")
