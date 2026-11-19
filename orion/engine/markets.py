"""Market builders: turn human bet descriptions into scenario-level ``Bet`` objects."""
from __future__ import annotations

from decimal import Decimal
from typing import Callable, Iterable, Mapping, Optional, Sequence

from .config import BookConfig
from .money import ONE, D, Number
from .odds import OddsFormat, to_decimal_odds
from .portfolio import Bet, Outcome, ScenarioSpace
from .settlement import LOSS, PUSH, WIN, Settlement, binary, settle_handicap, settle_over, settle_under

# ---------------------------------------------------------------- outcome sets
FOOTBALL_1X2 = ("H", "D", "A")
TWO_WAY = ("H", "A")
WIN_LOSE = ("W", "L")  # used for accumulator legs: did the JC leg win?


def margin_outcomes(lines: Iterable[Number], pad: int = 3) -> dict[str, Decimal]:
    """Representative home-minus-away margins that exhaust every settlement case.

    Settlement of any handicap line is piecewise constant in the margin with
    breakpoints at integers near ``-line``. Every integer margin in
    [-(L+pad), L+pad] is enumerated; the two extremes stand for the open tails.
    """
    bound = max([abs(D(l)) for l in lines] + [D(0)])
    lim = int(bound.to_integral_value(rounding="ROUND_CEILING")) + pad
    out = {}
    for m in range(-lim, lim + 1):
        label = f"{m:+d}"
        if m == -lim:
            label = f"<={m:+d}"
        elif m == lim:
            label = f">={m:+d}"
        out[label] = D(m)
    return out


def total_outcomes(lines: Iterable[Number], pad: int = 2) -> dict[str, Decimal]:
    ls = [D(l) for l in lines]
    lo = max(0, int(min(ls)) - pad)
    hi = int(max(ls).to_integral_value(rounding="ROUND_CEILING")) + pad
    out = {}
    for t in range(lo, hi + 1):
        label = f"T={t}"
        if t == lo and lo > 0:
            label = f"T<={t}"
        elif t == hi:
            label = f"T>={t}"
        out[label] = D(t)
    return out


# ------------------------------------------------------------- settlement maps
def settle_1x2_from_margin(selection: str, margin: Decimal) -> Settlement:
    res = "H" if margin > 0 else ("A" if margin < 0 else "D")
    return binary(res == selection)


def handicap_map(side: str, home_line: Number, margins: Mapping[str, Decimal]) -> dict[str, Settlement]:
    """``home_line`` is the handicap quoted for the HOME side (e.g. -0.75).
    The away side receives the opposite line and the opposite margin."""
    hl = D(home_line)
    if side == "home":
        return {k: settle_handicap(hl, m) for k, m in margins.items()}
    if side == "away":
        return {k: settle_handicap(-hl, -m) for k, m in margins.items()}
    raise ValueError("side must be 'home' or 'away'")


def total_map(side: str, line: Number, totals: Mapping[str, Decimal]) -> dict[str, Settlement]:
    if side == "over":
        return {k: settle_over(line, t) for k, t in totals.items()}
    if side == "under":
        return {k: settle_under(line, t) for k, t in totals.items()}
    raise ValueError("side must be 'over' or 'under'")


def selection_map(outcomes: Sequence[str], winning: Iterable[str]) -> dict[str, Settlement]:
    w = set(winning)
    unknown = w - set(outcomes)
    if unknown:
        raise ValueError(f"unknown outcomes {unknown}")
    return {o: (WIN if o in w else LOSS) for o in outcomes}


# ---------------------------------------------------------------------- bets
def _odds(book: BookConfig, odds: Number, fmt: Optional[OddsFormat]) -> Decimal:
    return to_decimal_odds(odds, fmt or book.odds_format)


def single(
    name: str,
    book: BookConfig,
    odds: Number,
    space: ScenarioSpace,
    match: int,
    settle: Mapping[str, Settlement],
    stake: Optional[Number] = None,
    odds_format: Optional[OddsFormat] = None,
    placed_in: Optional[Iterable[str]] = None,
    max_stake: Optional[Number] = None,
) -> Bet:
    """A single bet on match ``match`` of ``space``; ``settle`` maps that match's
    outcome label -> Settlement."""
    o = _odds(book, odds, odds_format)
    outcomes = {}
    for label in space.labels():
        s = settle[ScenarioSpace.parts(label)[match]]
        outcomes[label] = Outcome(s.returned_per_unit(o), s)
    return Bet(
        name=name,
        book=book.name,
        odds=o,
        outcomes=outcomes,
        stake=None if stake is None else D(stake),
        placed_in=None if placed_in is None else frozenset(placed_in),
        max_stake=None if max_stake is None else D(max_stake),
    )


def accumulator(
    name: str,
    book: BookConfig,
    legs: Sequence[tuple[int, Number, Mapping[str, Settlement]]],
    space: ScenarioSpace,
    stake: Optional[Number] = None,
    odds_format: Optional[OddsFormat] = None,
    payout_rounding: Optional[Callable[[Decimal], Decimal]] = None,
) -> Bet:
    """Multi-leg accumulator. Each leg = (match index, odds, outcome->Settlement).

    Return per unit = product over legs of (win*odds + push). Pushed legs count
    at odds 1. For rebate purposes the ticket is a LOSS if anything is lost,
    a PUSH if every leg pushed, otherwise a WIN.
    ``payout_rounding`` (optional) applies a book-specific rounding to the
    combined odds (JC official rounding rules are NOT assumed).
    """
    leg_odds = [_odds(book, o, odds_format) for _, o, _ in legs]
    combined = ONE
    for o in leg_odds:
        combined *= o
    if payout_rounding:
        combined = payout_rounding(combined)
    outcomes = {}
    for label in space.labels():
        parts = ScenarioSpace.parts(label)
        ret = ONE
        all_push = True
        for (m, _, smap), o in zip(legs, leg_odds):
            s = smap[parts[m]]
            ret *= s.returned_per_unit(o)
            if s != PUSH:
                all_push = False
        if ret == 0:
            st = LOSS
        elif all_push:
            st = PUSH
        else:
            st = WIN
        if payout_rounding and st == WIN and all(smap[parts[m]] == WIN for m, _, smap in legs):
            ret = combined
        outcomes[label] = Outcome(ret, st)
    return Bet(
        name=name,
        book=book.name,
        odds=combined,
        outcomes=outcomes,
        stake=None if stake is None else D(stake),
        kind="accumulator",
    )
