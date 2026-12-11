"""Volume tier and coupon discount calculation."""

from __future__ import annotations

from decimal import Decimal

from billing.models import Coupon, Product


def volume_discount_rate(quantity: int) -> Decimal:
    # TODO: implement tiered volume discount rates
    _ = quantity
    return Decimal("0")


def apply_discounts(
    items: list[tuple[Product, int, Decimal]],
    coupons: list[Coupon],
    currency: str,
) -> list[tuple[Decimal, Decimal]]:
    """Return list of (volume_discount, coupon_discount) per line item."""
    # TODO: implement volume discount + coupon precedence & proportional fixed allocation
    _ = coupons, currency
    return [(Decimal("0"), Decimal("0")) for _ in items]
