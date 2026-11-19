"""API schemas. Every number crosses the wire as a STRING to preserve Decimal precision."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

# Crown hedge markets supported by this BINARY release. Each must settle as a full win
# or a full loss -- no push, half-win or half-loss. Asian handicap is accepted only on
# half-ball lines (x.5); whole and quarter lines are rejected.
CrownMarket = Literal["double_chance", "moneyline", "handicap"]


class OddsIn(BaseModel):
    value: str
    format: Literal["decimal", "hk"] = "decimal"
    # Where the number came from. M3 OCR/import will set "ocr"/"import"; the UI
    # must have the user confirm those before calculation.
    source: Literal["manual", "ocr", "import"] = "manual"
    # OCR/import values are refused by every calculation unless the user confirmed them.
    confirmed: bool = False
    # Required for every Crown quote (validated server-side).
    market: Optional[CrownMarket] = None
    line: Optional[str] = None  # handicap line AS QUOTED for `team`, with its sign, e.g. "+0.5"
    # Hedge validation (mandatory): which team the Crown bet is ON, named exactly as on the JC
    # ticket (handicap / moneyline / "<team> or draw"). Never inferred from home/away wording.
    team: Optional[str] = None
    dc_kind: Optional[Literal["team_or_draw", "either_team"]] = None  # double chance only


class RebateIn(BaseModel):
    rate: str
    eligibility: Literal["all", "loss_only", "win_only", "none"] = "all"
    include_push: bool = False
    timing: Literal["upfront", "on_settlement"] = "on_settlement"


class SettingsIn(BaseModel):
    jc_rebate: RebateIn = RebateIn(rate="0.13", eligibility="all", timing="upfront")
    crown_rebate: RebateIn = RebateIn(rate="0.025", eligibility="all", timing="on_settlement")
    jc_rebate_confirmed: bool = False
    # Crown 2-leg parlay hedges stay DISABLED until the Crown accumulator rebate
    # rules are confirmed by the product owner.
    crown_parlay_rules_confirmed: bool = False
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
    selection: str = ""  # free text, display only (never used to decide a hedge direction)
    jc_odds: str  # decimal
    # Hedge validation (mandatory): the two teams exactly as the JC ticket lists them and the
    # exact JC pick. margin = goals(team1) - goals(team2).
    team1: str = ""
    team2: str = ""
    jc_market: Literal["1x2", "handicap"] = "1x2"
    jc_line: Optional[str] = None  # JC 让球 line applied to team1 (signed whole number), handicap only
    jc_pick: Optional[Literal["team1", "draw", "team2"]] = None
    odds_source: Literal["manual", "ocr", "import"] = "manual"
    odds_confirmed: bool = False


class PlanRequest(BaseModel):
    legs: list[LegIn] = Field(min_length=2, max_length=2)
    jc_stake: str
    crown_against_leg1: OddsIn          # Crown odds on the outcome that beats JC leg 1
    crown_against_leg2: OddsIn          # current odds; used as PROJECTED odds for staging
    crown_leg1_win: Optional[OddsIn] = None  # Crown parlay hedge (leg1 W x leg2 L); needs confirmed rules
    settings: SettingsIn = SettingsIn()


class RestageRequest(PlanRequest):
    h1_stake: str                       # Crown hedge 1 stake actually placed
    leg1_result: Literal["W", "L"]
    actual_crown_against_leg2: Optional[OddsIn] = None  # REQUIRED when leg1_result == "W"


class CrownBetIn(BaseModel):
    """A Crown bet that was ACTUALLY placed, at the odds actually obtained."""
    kind: Literal["against_leg1", "against_leg2", "parlay"]
    stake: str
    odds: OddsIn                         # single: its odds; parlay: odds against leg 2
    parlay_leg1_win_odds: Optional[OddsIn] = None
    placed_after_leg1: bool = False


class SettleRequest(BaseModel):
    """Record an ACTUAL settled transaction. All figures are recomputed server-side."""
    date: str
    description: str = ""
    note: str = ""
    legs: list[LegIn] = Field(min_length=2, max_length=2)
    jc_stake: str
    crown_bets: list[CrownBetIn] = Field(default_factory=list, max_length=6)
    leg1_result: Literal["W", "L"]
    # "unsettled" = leg 2 not played/settled yet. Only valid when leg 1 LOST (early settlement).
    leg2_result: Literal["W", "L", "unsettled"]
    confirm_actual: bool = False
    settings: SettingsIn = SettingsIn()
    # Idempotency key from the client (one per confirmed preview). Re-sending the same id
    # returns the already-saved record instead of writing a duplicate.
    submission_id: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


class LedgerIn(BaseModel):
    """Manual ledger entry (typed by the user, stored as entry_type='manual')."""
    date: str
    description: str = ""
    jc_total_stake: str
    jc_rebate: str
    jc_actual_payment: str
    crown_hedge_count: int = Field(ge=0)
    crown_total_stake: str
    crown_rebate: str
    final_pnl: str
    note: str = ""


class HedgeCheckRequest(BaseModel):
    leg: LegIn
    quote: OddsIn
    mode: Literal["against", "same"] = "against"
