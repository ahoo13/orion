"""Budget-constrained stake optimizer (exact).

Objective order (strict, lexicographic, all on EXACT rational values):
  1. maximise worst-case net profit over every scenario,
  2. prefer stakes ending in the book's preferred digit -- only among solutions
     within ``ending_tolerance`` of the best worst case (default 0 = exact ties only);
     measured as the number of positive stakes that actually end in the digit,
  3. maximise the sum (equivalently the mean) of scenario profits,
  4. minimise capital.
Candidates from every preferred-ending lattice (and the plain grid) are compared on
the COMPLETE key (endings, worst case, total profit, -capital) among eligible ones.

Every stake is restricted to its book's increment grid (``k * increment``) and every
book budget is enforced. The integer problem is solved EXACTLY by branch-and-bound
over the LP relaxation (``lp.lp_max``, Fraction arithmetic); the old "round the
continuous optimum and search a neighbourhood" heuristic missed grid optima (see
tests/test_release_fixes.py) and is no longer used for decisions.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import combinations
from typing import Mapping, Optional, Sequence

from .config import BookConfig
from .lp import lp_max, maximin
from .money import ENGINE_PREC, ZERO, D, F, Number, ends_with
from .portfolio import Bet, Report, evaluate


class BudgetError(ValueError):
    """Fixed stakes / minimum stakes cannot fit inside a book budget."""


@dataclass
class OptimizeResult:
    stakes: dict[str, Decimal]              # chosen (grid) stakes for every bet
    continuous: dict[str, Decimal]          # LP relaxation optimum (information only)
    continuous_min_profit: Decimal
    report: Report
    strict_best_min_profit: Decimal         # best grid worst case ignoring ending preference
    notes: list[str] = field(default_factory=list)


@dataclass
class _Lattice:
    step: Fraction   # stake = step * k + offset, k integer
    offset: Fraction
    k_lo: int
    k_hi: int


def _floor(x: Fraction) -> int:
    return math.floor(x)


def _ceil(x: Fraction) -> int:
    return math.ceil(x)


def _bnb(base_rows, objective, n_int, lo, hi, floor_value=None, incumbent=None):
    """Exact integer B&B. Unknowns: n_int integer vars (bounds lo/hi) then any
    continuous vars. Returns (value, vertex) of the best solution with value
    >= floor_value, or None."""
    best_val = incumbent[0] if incumbent else None
    best_v = incumbent[1] if incumbent else None
    d = len(objective)
    stack = [(list(lo), list(hi))]
    while stack:
        l, h = stack.pop()
        if any(a > b for a, b in zip(l, h)):
            continue
        rows = list(base_rows)
        for j in range(n_int):
            e = [Fraction(0)] * d
            e[j] = Fraction(1)
            rows.append((tuple(e), Fraction(h[j])))
            e2 = [Fraction(0)] * d
            e2[j] = Fraction(-1)
            rows.append((tuple(e2), Fraction(-l[j])))
        r = lp_max(rows, objective)
        if r is None:
            continue
        val, v = r
        if floor_value is not None and val < floor_value:
            continue
        if best_v is not None and val <= best_val:
            continue
        j = next((i for i in range(n_int) if v[i].denominator != 1), None)
        if j is None:
            best_val, best_v = val, v
            continue
        f = _floor(v[j])
        h1 = list(h)
        h1[j] = f
        l2 = list(l)
        l2[j] = f + 1
        # explore the side nearer the LP solution last (popped first)
        if v[j] - f >= Fraction(1, 2):
            stack.append((l, h1))
            stack.append((l2, h))
        else:
            stack.append((l2, h))
            stack.append((l, h1))
    if best_v is None:
        return None
    return best_val, best_v


def _lattice(cfg: BookConfig, b: Bet, cap: Optional[Decimal], digit: Optional[int]) -> Optional[_Lattice]:
    inc = F(cfg.increment)
    hi = b.max_stake
    if cap is not None:
        hi = cap if hi is None else min(hi, cap)
    if hi is None:
        raise BudgetError(f"bet {b.name!r} is unbounded: give its book a budget or the bet a max_stake")
    hi_f, lo_f = F(hi), F(b.min_stake)
    if digit is None:
        step, offset = inc, Fraction(0)
    else:
        if inc.denominator != 1:
            return None
        step = Fraction(math.lcm(10, int(inc)))
        offset = next((Fraction(v) for v in range(digit, int(step) + digit + 1, 10)
                       if v % int(inc) == 0 and v > 0), None)
        if offset is None:
            return None
    k_lo = max(0, _ceil((lo_f - offset) / step))
    k_hi = _floor((hi_f - offset) / step)
    if k_hi < k_lo:
        return None
    return _Lattice(step, offset, k_lo, k_hi)


def optimize(*args, **kwargs) -> OptimizeResult:
    """Exact optimizer entry point; all Decimal work runs at ENGINE_PREC."""
    with localcontext() as ctx:
        ctx.prec = ENGINE_PREC
        return _optimize(*args, **kwargs)


def _optimize(
    bets: Sequence[Bet],
    scenarios: Sequence[str],
    books: Mapping[str, BookConfig],
    ending_tolerance: Number = 0,
    neighbourhood: int = 3,  # kept for API compatibility; no longer affects results
) -> OptimizeResult:
    tol = F(D(ending_tolerance))
    if tol < 0:
        raise ValueError("ending_tolerance must be >= 0")
    var = [b for b in bets if b.stake is None]
    fixed = [b for b in bets if b.stake is not None]
    n = len(var)

    const = [sum((F(b.stake) * F(b.net_per_unit(s, books[b.book])) for b in fixed), Fraction(0)) for s in scenarios]
    coef = [[F(b.net_per_unit(s, books[b.book])) for b in var] for s in scenarios]

    caps: dict[str, Decimal] = {}
    for name, cfg in books.items():
        if cfg.budget is None:
            continue
        used = sum((b.stake for b in fixed if b.book == name), ZERO)
        if used > cfg.budget:
            raise BudgetError(f"fixed {name} stakes {used} exceed the {name} budget {cfg.budget}")
        caps[name] = cfg.budget - used
    for b in var:
        if b.book in caps and b.min_stake > caps[b.book]:
            raise BudgetError(f"minimum stake of {b.name!r} exceeds the remaining {b.book} budget")

    # continuous relaxation (information + sanity)
    groups_c = [([j for j, b in enumerate(var) if b.book == name], F(cap))
                for name, cap in caps.items() if any(b.book == name for b in var)]
    lp = maximin(coef, const, groups_c, [F(b.min_stake) for b in var],
                 [F(b.max_stake) if b.max_stake is not None else None for b in var])
    cont = {b.name: D(x) for b, x in zip(var, lp.x)}

    def solve(lat: list[_Lattice], floor_value=None):
        """Lexicographic exact solve on a lattice. Returns (z, k) or None."""
        # profit_s = f'_s + sum c'_sj k_j
        fp = [c0 + sum(c[j] * lat[j].offset for j in range(n)) for c0, c in zip(const, coef)]
        cp = [[c[j] * lat[j].step for j in range(n)] for c in coef]
        grows = []
        for name, cap in caps.items():
            idx = [j for j, b in enumerate(var) if b.book == name]
            if not idx:
                continue
            a = [Fraction(0)] * n
            for j in idx:
                a[j] = lat[j].step
            grows.append((a, F(cap) - sum(lat[j].offset for j in idx)))
        lo = [l.k_lo for l in lat]
        hi = [l.k_hi for l in lat]
        if n == 0:
            return min(fp), sum(fp), Fraction(0), []
        # phase 1: max z
        rows1 = [(tuple(-x for x in c) + (Fraction(1),), f) for c, f in zip(cp, fp)]
        rows1 += [(tuple(a) + (Fraction(0),), cap) for a, cap in grows]
        obj1 = [Fraction(0)] * n + [Fraction(1)]
        # incumbent: zero hedge if it lies on the lattice (always true for base lattice)
        inc = None
        if all(l.k_lo == 0 and l.offset == 0 for l in lat):
            zero = [Fraction(0)] * n
            inc = (min(fp), zero + [min(fp)])
            if floor_value is not None and inc[0] < floor_value:
                inc = None
        r1 = _bnb(rows1, obj1, n, lo, hi, floor_value=floor_value, incumbent=inc)
        if r1 is None:
            return None
        z = r1[0]
        # phase 2: max sum of profits subject to every profit >= z
        rows2 = [(tuple(-x for x in c), f - z) for c, f in zip(cp, fp)]
        rows2 += [(tuple(a), cap) for a, cap in grows]
        obj2 = [sum(c[j] for c in cp) for j in range(n)]
        r2 = _bnb(rows2, obj2, n, lo, hi)
        s_star = r2[0]
        # phase 3: min capital subject to the above
        rows3 = rows2 + [(tuple(-x for x in obj2), -s_star)]
        obj3 = [-l.step for l in lat]
        r3 = _bnb(rows3, obj3, n, lo, hi)
        k = [int(v) for v in r3[1][:n]]
        x = [l.step * kj + l.offset for l, kj in zip(lat, k)]
        total = sum(c0 + sum(cj * xj for cj, xj in zip(c, x)) for c0, c in zip(const, coef))
        return z, total, sum(x, Fraction(0)), x

    def endings(x) -> int:
        return sum(1 for b, xj in zip(var, x)
                   if books[b.book].preferred_ending is not None and xj > 0
                   and ends_with(D(xj), books[b.book].preferred_ending))

    def full_key(r):
        """Complete documented lexicographic key: endings, worst case, total profit, -capital."""
        z, total, capital, x = r
        return (endings(x), z, total, -capital)

    base = []
    for b in var:
        lat = _lattice(books[b.book], b, caps.get(b.book), None)
        if lat is None:
            raise BudgetError(f"no valid stake for {b.name!r} on the {b.book} increment grid within budget")
        base.append(lat)
    best_base = solve(base)
    z_star = best_base[0]
    chosen = best_base
    best_key = full_key(best_base)  # the plain grid is always eligible (z = z*)

    # Every solution whose positive stakes end in the digit for subset S lies on lattice S,
    # and each lattice's solve() is lexicographically optimal on it, so comparing the full
    # key over all lattices is exact.
    pref = [j for j, b in enumerate(var) if books[b.book].preferred_ending is not None]
    for size in range(len(pref), 0, -1):
        for subset in combinations(pref, size):
            lat = list(base)
            ok = True
            for j in subset:
                l = _lattice(books[var[j].book], var[j], caps.get(var[j].book), books[var[j].book].preferred_ending)
                if l is None:
                    ok = False
                    break
                lat[j] = l
            if not ok:
                continue
            r = solve(lat, floor_value=z_star - tol)
            if r is None or r[0] < z_star - tol:
                continue
            key = full_key(r)
            if key > best_key:
                best_key, chosen = key, r

    stakes = {b.name: D(xj) for b, xj in zip(var, chosen[3])}
    stakes.update({b.name: b.stake for b in fixed})

    notes = []
    if chosen[0] < z_star:
        notes.append(f"Preferred stake ending accepted at a cost of {D(z_star - chosen[0])} in worst-case profit "
                     f"(tolerance {D(tol)}).")
    report = evaluate(bets, scenarios, books, stakes)
    # self-check: the report (Decimal path) must agree exactly with the exact solver
    if report.min_profit != D(chosen[0]):
        raise RuntimeError(f"optimizer self-check failed: {report.min_profit} != {D(chosen[0])}")
    return OptimizeResult(
        stakes=stakes,
        continuous=cont,
        continuous_min_profit=D(lp.z),
        report=report,
        strict_best_min_profit=D(z_star),
        notes=notes,
    )


# exported for tests
__all__ = ["optimize", "OptimizeResult", "BudgetError", "ends_with"]
