"""Currency precision and banker's rounding helpers."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from billing.models import UnsupportedCurrencyError

CURRENCY_DECIMALS: dict[str, int] = {
    "USD": 2,
    "EUR": 2,
    "JPY": 0,
    "KWD": 3,
}


def ensure_decimal(value: Any) -> Decimal:
    """Convert non-float numeric input to Decimal; reject float with TypeError."""
    if isinstance(value, float):
        raise TypeError("float is not allowed for monetary values; use Decimal")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def quantize_amount(amount: Decimal, currency: str) -> Decimal:
    """Quantize a Decimal to the currency's minor unit using ROUND_HALF_EVEN."""
    if currency not in CURRENCY_DECIMALS:
        raise UnsupportedCurrencyError(f"Unsupported currency: {currency}")
    ensure_decimal(amount)
    decimals = CURRENCY_DECIMALS[currency]
    q = Decimal(1) if decimals == 0 else Decimal(f"1e-{decimals}")
    return amount.quantize(q, rounding=ROUND_HALF_EVEN)
