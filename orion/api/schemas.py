"""API schemas. Every number crosses the wire as a STRING to preserve Decimal precision."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class OddsIn(BaseModel):
    value: str
    format: Literal["decimal", "hk"] = "decimal"
    # Where the number came from. M3 OCR/import will set "ocr"/"import"; the UI
    # must have the user confirm those before calculation.
    source: Literal["manual", "ocr", "import"] = "manual"


class RebateIn(BaseModel):
    rate: str
    eligibility: Literal["all", "loss_only", "win_only", "none"] = "all"
    include_push: bool = False
    timing: Literal["upfront", "on_settlement"] = "on_settlement"


class SettingsIn(BaseModel):
    jc_rebate: RebateIn = RebateIn(rate="0.13", eligibility="all", timing="upfront")
    crown_rebate: RebateIn = RebateIn(rate="0.025", eligibility="all", timing="on_settlement")
    jc_rebate_confirmed: bool = False
    jc_budget: str = "3000"
    crown_budget: str = "5000"
    jc_increment: str = "2"
    crown_increment: str = "1"
    prefer_crown_ending_3: bool = True
    # JC official rounding / payout caps are NOT assumed. Defaults: none.
    jc_odds_rounding: Literal["none", "round2", "floor2"] = "none"
    jc_payout_cap: Optional[str] = None


class LegIn(BaseModel):
    match: str = ""
    selection: str = ""
    jc_odds: str  # decimal


class PlanRequest(BaseModel):
    legs: list[LegIn] = Field(min_length=2, max_length=2)
    jc_stake: str
    crown_against_leg1: OddsIn          # Crown odds on the outcome that beats JC leg 1
    crown_against_leg2: OddsIn          # current odds; used as PROJECTED odds for staging
    crown_leg1_win: Optional[OddsIn] = None  # enables Crown 2-leg parlay hedge (leg1 W x leg2 L)
    settings: SettingsIn = SettingsIn()


class RestageRequest(PlanRequest):
    h1_stake: str                       # Crown hedge 1 stake actually placed
    leg1_result: Literal["W", "L"]
    actual_crown_against_leg2: Optional[OddsIn] = None  # REQUIRED when leg1_result == "W"


class LedgerIn(BaseModel):
    date: str
    description: str = ""
    jc_total_stake: str
    jc_rebate: str
    jc_actual_payment: str
    crown_hedge_count: int
    crown_total_stake: str
    crown_rebate: str
    final_pnl: str
    note: str = ""
