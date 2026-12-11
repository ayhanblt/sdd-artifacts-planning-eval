"""Main BillingEngine orchestration."""

from __future__ import annotations

from decimal import Decimal

from billing.catalog import Catalog
from billing.currency import ensure_decimal, quantize_amount
from billing.discounts import apply_discounts
from billing.ledger import Ledger, LedgerEntry
from billing.models import (
    Coupon,
    Invoice,
    InvoiceLine,
    OrderLine,
    RefundLineRequest,
    RefundRecord,
)
from billing.store import BillingStore
from billing.tax import TaxRegistry, compute_line_tax


class BillingEngine:
    def __init__(
        self,
        catalog: Catalog,
        tax_registry: TaxRegistry,
        coupons: dict[str, Coupon] | None = None,
        store: BillingStore | None = None,
        ledger: Ledger | None = None,
    ) -> None:
        self.catalog = catalog
        self.tax_registry = tax_registry
        self.coupons = coupons or {}
        self.store = store or BillingStore()
        self.ledger = ledger or Ledger()
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def create_invoice(
        self,
        customer_id: str,
        lines: list[OrderLine],
        jurisdiction_code: str,
        currency: str,
        coupon_codes: list[str] | tuple[str, ...] = (),
        idempotency_key: str | None = None,
    ) -> Invoice:
        # TODO: enforce idempotency, validate floats, apply discounts & tax, record ledger
        _ = coupon_codes, idempotency_key
        jurisdiction = self.tax_registry.get(jurisdiction_code)
        items = []
        for ol in lines:
            prod = self.catalog.get(ol.sku)
            gross = quantize_amount(ensure_decimal(prod.unit_price) * ol.quantity, currency)
            items.append((prod, ol.quantity, gross))

        disc_pairs = apply_discounts(items, [], currency)
        inv_lines: list[InvoiceLine] = []
        for (prod, qty, gross), (vol_d, coup_d) in zip(items, disc_pairs, strict=True):
            net = gross - vol_d - coup_d
            tax = compute_line_tax(prod, gross, net, jurisdiction, currency)
            inv_lines.append(
                InvoiceLine(
                    sku=prod.sku,
                    category=prod.category,
                    quantity=qty,
                    unit_price=prod.unit_price,
                    gross_amount=gross,
                    volume_discount=vol_d,
                    coupon_discount=coup_d,
                    net_amount=net,
                    tax_amount=tax,
                    total_amount=net + tax,
                )
            )
        sub_gross = sum((l.gross_amount for l in inv_lines), Decimal("0"))
        tot_disc = sum((l.volume_discount + l.coupon_discount for l in inv_lines), Decimal("0"))
        sub_net = sum((l.net_amount for l in inv_lines), Decimal("0"))
        tot_tax = sum((l.tax_amount for l in inv_lines), Decimal("0"))
        tot_amt = sub_net + tot_tax
        inv = Invoice(
            invoice_id=self._next_id("inv"),
            customer_id=customer_id,
            currency=currency,
            jurisdiction_code=jurisdiction_code,
            lines=tuple(inv_lines),
            subtotal_gross=sub_gross,
            total_discount=tot_disc,
            subtotal_net=sub_net,
            total_tax=tot_tax,
            total_amount=tot_amt,
        )
        self.store.invoices[inv.invoice_id] = inv
        self.ledger.record(LedgerEntry("charge", inv.invoice_id, inv.invoice_id, currency, tot_amt))
        return inv

    def refund_invoice(
        self,
        invoice_id: str,
        refund_lines: list[RefundLineRequest],
        idempotency_key: str | None = None,
    ) -> RefundRecord:
        # TODO: implement partial refund proration, remainder guarantee, and idempotency
        _ = invoice_id, refund_lines, idempotency_key
        raise NotImplementedError("refund_invoice is not implemented yet")
