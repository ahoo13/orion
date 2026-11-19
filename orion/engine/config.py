"""Configurable bookmaker parameters. Values below are the M0 defaults from the
ORION brief; every one of them is overridable per calculation.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Optional

from .money import D
from .odds import OddsFormat
from .rebate import Eligibility, RebatePolicy, Timing


@dataclass(frozen=True)
class BookConfig:
    name: str
    rebate: RebatePolicy
    budget: Optional[Decimal] = None        # None = unlimited (optimizer then needs max_stake)
    increment: Decimal = Decimal(1)         # stake granularity
    preferred_ending: Optional[int] = None  # last digit preference (secondary objective)
    odds_format: OddsFormat = OddsFormat.DECIMAL

    def with_(self, **kw) -> "BookConfig":
        return replace(self, **kw)


JC = "JC"
CROWN = "CROWN"

# JC: 13 % accumulator rebate. Eligibility/timing are NOT confirmed by the
# product owner -> confirmed=False so every report carries a warning.
DEFAULT_JC = BookConfig(
    name=JC,
    rebate=RebatePolicy(
        rate=D("0.13"),
        eligibility=Eligibility.ALL,
        include_push=False,
        timing=Timing.UPFRONT,
        confirmed=False,
        note="JC rebate eligibility/settlement conditions unconfirmed; assumed 13% of stake on win and loss.",
    ),
    budget=D(3000),
    increment=D(2),  # JC tickets are sold in CNY 2 units
    odds_format=OddsFormat.DECIMAL,
)

# Crown: 2.5 % of stake, on winning AND losing bets (confirmed in brief).
# Pushed stake does not qualify (assumption, documented in MATHEMATICS.md).
DEFAULT_CROWN = BookConfig(
    name=CROWN,
    rebate=RebatePolicy(
        rate=D("0.025"),
        eligibility=Eligibility.ALL,
        include_push=False,
        timing=Timing.ON_SETTLEMENT,
        confirmed=True,
    ),
    budget=D(5000),
    increment=D(1),
    preferred_ending=3,
    odds_format=OddsFormat.HK,
)


def default_books() -> dict[str, BookConfig]:
    return {JC: DEFAULT_JC, CROWN: DEFAULT_CROWN}
