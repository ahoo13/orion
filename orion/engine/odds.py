"""Odds formats and market-efficiency helpers."""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Iterable

from .money import ONE, D, Number


class OddsFormat(str, Enum):
    DECIMAL = "decimal"  # European odds, stake included (JC style, e.g. 1.95)
    HK = "hk"            # Hong Kong / net odds, stake excluded (Crown style, e.g. 0.95)


def to_decimal_odds(value: Number, fmt: OddsFormat = OddsFormat.DECIMAL) -> Decimal:
    v = D(value)
    if fmt == OddsFormat.HK:
        if v <= 0:
            raise ValueError("HK odds must be > 0")
        v = v + ONE
    elif fmt != OddsFormat.DECIMAL:
        raise ValueError(f"unknown odds format {fmt}")
    if v <= ONE:
        raise ValueError("decimal odds must be > 1")
    return v


def implied_probability(decimal_odds: Number) -> Decimal:
    return ONE / D(decimal_odds)


def book_sum(decimal_odds: Iterable[Number]) -> Decimal:
    """Sum of implied probabilities over a complete, mutually exclusive outcome set.

    < 1 means a pre-rebate arbitrage exists. Rebates are NOT included here; the
    portfolio evaluator is the source of truth for profitability.
    """
    return sum((implied_probability(o) for o in decimal_odds), D(0))
