"""Mandatory hedge-market validation (one JC leg vs one Crown bet; football and basketball).

Both sides are translated into their EXACT winning outcome sets over every possible
final goal margin of the match, then compared:

* JC selection    -> set of margins on which the JC leg WINS
* Crown hedge     -> settlement on every margin (existing settlement rules, unchanged)
* A hedge is valid only if, on EVERY margin, the Crown bet is a FULL WIN where the JC
  leg loses and a FULL LOSS where the JC leg wins (no push, no half result, no overlap).

Orientation comes only from the two team names exactly as the JC ticket lists them
(team1, team2). Every Crown quote must name the team it is on and carry the handicap sign
exactly as quoted FOR THAT TEAM. Nothing is inferred from team names' meaning, favourite
status, listing order on the Crown screen, or the words "home"/"away".
If no quote satisfies the rule, the result is NO VALID HEDGE and no stake may be computed.

Supported range: every handicap line (Crown quote and JC 让球 line) must lie within
+/-MAX_LINE goals. Lines outside it are rejected BEFORE any outcome enumeration, so the work
is bounded (at most 2 * (MAX_LINE + 4) + 1 margins) whatever value is submitted. Within the
range the comparison is exact: every integer margin up to |line| + 3 goals past each side's
largest line is settled with the unchanged settlement rules.

Basketball (sport="basketball"): there is no draw (overtime decides), so the outcome variable is
a NON-ZERO margin for winner/spread markets, or the TOTAL POINTS for totals markets. JC basketball
spread and total lines must be half-points (x.5, so a JC ticket can never push). Supported ranges:
spread +/-BB_SPREAD_MAX points, totals BB_TOTAL_MIN..BB_TOTAL_MAX. A JC result market can only be
hedged by a Crown result market, and a JC total only by a Crown total (different outcome
variables are rejected as NO VALID HEDGE).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal, Optional

from .settlement import HALF_LOSS, HALF_WIN, LOSS, PUSH, WIN, Settlement, settle_handicap, settle_over, settle_under

Pick = Literal["team1", "draw", "team2", "over", "under"]
Sport = Literal["football", "basketball"]
MAX_LINE = Decimal(10)  # goals; far beyond any real football handicap
BB_SPREAD_MAX = Decimal(60)   # points
BB_TOTAL_MIN, BB_TOTAL_MAX = Decimal(50), Decimal(400)
JC_BB_SPREAD = re.compile(r"^[+-][0-9]{1,2}\.5$")        # JC basketball spread: signed half point
JC_BB_TOTAL = re.compile(r"^\+?[0-9]{2,3}\.5$")           # JC basketball total: half point
TOTAL_LINE = re.compile(r"^\+?[0-9]{1,3}(\.(0|00|25|5|50|75))?$")  # Crown total line
JC_LINE = re.compile(r"^(?:[+-][0-9]{1,12}|0)$")  # signed whole number, bounded length
SIGNED_LINE = re.compile(r"^[+-]\d+(\.(0|00|25|5|50|75))?$|^0(\.0+)?$")


def shown(raw) -> str:
    """Submitted text as echoed in error messages (bounded length)."""
    s = str(raw)
    return s if len(s) <= 24 else s[:20] + "..."


class HedgeSpecError(ValueError):
    """The quote/selection is incomplete or ambiguous (e.g. unsigned line, unknown team)."""


@dataclass(frozen=True)
class Match:
    team1: str  # exactly as the JC data lists them; margin = score(team1) - score(team2)
    team2: str
    sport: Sport = "football"

    def __post_init__(self):
        if self.sport not in ("football", "basketball"):
            raise HedgeSpecError(f"unsupported sport '{shown(self.sport)}'")
        a, b = _norm(self.team1), _norm(self.team2)
        if not a or not b:
            raise HedgeSpecError("both team names are required (as listed on the JC ticket)")
        if a == b:
            raise HedgeSpecError("the two team names must differ")

    def side_of(self, team: Optional[str], what: str) -> int:
        """+1 for team1, -1 for team2. Exact (whitespace/case-insensitive) name match only."""
        t = _norm(team or "")
        if not t:
            raise HedgeSpecError(f"{what}: state which team the Crown bet is on")
        if t == _norm(self.team1):
            return 1
        if t == _norm(self.team2):
            return -1
        raise HedgeSpecError(f"{what}: team '{shown(team)}' is not one of this match's teams "
                             f"('{self.team1}' / '{self.team2}')")

    def describe(self, m: int, bound: int) -> str:
        if m == 0:
            return "draw"
        who = self.team1 if m > 0 else self.team2
        n = abs(m)
        more = " or more" if n == bound else ""
        return f"{who} wins by {n}{more}"

    @staticmethod
    def describe_total(t: int, lo: int, hi: int) -> str:
        if t == lo and lo > 0:
            return f"total {t} points or fewer"
        if t == hi:
            return f"total {t} points or more"
        return f"total {t} points"


@dataclass(frozen=True)
class JcSelection:
    pick: Pick                     # result picked on the JC ticket (over/under for totals)
    market: Literal["1x2", "handicap", "total"] = "1x2"
    line: Optional[str] = None     # JC line: 让球 on team1 (football whole number / basketball x.5) or total

    def jc_line(self) -> int:
        if self.market == "1x2":
            return 0
        raw = str(self.line or "").strip()
        # Plain ASCII digits only (no exponent, underscore, Unicode digit, inf/NaN), checked as
        # TEXT, and the +/-MAX_LINE range checked on the Decimal BEFORE int(): no submitted value
        # can make validation do work proportional to its magnitude.
        if not JC_LINE.match(raw):
            raise HedgeSpecError("JC handicap line must be a signed whole number such as -1 or +1")
        v = Decimal(raw)
        if not v.is_finite() or v.copy_abs() > MAX_LINE:
            raise HedgeSpecError(f"JC handicap line {shown(raw)} is outside the supported range "
                                 f"(-{MAX_LINE} to +{MAX_LINE} goals)")
        return int(v)

    def wins(self, margin: int) -> bool:
        adj = margin + self.jc_line()
        return {"team1": adj > 0, "draw": adj == 0, "team2": adj < 0}[self.pick]

    # ---- sport-aware API (football keeps the exact behaviour above)
    def line_value(self, sport: str) -> Decimal:
        if sport == "football":
            if self.market == "total":
                raise HedgeSpecError("JC football totals are not supported")
            return Decimal(self.jc_line())
        raw = str(self.line or "").strip()
        if self.market == "1x2":
            return Decimal(0)
        if self.market == "handicap":
            if not JC_BB_SPREAD.match(raw):
                raise HedgeSpecError("JC basketball spread must be a signed half-point line such as -4.5 or +4.5")
            v = Decimal(raw)
            if v.copy_abs() > BB_SPREAD_MAX:
                raise HedgeSpecError(f"JC basketball spread {shown(raw)} is outside the supported range "
                                     f"(-{BB_SPREAD_MAX} to +{BB_SPREAD_MAX} points)")
            return v
        if not JC_BB_TOTAL.match(raw):
            raise HedgeSpecError("JC basketball total must be a half-point line such as 197.5")
        v = Decimal(raw)
        if not (BB_TOTAL_MIN <= v <= BB_TOTAL_MAX):
            raise HedgeSpecError(f"JC basketball total {shown(raw)} is outside the supported range "
                                 f"({BB_TOTAL_MIN} to {BB_TOTAL_MAX} points)")
        return v

    def wins_outcome(self, sport: str, outcome: int) -> bool:
        if self.market == "total":
            line = self.line_value(sport)
            if self.pick not in ("over", "under"):
                raise HedgeSpecError("JC total pick must be over or under")
            return outcome > line if self.pick == "over" else outcome < line
        if self.pick not in ("team1", "draw", "team2"):
            raise HedgeSpecError("JC result pick must be team 1, draw or team 2")
        if sport == "basketball" and self.pick == "draw":
            raise HedgeSpecError("basketball has no draw outcome")
        adj = outcome + self.line_value(sport)
        return {"team1": adj > 0, "draw": adj == 0, "team2": adj < 0}[self.pick]


@dataclass(frozen=True)
class CrownQuote:
    market: Literal["double_chance", "handicap", "moneyline", "total"]
    team: Optional[str] = None     # handicap / moneyline: the team the bet is ON; double chance: "<team> or draw"
    line: Optional[str] = None     # handicap: line AS QUOTED for that team, with its sign; total: the total line
    dc_kind: Optional[Literal["team_or_draw", "either_team"]] = None
    side: Optional[Literal["over", "under"]] = None  # totals only

    def settle(self, match: Match, margin: int, what: str) -> Settlement:
        if match.sport == "basketball" and self.market == "double_chance":
            raise HedgeSpecError(f"{what}: double chance does not exist in basketball (no draw)")
        if self.market == "total":
            if self.side not in ("over", "under"):
                raise HedgeSpecError(f"{what}: choose over or under for the Crown total")
            raw = (self.line or "").strip()
            if not TOTAL_LINE.match(raw):
                raise HedgeSpecError(f"{what}: total line '{shown(raw)}' must be a number such as 197.5")
            line = Decimal(raw)
            return settle_over(line, margin) if self.side == "over" else settle_under(line, margin)
        if self.market == "handicap":
            side = match.side_of(self.team, what)
            raw = (self.line or "").strip()
            if not raw:
                raise HedgeSpecError(f"{what}: enter the handicap line as quoted for {self.team}")
            if not SIGNED_LINE.match(raw):
                raise HedgeSpecError(f"{what}: handicap line '{shown(raw)}' must carry its quoted sign (e.g. +0.5 or -0.5)")
            return settle_handicap(Decimal(raw), side * margin)
        if self.market == "moneyline":
            # football 1X2 "win" on one team: wins only if that team wins; a draw loses
            side = match.side_of(self.team, what)
            return WIN if side * margin > 0 else LOSS
        if self.market == "double_chance":
            if self.dc_kind == "either_team":
                return WIN if margin != 0 else LOSS
            if self.dc_kind == "team_or_draw":
                side = match.side_of(self.team, what)
                return WIN if side * margin >= 0 else LOSS
            raise HedgeSpecError(f"{what}: double chance must be '<team> or draw' or 'either team (no draw)'")
        raise HedgeSpecError(f"{what}: unknown Crown market '{self.market}'")


@dataclass
class HedgeCheck:
    valid: bool
    jc_wins_on: list[str]
    hedge_must_win_on: list[str]
    hedge_wins_on: list[str]
    failures: list[str] = field(default_factory=list)
    verdict: str = ""

    def to_dict(self):
        return {"valid": self.valid, "verdict": self.verdict, "jc_wins_on": self.jc_wins_on,
                "hedge_must_win_on": self.hedge_must_win_on, "hedge_wins_on": self.hedge_wins_on,
                "failures": self.failures}


_STATUS = {WIN: "WINS", LOSS: "LOSES", PUSH: "PUSHES (stake refunded)",
           HALF_WIN: "HALF-WINS", HALF_LOSS: "HALF-LOSES"}


def _norm(s: str) -> str:
    return " ".join(s.split()).casefold()


def _check_supported_range(sel: JcSelection, quote: CrownQuote, what: str) -> None:
    """Reject out-of-range lines before enumerating outcomes (bounded work for any input)."""
    if abs(sel.jc_line()) > MAX_LINE:
        raise HedgeSpecError(f"JC handicap line {shown(sel.line)} is outside the supported range "
                             f"(-{MAX_LINE} to +{MAX_LINE} goals)")
    if quote.market == "handicap":
        raw = (quote.line or "").strip()
        if raw and SIGNED_LINE.match(raw) and Decimal(raw).copy_abs() > MAX_LINE:
            raise HedgeSpecError(f"{what}: handicap line {shown(raw)} is outside the supported range "
                                 f"(-{MAX_LINE} to +{MAX_LINE} goals)")


def _bound(sel: JcSelection, quote: CrownQuote) -> int:
    """Margin range to enumerate. Only pattern-valid, in-range lines are used, so the result is
    at most MAX_LINE + 4 whatever text was submitted (malformed lines are rejected later)."""
    lines = [min(abs(sel.jc_line()), int(MAX_LINE))]
    raw = (quote.line or "").strip()
    if raw and SIGNED_LINE.match(raw) and Decimal(raw).copy_abs() <= MAX_LINE:
        lines.append(int(Decimal(raw).copy_abs()) + 1)
    return max(lines) + 3


def _basketball_outcomes(match: Match, sel: JcSelection, quote: CrownQuote, what: str):
    """(outcome values, labeller) for a basketball leg, after range checks (bounded work)."""
    jc_total = sel.market == "total"
    cr_total = quote.market == "total"
    if jc_total != cr_total:
        raise HedgeSpecError(f"{what}: the Crown market measures a different outcome "
                             f"({'total points' if cr_total else 'the result'}) than the JC pick "
                             f"({'total points' if jc_total else 'the result'})")
    jl = sel.line_value("basketball")
    raw = (quote.line or "").strip()
    if cr_total:
        if raw and TOTAL_LINE.match(raw):
            cl = Decimal(raw)
            if not (BB_TOTAL_MIN <= cl <= BB_TOTAL_MAX):
                raise HedgeSpecError(f"{what}: total line {shown(raw)} is outside the supported range "
                                     f"({BB_TOTAL_MIN} to {BB_TOTAL_MAX} points)")
            lines = [jl, cl]
        else:
            lines = [jl]
        lo, hi = int(min(lines)) - 3, int(max(lines)) + 4
        return list(range(lo, hi + 1)), (lambda t: Match.describe_total(t, lo, hi))
    lines = [jl.copy_abs()]
    if quote.market == "handicap" and raw and SIGNED_LINE.match(raw):
        cl = Decimal(raw).copy_abs()
        if cl > BB_SPREAD_MAX:
            raise HedgeSpecError(f"{what}: spread {shown(raw)} is outside the supported range "
                                 f"(-{BB_SPREAD_MAX} to +{BB_SPREAD_MAX} points)")
        lines.append(cl)
    bound = int(max(lines)) + 4
    margins = [m for m in range(-bound, bound + 1) if m != 0]  # no draw in basketball
    return margins, (lambda m: match.describe(m, bound))


def check_hedge(match: Match, sel: JcSelection, quote: CrownQuote, mode: str = "against",
                what: str = "Crown hedge") -> HedgeCheck:
    """mode="against": the Crown bet must win exactly when the JC selection loses (hedge).
    mode="same": the Crown bet must win exactly when the JC selection wins (e.g. the leg-1
    part of a Crown parlay)."""
    if match.sport == "basketball":
        outcomes, label_of = _basketball_outcomes(match, sel, quote, what)
        return _compare(outcomes, label_of, lambda o: sel.wins_outcome("basketball", o),
                        lambda o: quote.settle(match, o, what), mode)
    if sel.market == "total" or quote.market == "total":
        raise HedgeSpecError(f"{what}: football totals are not supported")
    _check_supported_range(sel, quote, what)
    bound = _bound(sel, quote)
    margins = range(-bound, bound + 1)
    jc_wins, must_win, hedge_wins, failures = [], [], [], []
    for m in margins:
        label = match.describe(m, bound)
        jc_win = sel.wins(m)
        s = quote.settle(match, m, what)
        needed = (not jc_win) if mode == "against" else jc_win
        if jc_win:
            jc_wins.append(label)
        if needed:
            must_win.append(label)
        if s == WIN:
            hedge_wins.append(label)
        expected = WIN if needed else LOSS
        if s != expected:
            jc_txt = "the JC selection WINS" if jc_win else "the JC selection LOSES"
            failures.append(f"{label}: {jc_txt}, but the Crown bet {_STATUS.get(s, 'settles partially')} "
                            f"(must {'WIN' if needed else 'LOSE'} in full)")
    valid = not failures
    verdict = ("VALID HEDGE: the Crown bet wins exactly on the outcomes where the JC selection loses."
               if valid and mode == "against" else
               "VALID: the Crown bet wins exactly when the JC selection wins." if valid else
               "NO VALID HEDGE: the Crown bet's settlement does not match the required outcomes. "
               "No stake is calculated.")
    return HedgeCheck(valid, _compress(jc_wins), _compress(must_win), _compress(hedge_wins), failures, verdict)


def _compare(outcomes, label_of, jc_wins_fn, settle_fn, mode: str) -> HedgeCheck:
    jc_wins, must_win, hedge_wins, failures = [], [], [], []
    for o in outcomes:
        label = label_of(o)
        jc_win = jc_wins_fn(o)
        s = settle_fn(o)
        needed = (not jc_win) if mode == "against" else jc_win
        if jc_win:
            jc_wins.append(label)
        if needed:
            must_win.append(label)
        if s == WIN:
            hedge_wins.append(label)
        if s != (WIN if needed else LOSS):
            jc_txt = "the JC selection WINS" if jc_win else "the JC selection LOSES"
            failures.append(f"{label}: {jc_txt}, but the Crown bet {_STATUS.get(s, 'settles partially')} "
                            f"(must {'WIN' if needed else 'LOSE'} in full)")
    valid = not failures
    verdict = ("VALID HEDGE: the Crown bet wins exactly on the outcomes where the JC selection loses."
               if valid and mode == "against" else
               "VALID: the Crown bet wins exactly when the JC selection wins." if valid else
               "NO VALID HEDGE: the Crown bet's settlement does not match the required outcomes. "
               "No stake is calculated.")
    return HedgeCheck(valid, jc_wins, must_win, hedge_wins, failures, verdict)


def _compress(labels: list[str]) -> list[str]:
    return labels  # every outcome listed explicitly (no ranges hide a draw)
