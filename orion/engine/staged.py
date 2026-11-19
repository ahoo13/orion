"""Two-leg accumulator: immediate vs sequential (staged) hedging.

Scenario space: (leg1 W/L) x (leg2 W/L) -> "W|W", "W|L", "L|W", "L|L".
JC ticket wins only in "W|W". Hedge H1 pays when leg 1 fails, H2 when leg 2 fails.

* Immediate: H1 and H2 placed now at current odds (H2 runs in every scenario).
* Staged:    H1 placed now; H2 placed only if leg 1 won ("W|*"), sized on
             PROJECTED leg-2 hedge odds. After leg 1 settles, ``restage``
             recomputes H2 with the actual odds then available.

All three are solved by the same exact optimizer, so the comparison is like for
like (same budgets, increments, rebates).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from .config import BookConfig
from .markets import WIN_LOSE, accumulator, selection_map, single
from .money import D, Number
from .optimizer import OptimizeResult, optimize
from .portfolio import ScenarioSpace

SPACE = ScenarioSpace.of(WIN_LOSE, WIN_LOSE)
LEG_WINS = selection_map(WIN_LOSE, ["W"])
LEG_FAILS = selection_map(WIN_LOSE, ["L"])


@dataclass
class AccumulatorSpec:
    jc_book: str
    hedge_book: str
    stake: Number
    leg1_odds: Number          # JC decimal odds of leg 1
    leg2_odds: Number
    hedge1_odds: Number        # odds AGAINST leg 1 at the hedge book (book's own format)
    hedge2_odds: Number        # odds AGAINST leg 2 (current, or projected for staging)
    # Optional: hedge-book odds that leg 1 WINS. When given, the immediate plan
    # hedges leg 2 with a hedge-book parlay (leg1 W x leg2 L) instead of a single.
    # Without it, two independent singles cannot reduce the parlay's worst case
    # whenever both hedge odds <= 2(1-r) (MATHEMATICS.md section 6).
    hedge_leg1_win_odds: Optional[Number] = None


def _bets(spec: AccumulatorSpec, books: Mapping[str, BookConfig], staged: bool,
          h1_stake: Optional[Number] = None, h2_odds: Optional[Number] = None):
    jc, hb = books[spec.jc_book], books[spec.hedge_book]
    acc = accumulator("JC 2-leg", jc, [(0, spec.leg1_odds, LEG_WINS), (1, spec.leg2_odds, LEG_WINS)],
                      SPACE, stake=spec.stake)
    h1 = single("H1 vs leg1", hb, spec.hedge1_odds, SPACE, 0, LEG_FAILS, stake=h1_stake)
    if not staged and spec.hedge_leg1_win_odds is not None:
        h2p = accumulator("H2 parlay leg1W+leg2L", hb,
                          [(0, spec.hedge_leg1_win_odds, LEG_WINS), (1, spec.hedge2_odds, LEG_FAILS)], SPACE)
        return [acc, h1, h2p]
    placed = [l for l in SPACE.labels() if l.startswith("W")] if staged else None
    h2 = single("H2 vs leg2", hb, h2_odds if h2_odds is not None else spec.hedge2_odds,
                SPACE, 1, LEG_FAILS, placed_in=placed)
    return [acc, h1, h2]


def accumulator_only(spec: AccumulatorSpec, books: Mapping[str, BookConfig]):
    from .portfolio import evaluate
    jc = books[spec.jc_book]
    acc = accumulator("JC 2-leg", jc, [(0, spec.leg1_odds, LEG_WINS), (1, spec.leg2_odds, LEG_WINS)],
                      SPACE, stake=spec.stake)
    return evaluate([acc], SPACE.labels(), books)


def plan_immediate(spec: AccumulatorSpec, books: Mapping[str, BookConfig], **kw) -> OptimizeResult:
    res = optimize(_bets(spec, books, staged=False), SPACE.labels(), books, **kw)
    if spec.hedge_leg1_win_odds is None:
        res.notes.append(
            "Immediate plan uses two independent singles; when both hedge odds are <= 2(1-r) "
            "they cannot improve the parlay's worst case. Supply hedge_leg1_win_odds to allow "
            "a hedge-book parlay."
        )
    return res


def plan_staged(spec: AccumulatorSpec, books: Mapping[str, BookConfig], **kw) -> OptimizeResult:
    return optimize(_bets(spec, books, staged=True), SPACE.labels(), books, **kw)


def restage(spec: AccumulatorSpec, books: Mapping[str, BookConfig], h1_stake: Number,
            actual_hedge2_odds: Number, **kw) -> OptimizeResult:
    """Leg 1 has WON (H1 lost). Recompute H2 with actual odds on the remaining
    branch only ("W|W", "W|L"). H1's stake is sunk and included in P&L."""
    bets = _bets(spec, books, staged=True, h1_stake=D(h1_stake), h2_odds=actual_hedge2_odds)
    remaining = [l for l in SPACE.labels() if l.startswith("W")]
    return optimize(bets, remaining, books, **kw)


@dataclass
class Comparison:
    immediate: OptimizeResult
    staged: OptimizeResult
    staged_minus_immediate_worst_case: object

    def summary(self) -> str:
        i, s = self.immediate.report, self.staged.report
        return (
            f"Immediate: min {i.min_profit:.2f} max {i.max_profit:.2f} capital {i.total_invested:.2f}\n"
            f"Staged   : min {s.min_profit:.2f} max {s.max_profit:.2f} capital {s.total_invested:.2f} "
            f"(H2 at projected odds)\n"
            f"Staged - immediate worst case: {self.staged_minus_immediate_worst_case:.2f}"
        )


def compare(spec: AccumulatorSpec, books: Mapping[str, BookConfig], **kw) -> Comparison:
    im = plan_immediate(spec, books, **kw)
    st = plan_staged(spec, books, **kw)
    return Comparison(im, st, st.report.min_profit - im.report.min_profit)
