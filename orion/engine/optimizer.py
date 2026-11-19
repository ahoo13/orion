"""Budget-constrained stake optimizer.

Objective order (strict):
  1. maximise worst-case net profit (over every scenario),
  2. prefer stakes ending in the book's preferred digit -- only among candidates
     within ``ending_tolerance`` of the best worst case (default 0 = only exact ties),
  3. maximise mean scenario profit,
  4. minimise capital.

Step 1 is solved exactly on the continuous relaxation (``lp.maximin``); the
result is then discretised to each book's stake increment by exhaustive search
of a neighbourhood around the continuous optimum plus preferred-ending values.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from itertools import product
from typing import Mapping, Optional, Sequence

from .config import BookConfig
from .lp import maximin
from .money import ZERO, D, F, Number, ends_with, floor_to_increment
from .portfolio import Bet, Report, evaluate


@dataclass
class OptimizeResult:
    stakes: dict[str, Decimal]              # chosen (discrete) stakes for every bet
    continuous: dict[str, Decimal]          # LP optimum before discretisation
    continuous_min_profit: Decimal
    report: Report
    strict_best_min_profit: Decimal         # best discrete worst case ignoring ending preference
    notes: list[str] = field(default_factory=list)


def _ending_candidates(x: Decimal, inc: Decimal, digit: int, lo: Decimal, hi: Optional[Decimal]) -> list[Decimal]:
    out = []
    base = floor_to_increment(x, inc)
    # search downward and upward for the nearest values ending in ``digit``
    for direction in (-1, 1):
        v = base if direction == -1 else base + inc
        for _ in range(int(Decimal(20) / inc) + 1):
            if v < lo or (hi is not None and v > hi):
                break
            if ends_with(v, digit):
                out.append(v)
                break
            v += inc * direction
    return out


def optimize(
    bets: Sequence[Bet],
    scenarios: Sequence[str],
    books: Mapping[str, BookConfig],
    ending_tolerance: Number = 0,
    neighbourhood: int = 3,
) -> OptimizeResult:
    tol = D(ending_tolerance)
    var = [b for b in bets if b.stake is None]
    fixed = [b for b in bets if b.stake is not None]

    # constants per scenario from fixed bets, coefficients from variable bets
    const = [
        sum((F(b.stake) * F(b.net_per_unit(s, books[b.book])) for b in fixed), Fraction(0))
        for s in scenarios
    ]
    coef = [[F(b.net_per_unit(s, books[b.book])) for b in var] for s in scenarios]

    groups = []
    caps: dict[str, Decimal] = {}
    for name, cfg in books.items():
        idx = [j for j, b in enumerate(var) if b.book == name]
        if cfg.budget is None:
            continue
        used = sum((b.stake for b in fixed if b.book == name), ZERO)
        cap = cfg.budget - used
        if cap < 0:
            raise ValueError(f"fixed {name} stakes {used} exceed budget {cfg.budget}")
        caps[name] = cap
        if idx:
            groups.append((idx, F(cap)))
    lower = [F(b.min_stake) for b in var]
    upper = [F(b.max_stake) if b.max_stake is not None else None for b in var]

    lp = maximin(coef, const, groups, lower, upper)
    cont = {b.name: D(x) for b, x in zip(var, lp.x)}

    # ---- discretisation
    cand_lists: list[list[Decimal]] = []
    for b, x in zip(var, lp.x):
        cfg = books[b.book]
        inc = cfg.increment
        xd = D(x)
        base = floor_to_increment(xd, inc)
        hi = b.max_stake
        if cfg.budget is not None:
            hi = caps[b.book] if hi is None else min(hi, caps[b.book])
        vals = {base + i * inc for i in range(-neighbourhood, neighbourhood + 2)}
        if cfg.preferred_ending is not None:
            vals.update(_ending_candidates(xd, inc, cfg.preferred_ending, b.min_stake, hi))
        vals = {v for v in vals if v >= b.min_stake and (hi is None or v <= hi)}
        if not vals:
            vals = {b.min_stake}
        cand_lists.append(sorted(vals))

    fixed_const = [D(c) for c in const]
    dcoef = [[D(c) for c in row] for row in coef]
    scored = []
    for combo in product(*cand_lists) if var else [()]:
        ok = True
        for name, cap in caps.items():
            if sum((s for b, s in zip(var, combo) if b.book == name), ZERO) > cap:
                ok = False
                break
        if not ok:
            continue
        profits = [fc + sum((c * s for c, s in zip(row, combo)), ZERO) for fc, row in zip(fixed_const, dcoef)]
        endings = sum(
            1
            for b, s in zip(var, combo)
            if books[b.book].preferred_ending is not None and s > 0 and ends_with(s, books[b.book].preferred_ending)
        )
        scored.append((min(profits), endings, sum(profits), -sum(combo, ZERO), combo))
    if not scored:
        raise ValueError("no discrete stake combination satisfies the budgets")

    strict_best = max(s[0] for s in scored)
    eligible = [s for s in scored if s[0] >= strict_best - tol]
    chosen = max(eligible, key=lambda s: (s[1], s[0], s[2], s[3]))
    stakes = {b.name: s for b, s in zip(var, chosen[4])}
    stakes.update({b.name: b.stake for b in fixed})

    notes = []
    if chosen[0] < strict_best:
        notes.append(
            f"Preferred stake ending accepted at a cost of {strict_best - chosen[0]} in worst-case profit "
            f"(tolerance {tol})."
        )
    report = evaluate(bets, scenarios, books, stakes)
    return OptimizeResult(
        stakes=stakes,
        continuous=cont,
        continuous_min_profit=D(lp.z),
        report=report,
        strict_best_min_profit=strict_best,
        notes=notes,
    )
