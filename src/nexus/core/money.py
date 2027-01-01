"""Decimal money helpers. Floats are rejected: binary rounding must never reach the ledger."""

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal, InvalidOperation

EUR_STEP = Decimal("0.01")


def to_decimal(value: Decimal | int | str) -> Decimal:
    if isinstance(value, bool | float):
        raise TypeError(f"refusing {type(value).__name__} for money: {value!r}")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"not a decimal number: {value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"non-finite decimal: {value!r}")
    return result


def canonical_decimal(value: Decimal | int | str) -> Decimal:
    """Same number, one representation: '51259.24000000' and '51259.24' both become 51259.24."""
    return Decimal(format(to_decimal(value).normalize(), "f"))


def quantize_down(value: Decimal, step: Decimal) -> Decimal:
    """Round towards zero to a multiple of step (exchange lot/tick size semantics)."""
    if step <= 0:
        raise ValueError(f"step must be positive: {step}")
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def round_eur(value: Decimal) -> Decimal:
    return value.quantize(EUR_STEP, rounding=ROUND_HALF_EVEN)
