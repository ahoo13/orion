"""Closed-form single-event helpers (used for quick display and as an
independent cross-check of the LP optimizer in tests)."""
from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from .money import ONE, D, Number


def equal_return_stakes(decimal_odds: Sequence[Number], total: Number) -> list[Decimal]:
    """Split ``total`` across mutually exclusive outcomes so every outcome returns
    the same gross amount: s_i = T * (1/o_i) / sum_j(1/o_j)."""
    inv = [ONE / D(o) for o in decimal_odds]
    s = sum(inv, D(0))
    return [D(total) * v / s for v in inv]


def equal_profit_with_rebate(decimal_odds: Sequence[Number], rate: Number, total: Number) -> Decimal:
    """Net profit of an equal-return split when the SAME rebate rate applies to
    every stake on win and loss: T/sum(1/o) - T + rate*T."""
    inv = sum((ONE / D(o) for o in decimal_odds), D(0))
    t = D(total)
    return t / inv - t + D(rate) * t


def hedge_stake_for_fixed_bet(back_stake: Number, back_odds: Number, lay_odds: Number) -> Decimal:
    """Two-outcome hedge that equalises gross return: h = S*o_back / o_hedge."""
    return D(back_stake) * D(back_odds) / D(lay_odds)
