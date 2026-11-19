"""Settlement rules.

A settlement is expressed as the portions of the stake that WIN, PUSH (refund)
and LOSE. They always sum to 1. This single representation covers plain
win/lose bets and every Asian-handicap / totals result:

    full win   = (1,   0,   0)
    half win   = (1/2, 1/2, 0)
    push       = (0,   1,   0)
    half loss  = (0,   1/2, 1/2)
    full loss  = (0,   0,   1)

Gross amount returned per unit stake at decimal odds ``o`` is
``win * o + push``.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .money import ONE, ZERO, D, Number

HALF = Decimal("0.5")


class Status(str, Enum):
    WIN = "win"
    HALF_WIN = "half_win"
    PUSH = "push"
    HALF_LOSS = "half_loss"
    LOSS = "loss"


@dataclass(frozen=True)
class Settlement:
    win: Decimal
    push: Decimal
    loss: Decimal

    def __post_init__(self) -> None:
        for v in (self.win, self.push, self.loss):
            if v < 0:
                raise ValueError("settlement portions must be non-negative")
        if self.win + self.push + self.loss != ONE:
            raise ValueError("settlement portions must sum to 1")

    def returned_per_unit(self, decimal_odds: Number) -> Decimal:
        return self.win * D(decimal_odds) + self.push

    @property
    def status(self) -> Status:
        if self.win == ONE:
            return Status.WIN
        if self.loss == ONE:
            return Status.LOSS
        if self.push == ONE:
            return Status.PUSH
        if self.win == HALF and self.push == HALF:
            return Status.HALF_WIN
        if self.loss == HALF and self.push == HALF:
            return Status.HALF_LOSS
        raise ValueError(f"non-standard settlement {self}")


WIN = Settlement(ONE, ZERO, ZERO)
HALF_WIN = Settlement(HALF, HALF, ZERO)
PUSH = Settlement(ZERO, ONE, ZERO)
HALF_LOSS = Settlement(ZERO, HALF, HALF)
LOSS = Settlement(ZERO, ZERO, ONE)


def binary(won: bool) -> Settlement:
    return WIN if won else LOSS


def split_line(line: Number) -> tuple[Decimal, ...]:
    """Split an Asian line into its component lines.

    Whole / half lines are single (e.g. -1, -0.5). Quarter lines are split into
    the two adjacent lines, half the stake on each: -0.25 -> (-0.5, 0),
    -0.75 -> (-1, -0.5), +1.25 -> (1, 1.5).
    """
    q = D(line)
    if (q * 4) != (q * 4).to_integral_value():
        raise ValueError(f"line {line} is not a multiple of 0.25")
    if (q * 2) == (q * 2).to_integral_value():
        return (q,)
    return (q - Decimal("0.25"), q + Decimal("0.25"))


def settle_handicap(line: Number, margin: Number) -> Settlement:
    """Settle a handicap bet.

    ``margin`` = points/goals scored by the selected side minus the opponent.
    ``line`` = handicap applied to the selected side (negative = giving).
    """
    parts = split_line(line)
    share = ONE / len(parts)
    win = push = loss = ZERO
    m = D(margin)
    for part in parts:
        adj = m + part
        if adj > 0:
            win += share
        elif adj == 0:
            push += share
        else:
            loss += share
    return Settlement(win, push, loss)


def settle_over(line: Number, total: Number) -> Settlement:
    """Over ``line`` (Asian totals, quarter lines supported)."""
    return settle_handicap(-D(line), D(total))


def settle_under(line: Number, total: Number) -> Settlement:
    return settle_handicap(D(line), -D(total))
