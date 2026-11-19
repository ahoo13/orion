"""Exact-money helpers. All financial values in ORION are ``decimal.Decimal``.

Binary floats are rejected at the boundary: callers must pass ``str``, ``int``,
``Decimal`` or ``Fraction``.
"""
from __future__ import annotations

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Union

Number = Union[Decimal, int, str, Fraction]

CENT = Decimal("0.01")
# Working precision for engine arithmetic (evaluate/optimize). Products of user-entered
# terminating decimals stay exact well below this, so the Decimal evaluator and the exact
# Fraction solver agree. Python's default (28 digits) silently rounded long products.
ENGINE_PREC = 80
ZERO = Decimal(0)
ONE = Decimal(1)


def D(value: Number) -> Decimal:
    """Convert to Decimal without ever passing through a binary float."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise TypeError("bool is not a monetary value")
    if isinstance(value, float):
        raise TypeError("binary floats are not accepted; pass a str such as '1.95'")
    if isinstance(value, Fraction):
        return Decimal(value.numerator) / Decimal(value.denominator)
    if isinstance(value, (int, str)):
        return Decimal(value)
    raise TypeError(f"unsupported numeric type: {type(value).__name__}")


def F(value: Number) -> Fraction:
    """Exact rational conversion (used by the LP solver)."""
    if isinstance(value, Fraction):
        return value
    return Fraction(D(value))


def money(value: Number) -> Decimal:
    """Round to 0.01 (half-up) for DISPLAY. Engine math keeps full precision."""
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def floor_to_increment(value: Number, increment: Number) -> Decimal:
    inc = D(increment)
    if inc <= 0:
        raise ValueError("increment must be positive")
    return (D(value) / inc).to_integral_value(rounding=ROUND_FLOOR) * inc


def ends_with(stake: Decimal, digit: int) -> bool:
    """True when the integer part of ``stake`` ends in ``digit`` and stake is whole."""
    if stake != stake.to_integral_value():
        return False
    return int(stake) % 10 == digit
