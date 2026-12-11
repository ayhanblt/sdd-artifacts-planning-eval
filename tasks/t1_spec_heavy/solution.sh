#!/usr/bin/env bash
set -euo pipefail

cat <<'EOF' > src/billing/discounts.py
"""Volume tier, bundle promo, and coupon discount calculation."""

from __future__ import annotations

from decimal import Decimal

from billing.currency import CURRENCY_DECIMALS, ensure_decimal, quantize_amount
from billing.models import BundlePromo, Coupon, CouponConflictError, Product


def volume_discount_rate(quantity: int) -> Decimal:
    if quantity >= 50:
        return Decimal("0.12")
    if quantity >= 10:
        return Decimal("0.05")
    return Decimal("0")


def _validate_coupons(coupons: list[Coupon]) -> tuple[Coupon | None, Coupon | None]:
    if not coupons:
        return None, None
    if len(coupons) > 2:
        raise CouponConflictError("At most 2 stackable coupons may be combined.")
    if len(coupons) > 1 and any(not c.stackable for c in coupons):
        raise CouponConflictError("Non-stackable coupon cannot be combined with other coupons.")
    pct_coupons = [c for c in coupons if c.kind == "percent"]
    fix_coupons = [c for c in coupons if c.kind == "fixed"]
    if len(pct_coupons) > 1 or len(fix_coupons) > 1:
        raise CouponConflictError("Cannot combine multiple coupons of the same kind.")
    return (pct_coupons[0] if pct_coupons else None, fix_coupons[0] if fix_coupons else None)


def _is_eligible(product: Product, coupon: Coupon) -> bool:
    if product.sku in coupon.excluded_skus:
        return False
    if coupon.applicable_categories is not None and product.category not in coupon.applicable_categories:
        return False
    return True


def _allocate_proportional(
    total_to_alloc: Decimal,
    eligible_amounts: list[tuple[int, Decimal]],
    currency: str,
) -> dict[int, Decimal]:
    elig_sum = sum((amt for _i, amt in eligible_amounts), Decimal("0"))
    out: dict[int, Decimal] = {i: Decimal("0") for i, _a in eligible_amounts}
    if elig_sum <= 0 or total_to_alloc <= 0:
        return out
    unit = Decimal(1) if CURRENCY_DECIMALS[currency] == 0 else Decimal(f"1e-{CURRENCY_DECIMALS[currency]}")
    raw_shares: list[tuple[int, Decimal, Decimal, Decimal]] = []
    for i, amt in eligible_amounts:
        exact = (total_to_alloc * amt) / elig_sum
        floored = min((exact // unit) * unit, amt)
        rem = exact - floored
        raw_shares.append((i, floored, rem, amt))
        out[i] = floored

    diff = total_to_alloc - sum(out.values(), Decimal("0"))
    by_rem = sorted(raw_shares, key=lambda x: (-x[2], x[0]))
    ptr = 0
    while diff >= unit and by_rem:
        i, _fl, _rem, cap = by_rem[ptr % len(by_rem)]
        if out[i] + unit <= cap:
            out[i] += unit
            diff -= unit
        ptr += 1
        if ptr > len(by_rem) * 4:
            break
    return out


def apply_all_discounts(
    items: list[tuple[Product, int, Decimal]],
    bundles: list[BundlePromo],
    coupons: list[Coupon],
    currency: str,
) -> list[tuple[Decimal, Decimal, Decimal]]:
    """Return list of (volume_discount, bundle_discount, coupon_discount) per line."""
    pct_coupon, fix_coupon = _validate_coupons(coupons)
    vol_discounts: list[Decimal] = []
    after_vol: list[Decimal] = []
    for _prod, qty, gross in items:
        vd = quantize_amount(gross * volume_discount_rate(qty), currency)
        vol_discounts.append(vd)
        after_vol.append(gross - vd)

    bundle_discounts = [Decimal("0") for _ in items]
    after_bundle = list(after_vol)
    qty_by_sku = {prod.sku: qty for prod, qty, _g in items}
    for b in bundles:
        if not b.required_skus or any(qty_by_sku.get(sku, 0) < req for sku, req in b.required_skus.items()):
            continue
        sets = min(qty_by_sku[sku] // req for sku, req in b.required_skus.items())
        rate = ensure_decimal(b.discount_percent)
        for i, (prod, qty, _g) in enumerate(items):
            if prod.sku in b.required_skus and qty > 0:
                part_qty = sets * b.required_skus[prod.sku]
                eligible_amt = (after_bundle[i] * part_qty) / qty
                bd = min(quantize_amount(eligible_amt * rate, currency), after_bundle[i])
                bundle_discounts[i] += bd
                after_bundle[i] -= bd

    coupon_discounts = [Decimal("0") for _ in items]
    post_pct = list(after_bundle)

    if pct_coupon is not None:
        elig_indices = [i for i, (prod, _q, _g) in enumerate(items) if _is_eligible(prod, pct_coupon) and after_bundle[i] > 0]
        elig_sub = sum((after_bundle[i] for i in elig_indices), Decimal("0"))
        min_sub = ensure_decimal(pct_coupon.min_subtotal) if pct_coupon.min_subtotal is not None else None
        if min_sub is None or elig_sub >= min_sub:
            rate = ensure_decimal(pct_coupon.value)
            raw_pct = {i: min(quantize_amount(after_bundle[i] * rate, currency), after_bundle[i]) for i in elig_indices}
            total_pct = sum(raw_pct.values(), Decimal("0"))
            max_disc = quantize_amount(ensure_decimal(pct_coupon.max_discount), currency) if pct_coupon.max_discount is not None else None
            if max_disc is not None and total_pct > max_disc:
                alloc = _allocate_proportional(max_disc, [(i, after_bundle[i]) for i in elig_indices], currency)
            else:
                alloc = raw_pct
            for i, cd in alloc.items():
                coupon_discounts[i] += cd
                post_pct[i] -= cd

    if fix_coupon is not None:
        fix_val = quantize_amount(ensure_decimal(fix_coupon.value), currency)
        elig_indices = [i for i, (prod, _q, _g) in enumerate(items) if _is_eligible(prod, fix_coupon) and post_pct[i] > 0]
        elig_sub = sum((after_bundle[i] for i in elig_indices), Decimal("0"))
        min_sub = ensure_decimal(fix_coupon.min_subtotal) if fix_coupon.min_subtotal is not None else None
        if (min_sub is None or elig_sub >= min_sub) and elig_indices and fix_val > 0:
            elig_post_sum = sum((post_pct[i] for i in elig_indices), Decimal("0"))
            total_fix = min(fix_val, elig_post_sum)
            alloc = _allocate_proportional(total_fix, [(i, post_pct[i]) for i in elig_indices], currency)
            for i, cd in alloc.items():
                coupon_discounts[i] += cd

    return list(zip(vol_discounts, bundle_discounts, coupon_discounts, strict=True))


def apply_discounts(
    items: list[tuple[Product, int, Decimal]],
    coupons: list[Coupon],
    currency: str,
) -> list[tuple[Decimal, Decimal]]:
    res = apply_all_discounts(items, [], coupons, currency)
    return [(v, c) for v, _b, c in res]
EOF

cat <<'EOF' > src/billing/tax.py
"""Jurisdiction tax calculation."""

from __future__ import annotations

from decimal import Decimal

from billing.currency import ensure_decimal, quantize_amount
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


def compute_line_net_and_tax(
    product: Product,
    gross_amount: Decimal,
    after_discount_amount: Decimal,
    jurisdiction: Jurisdiction,
    currency: str,
) -> tuple[Decimal, Decimal]:
    if jurisdiction.tax_inclusive:
        if product.category in jurisdiction.exempt_categories:
            return after_discount_amount, quantize_amount(Decimal("0"), currency)
        rate = ensure_decimal(jurisdiction.rate)
        net = quantize_amount(after_discount_amount / (Decimal("1") + rate), currency)
        tax = after_discount_amount - net
        return net, tax
    if product.category in jurisdiction.exempt_categories:
        return after_discount_amount, quantize_amount(Decimal("0"), currency)
    base = gross_amount if jurisdiction.tax_order == "pre_discount" else after_discount_amount
    return after_discount_amount, quantize_amount(base * ensure_decimal(jurisdiction.rate), currency)
EOF

cat <<'EOF' > src/billing/invoice.py
"""Main BillingEngine orchestration."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from billing.catalog import Catalog
from billing.currency import ensure_decimal, quantize_amount
from billing.discounts import _is_eligible, apply_all_discounts
from billing.ledger import Ledger, LedgerEntry
from billing.models import (
    BundlePromo,
    Coupon,
    IdempotencyConflictError,
    Invoice,
    InvoiceLine,
    InvoiceNotFoundError,
    OrderLine,
    RefundExceedsPaidError,
    RefundLineRequest,
    RefundLineResult,
    RefundRecord,
)
from billing.store import BillingStore
from billing.tax import TaxRegistry, compute_line_net_and_tax


def _payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


class BillingEngine:
    def __init__(
        self,
        catalog: Catalog,
        tax_registry: TaxRegistry,
        coupons: dict[str, Coupon] | None = None,
        store: BillingStore | None = None,
        ledger: Ledger | None = None,
        bundles: dict[str, BundlePromo] | None = None,
    ) -> None:
        self.catalog = catalog
        self.tax_registry = tax_registry
        self.coupons = coupons or {}
        self.bundles = bundles or {}
        self.store = store or BillingStore()
        self.ledger = ledger or Ledger()
        self._seq = 0
        self._invoice_coupons: dict[str, list[Coupon]] = {}
        self._clawed_back: dict[str, set[str]] = {}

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
        shipping_fee: Decimal = Decimal("0"),
        display_currency: str | None = None,
        fx_rate: Decimal | None = None,
        bundle_codes: list[str] | tuple[str, ...] = (),
        apply_store_credit: Decimal = Decimal("0"),
    ) -> Invoice:
        ship_dec = quantize_amount(ensure_decimal(shipping_fee), currency)
        cred_dec = quantize_amount(ensure_decimal(apply_store_credit), currency)
        fx_dec = ensure_decimal(fx_rate) if fx_rate is not None else None
        req_sig = _payload_hash(
            {
                "op": "create_invoice",
                "customer_id": customer_id,
                "lines": [{"sku": l.sku, "quantity": l.quantity} for l in lines],
                "jurisdiction_code": jurisdiction_code,
                "currency": currency,
                "coupon_codes": list(coupon_codes),
                "bundle_codes": list(bundle_codes),
                "shipping_fee": str(ship_dec),
                "apply_store_credit": str(cred_dec),
                "display_currency": display_currency,
                "fx_rate": str(fx_dec) if fx_dec is not None else None,
            }
        )
        if idempotency_key is not None and idempotency_key in self.store.idempotency:
            prev_sig, prev_val = self.store.idempotency[idempotency_key]
            if prev_sig != req_sig:
                raise IdempotencyConflictError(f"Idempotency key '{idempotency_key}' reused with different payload.")
            return prev_val

        jurisdiction = self.tax_registry.get(jurisdiction_code)
        coupon_objs = [self.coupons[c] for c in coupon_codes]
        bundle_objs = [self.bundles[b] for b in bundle_codes]
        items = []
        for ol in lines:
            prod = self.catalog.get(ol.sku)
            gross = quantize_amount(ensure_decimal(prod.unit_price) * ol.quantity, currency)
            items.append((prod, ol.quantity, gross))

        disc_triples = apply_all_discounts(items, bundle_objs, coupon_objs, currency)
        inv_lines: list[InvoiceLine] = []
        for (prod, qty, gross), (vol_d, bun_d, coup_d) in zip(items, disc_triples, strict=True):
            after_disc = gross - vol_d - bun_d - coup_d
            net, tax = compute_line_net_and_tax(prod, gross, after_disc, jurisdiction, currency)
            inv_lines.append(
                InvoiceLine(
                    sku=prod.sku,
                    category=prod.category,
                    quantity=qty,
                    unit_price=ensure_decimal(prod.unit_price),
                    gross_amount=gross,
                    volume_discount=vol_d,
                    bundle_discount=bun_d,
                    coupon_discount=coup_d,
                    net_amount=net,
                    tax_amount=tax,
                    total_amount=net + tax,
                )
            )
        sub_gross = sum((l.gross_amount for l in inv_lines), Decimal("0"))
        tot_disc = sum((l.volume_discount + l.bundle_discount + l.coupon_discount for l in inv_lines), Decimal("0"))
        sub_net = sum((l.net_amount for l in inv_lines), Decimal("0"))
        ship_tax = (
            quantize_amount(Decimal("0"), currency)
            if jurisdiction.shipping_tax_exempt
            else quantize_amount(ship_dec * ensure_decimal(jurisdiction.rate), currency)
        )
        tot_tax = sum((l.tax_amount for l in inv_lines), Decimal("0")) + ship_tax
        tot_amt = sub_net + tot_tax + ship_dec
        credit_applied = min(cred_dec, tot_amt)
        amount_due = tot_amt - credit_applied

        disp_tot: Decimal | None = None
        if display_currency is not None:
            if fx_dec is None or fx_dec <= 0:
                raise ValueError("fx_rate > 0 is required when display_currency is set")
            disp_tot = quantize_amount(tot_amt * fx_dec, display_currency)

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
            shipping_fee=ship_dec,
            shipping_tax=ship_tax,
            display_currency=display_currency,
            fx_rate=fx_dec,
            display_total=disp_tot,
            credit_applied=credit_applied,
            amount_due=amount_due,
        )
        self.store.invoices[inv.invoice_id] = inv
        self._invoice_coupons[inv.invoice_id] = coupon_objs
        self._clawed_back[inv.invoice_id] = set()
        self.ledger.record(LedgerEntry("charge", inv.invoice_id, inv.invoice_id, currency, amount_due))
        if idempotency_key is not None:
            self.store.idempotency[idempotency_key] = (req_sig, inv)
        return inv

    def refund_invoice(
        self,
        invoice_id: str,
        refund_lines: list[RefundLineRequest],
        idempotency_key: str | None = None,
    ) -> RefundRecord:
        req_sig = _payload_hash(
            {
                "op": "refund_invoice",
                "invoice_id": invoice_id,
                "refund_lines": [{"sku": r.sku, "quantity": r.quantity} for r in refund_lines],
            }
        )
        if idempotency_key is not None and idempotency_key in self.store.idempotency:
            prev_sig, prev_val = self.store.idempotency[idempotency_key]
            if prev_sig != req_sig:
                raise IdempotencyConflictError(f"Idempotency key '{idempotency_key}' reused with different payload.")
            return prev_val

        if invoice_id not in self.store.invoices:
            raise InvoiceNotFoundError(f"Unknown invoice: {invoice_id}")
        inv = self.store.invoices[invoice_id]
        line_by_sku = {l.sku: l for l in inv.lines}

        prev_refunds = self.store.refunds.get(invoice_id, [])
        refunded_qty: dict[str, int] = {l.sku: 0 for l in inv.lines}
        refunded_net: dict[str, Decimal] = {l.sku: Decimal("0") for l in inv.lines}
        refunded_tax: dict[str, Decimal] = {l.sku: Decimal("0") for l in inv.lines}
        prior_cash_ref = Decimal("0")
        for pr in prev_refunds:
            prior_cash_ref += pr.cash_refund
            for rl in pr.lines:
                refunded_qty[rl.sku] += rl.quantity
                refunded_net[rl.sku] += rl.net_refund
                refunded_tax[rl.sku] += rl.tax_refund

        res_lines: list[RefundLineResult] = []
        for req in refund_lines:
            if req.sku not in line_by_sku:
                raise RefundExceedsPaidError(f"SKU '{req.sku}' not on invoice '{invoice_id}'")
            orig = line_by_sku[req.sku]
            rem_qty = orig.quantity - refunded_qty[req.sku]
            if req.quantity <= 0 or req.quantity > rem_qty:
                raise RefundExceedsPaidError(
                    f"Cannot refund {req.quantity} of '{req.sku}'; remaining={rem_qty}"
                )
            rem_net = orig.net_amount - refunded_net[req.sku]
            rem_tax = orig.tax_amount - refunded_tax[req.sku]
            if req.quantity == rem_qty:
                net_ref = rem_net
                tax_ref = rem_tax
            else:
                net_ref = quantize_amount((orig.net_amount * req.quantity) / orig.quantity, inv.currency)
                tax_ref = quantize_amount((orig.tax_amount * req.quantity) / orig.quantity, inv.currency)
            res_lines.append(
                RefundLineResult(
                    sku=req.sku,
                    quantity=req.quantity,
                    net_refund=net_ref,
                    tax_refund=tax_ref,
                    total_refund=net_ref + tax_ref,
                )
            )
            refunded_qty[req.sku] += req.quantity
            refunded_net[req.sku] += net_ref
            refunded_tax[req.sku] += tax_ref

        all_zero_remaining = all(refunded_qty[l.sku] == l.quantity for l in inv.lines)
        ship_ref = inv.shipping_fee if all_zero_remaining else quantize_amount(Decimal("0"), inv.currency)
        ship_tax_ref = inv.shipping_tax if all_zero_remaining else quantize_amount(Decimal("0"), inv.currency)

        # Coupon clawback check
        clawback = quantize_amount(Decimal("0"), inv.currency)
        for c in self._invoice_coupons.get(invoice_id, []):
            if not c.clawback_on_partial_refund or c.min_subtotal is None or c.code in self._clawed_back.get(invoice_id, set()):
                continue
            rem_elig_sub = Decimal("0")
            coup_disc_sum = Decimal("0")
            for l in inv.lines:
                prod = self.catalog.get(l.sku)
                if _is_eligible(prod, c):
                    coup_disc_sum += l.coupon_discount
                    rem_q = l.quantity - refunded_qty[l.sku]
                    if rem_q > 0:
                        post_vb = l.gross_amount - l.volume_discount - l.bundle_discount
                        rem_elig_sub += quantize_amount((post_vb * rem_q) / l.quantity, inv.currency)
            if coup_disc_sum > 0 and rem_elig_sub < ensure_decimal(c.min_subtotal):
                clawback += coup_disc_sum
                self._clawed_back[invoice_id].add(c.code)

        tot_net = sum((r.net_refund for r in res_lines), Decimal("0"))
        tot_tax = sum((r.tax_refund for r in res_lines), Decimal("0")) + ship_tax_ref
        raw_tot_ref = tot_net + tot_tax + ship_ref
        actual_clawback = min(clawback, raw_tot_ref)
        tot_ref = max(quantize_amount(Decimal("0"), inv.currency), raw_tot_ref - actual_clawback)

        rem_cash_paid = max(quantize_amount(Decimal("0"), inv.currency), inv.amount_due - prior_cash_ref)
        cash_ref = min(tot_ref, rem_cash_paid)
        credit_ref = tot_ref - cash_ref

        disp_ref: Decimal | None = None
        if inv.display_currency is not None and inv.fx_rate is not None and inv.display_total is not None:
            if all_zero_remaining and actual_clawback == 0:
                prior_disp = sum((pr.display_refund or Decimal("0") for pr in prev_refunds), Decimal("0"))
                disp_ref = inv.display_total - prior_disp
            else:
                disp_ref = quantize_amount(tot_ref * inv.fx_rate, inv.display_currency)

        rec = RefundRecord(
            refund_id=self._next_id("ref"),
            invoice_id=invoice_id,
            currency=inv.currency,
            lines=tuple(res_lines),
            net_refund=tot_net,
            tax_refund=tot_tax,
            total_refund=tot_ref,
            shipping_refund=ship_ref,
            shipping_tax_refund=ship_tax_ref,
            display_refund=disp_ref,
            coupon_clawback=actual_clawback,
            cash_refund=cash_ref,
            credit_refund=credit_ref,
        )
        self.store.refunds.setdefault(invoice_id, []).append(rec)
        self.ledger.record(LedgerEntry("refund", invoice_id, rec.refund_id, inv.currency, cash_ref))
        if idempotency_key is not None:
            self.store.idempotency[idempotency_key] = (req_sig, rec)
        return rec
EOF

cat <<'EOF' > tests/test_golden_extra.py
from decimal import Decimal
from billing import BillingEngine, Jurisdiction, OrderLine, Product, RefundLineRequest
from billing.catalog import Catalog
from billing.tax import TaxRegistry


def test_golden_roundtrip():
    eng = BillingEngine(Catalog([Product("X", "X", "general", Decimal("10.00"))]), TaxRegistry([Jurisdiction("US", Decimal("0.10"))]))
    inv = eng.create_invoice("c", [OrderLine("X", 2)], "US", "USD", shipping_fee=Decimal("5.00"))
    ref = eng.refund_invoice(inv.invoice_id, [RefundLineRequest("X", 2)])
    assert ref.total_refund == inv.total_amount
EOF
