"""Exact max-min linear program by vertex enumeration (rational arithmetic).

Problem:
    maximize   z
    subject to z <= f_k + sum_j c_kj x_j      for every scenario k
               sum_{j in G} x_j <= cap_G       for every budget group G
               lo_j <= x_j <= hi_j

The feasible region in (x, z) is a pointed polyhedron (x is bounded, z is
bounded above), so the optimum is attained at a vertex. ORION problems are tiny
(<= ~6 stake variables, <= ~30 distinct scenarios), so enumerating all vertices
with exact ``Fraction`` arithmetic is fast and has no floating-point error and
no external dependency.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from typing import Optional, Sequence

Row = tuple[tuple[Fraction, ...], Fraction]  # a . v <= b


@dataclass
class LPResult:
    z: Fraction
    x: list[Fraction]
    profits: list[Fraction]


class LPError(ValueError):
    pass


def _solve(a: list[list[Fraction]], b: list[Fraction]) -> Optional[list[Fraction]]:
    n = len(a)
    m = [row[:] + [rhs] for row, rhs in zip(a, b)]
    for col in range(n):
        piv = next((r for r in range(col, n) if m[r][col] != 0), None)
        if piv is None:
            return None
        m[col], m[piv] = m[piv], m[col]
        p = m[col][col]
        m[col] = [v / p for v in m[col]]
        for r in range(n):
            if r != col and m[r][col] != 0:
                f = m[r][col]
                m[r] = [rv - f * cv for rv, cv in zip(m[r], m[col])]
    return [m[r][n] for r in range(n)]


def maximin(
    coef: Sequence[Sequence[Fraction]],
    const: Sequence[Fraction],
    groups: Sequence[tuple[Sequence[int], Fraction]],
    lower: Sequence[Fraction],
    upper: Sequence[Optional[Fraction]],
) -> LPResult:
    k_count = len(coef)
    if k_count == 0:
        raise LPError("no scenarios")
    n = len(lower)

    # de-duplicate identical scenario rows (common with handicap margin buckets)
    uniq: dict[tuple, Fraction] = {}
    for c, f in zip(coef, const):
        key = tuple(c)
        uniq[key] = min(f, uniq.get(key, f))

    for j in range(n):
        if upper[j] is None and not any(j in g for g, _ in groups):
            raise LPError(f"variable {j} is unbounded: give its book a budget or the bet a max_stake")

    rows: list[Row] = []
    for c, f in uniq.items():
        rows.append((tuple(-v for v in c) + (Fraction(1),), f))
    for g, cap in groups:
        rows.append((tuple(Fraction(1) if j in g else Fraction(0) for j in range(n)) + (Fraction(0),), cap))
    for j in range(n):
        e = [Fraction(0)] * (n + 1)
        e[j] = Fraction(-1)
        rows.append((tuple(e), -lower[j]))
        if upper[j] is not None:
            e2 = [Fraction(0)] * (n + 1)
            e2[j] = Fraction(1)
            rows.append((tuple(e2), upper[j]))

    if n == 0:
        z = min(const)
        return LPResult(z, [], list(const))

    best: Optional[tuple] = None
    for combo in combinations(range(len(rows)), n + 1):
        a = [list(rows[i][0]) for i in combo]
        b = [rows[i][1] for i in combo]
        v = _solve(a, b)
        if v is None:
            continue
        if any(sum(ai * vi for ai, vi in zip(r[0], v)) > r[1] for r in rows):
            continue
        x, z = v[:n], v[n]
        profits = [f + sum(cj * xj for cj, xj in zip(c, x)) for c, f in zip(coef, const)]
        # lexicographic: max worst case, then max mean profit, then min capital
        key = (z, sum(profits), -sum(x))
        if best is None or key > best[0]:
            best = (key, x, profits)
    if best is None:
        raise LPError("infeasible (check budgets vs fixed stakes / min stakes)")
    _, x, profits = best
    return LPResult(min(profits), x, profits)


def lp_max(rows: Sequence[Row], objective: Sequence[Fraction]) -> Optional[tuple[Fraction, list[Fraction]]]:
    """General exact LP: maximise objective . v subject to a . v <= b for every row.

    The caller guarantees the feasible region is bounded in the objective direction
    and pointed (every variable has finite lower and upper bounds, or is bounded by
    other rows). Returns (value, vertex) or None when infeasible. Ties are broken
    deterministically by the lexicographically smallest vertex.
    """
    d = len(objective)
    best: Optional[tuple[Fraction, list[Fraction]]] = None
    for combo in combinations(range(len(rows)), d):
        v = _solve([list(rows[i][0]) for i in combo], [rows[i][1] for i in combo])
        if v is None:
            continue
        if any(sum(ai * vi for ai, vi in zip(r[0], v)) > r[1] for r in rows):
            continue
        val = sum(c * vi for c, vi in zip(objective, v))
        if best is None or val > best[0] or (val == best[0] and v < best[1]):
            best = (val, v)
    return best
