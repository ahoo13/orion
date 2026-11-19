"""Rebate (turnover commission) policy.

A rebate is ALWAYS a percentage of qualifying STAKE, never of winnings, and is
added exactly once to scenario net profit. "Actual cash cost" is a display
figure only and is never subtracted again in P&L.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from .money import ZERO, D, Number
from .settlement import Settlement


class Eligibility(str, Enum):
    ALL = "all"              # rebate on winning and losing stake
    LOSS_ONLY = "loss_only"  # rebate on losing stake only
    WIN_ONLY = "win_only"    # rebate on winning stake only
    NONE = "none"


class Timing(str, Enum):
    UPFRONT = "upfront"            # credited when the bet is placed
    ON_SETTLEMENT = "on_settlement"


@dataclass(frozen=True)
class RebatePolicy:
    rate: Decimal
    eligibility: Eligibility = Eligibility.ALL
    include_push: bool = False  # does refunded (pushed/void) stake qualify?
    timing: Timing = Timing.ON_SETTLEMENT
    confirmed: bool = True       # False => results carry an explicit warning
    note: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rate", D(self.rate))
        if not (ZERO <= self.rate < 1):
            raise ValueError("rebate rate must be in [0, 1)")

    def qualifying_fraction(self, s: Settlement) -> Decimal:
        frac = ZERO
        if self.eligibility in (Eligibility.ALL, Eligibility.WIN_ONLY):
            frac += s.win
        if self.eligibility in (Eligibility.ALL, Eligibility.LOSS_ONLY):
            frac += s.loss
        if self.include_push and self.eligibility != Eligibility.NONE:
            frac += s.push
        return frac

    def rebate(self, stake: Number, s: Settlement) -> Decimal:
        return D(stake) * self.rate * self.qualifying_fraction(s)

    def is_unconditional(self) -> bool:
        """Rebate on the whole stake regardless of result (pushes aside)."""
        return self.eligibility == Eligibility.ALL and self.rate > 0

    def upfront_amount(self, stake: Number) -> Decimal:
        """Rebate credited at placement, used ONLY for the cash-cost display line.

        P&L never uses this figure; it uses ``rebate()`` per scenario so the
        rebate is counted exactly once.
        """
        if self.timing == Timing.UPFRONT and self.is_unconditional():
            return D(stake) * self.rate
        return ZERO


NO_REBATE = RebatePolicy(rate=D(0), eligibility=Eligibility.NONE)
