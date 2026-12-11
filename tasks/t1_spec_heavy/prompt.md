# Task: Cross-Rule Pricing, Bundles, Coupons, Tax, Store Credit, FX & Partial Refund Engine

You are working on a pure-Python (`stdlib + pytest`) subscription and invoicing package under `src/billing/`.
Inspect the existing starter code and tests (`tests/test_starter.py`) first, then implement all requirements below without breaking existing public imports or starter test contracts.

## Requirements

1. **Multi-Currency `Decimal` Quantization (`src/billing/currency.py`)**
   - Support `USD` (2dp), `EUR` (2dp), `JPY` (0dp), and `KWD` (3dp). Unknown currency -> `UnsupportedCurrencyError(ValueError)`.
   - All monetary inputs (`unit_price`, coupon `value`, `min_subtotal`, `max_discount`, `shipping_fee`, `fx_rate`, `apply_store_credit`, `BundlePromo.discount_percent`) must be non-float (`float` raises `TypeError`).
   - Use `ROUND_HALF_EVEN` (banker's rounding) at every quantization step.

2. **Tiered Volume Discounts, Bundle Promos & Coupon Stacking (`src/billing/discounts.py`)**
   - **Volume Tiers** (per line): `1-9: 0%`, `10-49: 5%`, `50+: 12%`. `after_vol = gross - quantize(gross * tier_rate, currency)`.
   - **Bundle Promos (`BundlePromo(code, required_skus, discount_percent)`)**:
     - `BillingEngine(..., bundles: dict[str, BundlePromo] | None = None)` and `create_invoice(..., bundle_codes: list[str] = ())`.
     - Applied **after volume discount and before coupons**.
     - `bundle_sets = min(qty[sku] // req_qty for sku, req_qty in bundle.required_skus.items())` (0 if any SKU missing).
     - For each participating SKU, only the bundle-participating portion `(after_vol / qty) * (bundle_sets * req_qty)` receives `quantize(..., currency) * discount_percent` (quantized); recorded on `InvoiceLine.bundle_discount`.
   - **Coupon Rules**:
     - `Coupon` fields: `code`, `kind ("percent"|"fixed")`, `value`, `stackable`, `applicable_categories`, `excluded_skus`, `min_subtotal`, `max_discount`, `clawback_on_partial_refund`.
     - Conflict rules: non-stackable cannot combine (`CouponConflictError`); stackable allows at most 1 `percent` + 1 `fixed` (`CouponConflictError` otherwise).
     - Eligibility: `sku not in excluded_skus` and (`applicable_categories is None` or `category in applicable_categories`).
     - `min_subtotal` is checked against eligible post-volume/post-bundle subtotal (`0` discount if below).
     - Order: `percent` first (with optional `max_discount` cap allocated proportionally via largest-remainder minor-unit allocation), then `fixed` (also proportional largest-remainder allocation).

3. **Jurisdiction Tax Order, Tax-Inclusive Pricing & Shipping (`src/billing/tax.py`, `src/billing/invoice.py`)**
   - `Jurisdiction(code, rate, tax_order="post_discount"|"pre_discount", exempt_categories=set(), shipping_tax_exempt=False, tax_inclusive=False)`.
   - When `tax_inclusive=False`: `tax = 0` for exempt categories, else `quantize(base * rate, currency)` where `base` is `net` (`post_discount`) or `gross` (`pre_discount`).
   - When `tax_inclusive=True`: `after_disc = gross - discounts` already includes tax. If `category in exempt_categories`: `net = after_disc`, `tax = 0`. Otherwise `net = quantize(after_disc / (1 + rate), currency)` and `tax = after_disc - net` (`line.total_amount = net + tax`).
   - Shipping: `shipping_fee` (never discounted), `shipping_tax = 0` if `shipping_tax_exempt` else `quantize(shipping_fee * rate, currency)`.

4. **Store Credit, FX Display Currency, Partial Refund & Coupon Clawback (`src/billing/invoice.py`, `src/billing/ledger.py`)**
   - `create_invoice(..., shipping_fee=Decimal("0"), display_currency=None, fx_rate=None, bundle_codes=(), apply_store_credit=Decimal("0"))`:
     - `credit_applied = min(quantize(apply_store_credit, currency), total_amount)` and `amount_due = total_amount - credit_applied`.
     - Ledger `"charge"` records `amount_due` (the cash amount collected; if `amount_due == 0`, charge `0`).
     - If `display_currency` is set, `display_total = quantize(total_amount * fx_rate, display_currency)`.
   - `refund_invoice(invoice_id, refund_lines, idempotency_key=None) -> RefundRecord`:
     - Prorate `net_refund` and `tax_refund` with `ROUND_HALF_EVEN` and last-unit remainder guarantee.
     - Shipping (`shipping_refund`, `shipping_tax_refund`) is refunded **only on the final refund** that brings all lines' remaining quantities to `0`.
     - **Coupon Clawback**: If a coupon on the invoice had `clawback_on_partial_refund=True` and `min_subtotal is not None`, and after this refund the remaining eligible post-volume/post-bundle subtotal drops strictly below `min_subtotal` (and `> 0` or even `== 0`? Only if `clawback` hasn't been applied yet for that coupon on this invoice — wait: apply clawback **once** when remaining eligible subtotal `< min_subtotal` AND remaining quantity `> 0` OR on partial refund; specifically, deduct `prior_coupon_discount_for_that_coupon` from `total_refund` clamped at `>= 0`, recording `coupon_clawback` on `RefundRecord`).
     - **Cash vs. Store Credit Refund Split**: Refund `cash_refund` up to remaining cash collected (`amount_due - prior_cash_refunded`), then allocate any remaining refund to `credit_refund` (`cash_refund + credit_refund == total_refund`). Ledger `"refund"` records `cash_refund`.
     - **FX Display Refund**: `quantize(total_refund * fx_rate, display_currency)` with final-refund remainder guarantee (when no clawback reduced total).

5. **Idempotency (`src/billing/store.py`, `src/billing/invoice.py`)**
   - Same `idempotency_key` + same payload returns cached `Invoice`/`RefundRecord`; different payload raises `IdempotencyConflictError`.

## Verification
Run `pytest -q` to verify all starter and new tests pass.
