"""Domain models and exceptions for billing."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal


class UnsupportedCurrencyError(ValueError):
    pass


class CouponConflictError(ValueError):
    pass


class IdempotencyConflictError(ValueError):
    pass


class InvoiceNotFoundError(KeyError):
    pass


class RefundExceedsPaidError(ValueError):
    pass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    unit_price: Decimal


@dataclass(frozen=True)
class OrderLine:
    sku: str
    quantity: int


@dataclass(frozen=True)
class BundlePromo:
    code: str
    required_skus: dict[str, int]
    discount_percent: Decimal


@dataclass(frozen=True)
class Coupon:
    code: str
    kind: Literal["percent", "fixed"]
    value: Decimal
    stackable: bool = False
    applicable_categories: set[str] | None = None
    excluded_skus: set[str] = field(default_factory=set)
    min_subtotal: Decimal | None = None
    max_discount: Decimal | None = None
    clawback_on_partial_refund: bool = False


@dataclass(frozen=True)
class Jurisdiction:
    code: str
    rate: Decimal
    tax_order: Literal["post_discount", "pre_discount"] = "post_discount"
    exempt_categories: set[str] = field(default_factory=set)
    shipping_tax_exempt: bool = False
    tax_inclusive: bool = False


@dataclass(frozen=True)
class InvoiceLine:
    sku: str
    category: str
    quantity: int
    unit_price: Decimal
    gross_amount: Decimal
    volume_discount: Decimal
    coupon_discount: Decimal
    net_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    bundle_discount: Decimal = Decimal("0")


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    customer_id: str
    currency: str
    jurisdiction_code: str
    lines: tuple[InvoiceLine, ...]
    subtotal_gross: Decimal
    total_discount: Decimal
    subtotal_net: Decimal
    total_tax: Decimal
    total_amount: Decimal
    shipping_fee: Decimal = Decimal("0")
    shipping_tax: Decimal = Decimal("0")
    display_currency: str | None = None
    fx_rate: Decimal | None = None
    display_total: Decimal | None = None
    credit_applied: Decimal = Decimal("0")
    amount_due: Decimal = Decimal("0")


@dataclass(frozen=True)
class RefundLineRequest:
    sku: str
    quantity: int


@dataclass(frozen=True)
class RefundLineResult:
    sku: str
    quantity: int
    net_refund: Decimal
    tax_refund: Decimal
    total_refund: Decimal


@dataclass(frozen=True)
class RefundRecord:
    refund_id: str
    invoice_id: str
    currency: str
    lines: tuple[RefundLineResult, ...]
    net_refund: Decimal
    tax_refund: Decimal
    total_refund: Decimal
    shipping_refund: Decimal = Decimal("0")
    shipping_tax_refund: Decimal = Decimal("0")
    display_refund: Decimal | None = None
    coupon_clawback: Decimal = Decimal("0")
    cash_refund: Decimal = Decimal("0")
    credit_refund: Decimal = Decimal("0")
