"""Brute-force oracle for the stake optimizer: enumerate EVERY stake combination on the
exact increment grid within budgets and return the best worst-case net profit (exact)."""
from __future__ import annotations

import random
from decimal import Decimal
from itertools import product

from orion.engine.config import CROWN, JC, BookConfig
from orion.engine.markets import WIN_LOSE, accumulator, selection_map, single
from orion.engine.money import D
from orion.engine.odds import OddsFormat
from orion.engine.portfolio import ScenarioSpace
from orion.engine.rebate import Eligibility, RebatePolicy, Timing

SPACE = ScenarioSpace.of(WIN_LOSE, WIN_LOSE)
WINS = selection_map(WIN_LOSE, ["W"])
FAILS = selection_map(WIN_LOSE, ["L"])


def brute_force(bets, scenarios, books):
    var = [b for b in bets if b.stake is None]
    fixed = [b for b in bets if b.stake is not None]
    grids = []
    for b in var:
        cfg = books[b.book]
        hi = cfg.budget - sum((f.stake for f in fixed if f.book == b.book), D(0))
        if b.max_stake is not None:
            hi = min(hi, b.max_stake)
        n = int(hi / cfg.increment)
        grids.append([cfg.increment * i for i in range(n + 1)])
    best = None
    for combo in product(*grids):
        ok = True
        for name, cfg in books.items():
            used = sum((s for b, s in zip(var, combo) if b.book == name), D(0))
            used += sum((f.stake for f in fixed if f.book == name), D(0))
            if cfg.budget is not None and used > cfg.budget:
                ok = False
                break
        if not ok:
            continue
        nets = []
        for sc in scenarios:
            v = sum((f.stake * f.net_per_unit(sc, books[f.book]) for f in fixed), D(0))
            v += sum((s * b.net_per_unit(sc, books[b.book]) for b, s in zip(var, combo)), D(0))
            nets.append(v)
        m = min(nets)
        if best is None or m > best[0]:
            best = (m, combo)
    return best


def random_case(seed: int, n_hedges: int = 2, crown_budget: int = 40, staged: bool = False):
    rnd = random.Random(seed)
    jc_rate = D(rnd.choice(["0", "0.05", "0.13"]))
    cr_rate = D(rnd.choice(["0", "0.025", "0.05"]))
    books = {
        JC: BookConfig(JC, RebatePolicy(jc_rate, Eligibility.ALL, timing=Timing.UPFRONT), D(1000), D(2)),
        CROWN: BookConfig(CROWN, RebatePolicy(cr_rate, Eligibility.ALL), D(crown_budget), D(1), None, OddsFormat.HK),
    }
    o1 = D(rnd.randint(130, 260)) / 100
    o2 = D(rnd.randint(130, 260)) / 100
    stake = D(2 * rnd.randint(3, 8))
    acc = accumulator("acc", books[JC], [(0, o1, WINS), (1, o2, WINS)], SPACE, stake=stake)
    q1 = D(rnd.randint(60, 140)) / 100
    q2 = D(rnd.randint(60, 140)) / 100
    h1 = single("h1", books[CROWN], q1, SPACE, 0, FAILS)
    placed = [l for l in SPACE.labels() if l.startswith("W")] if staged else None
    h2 = single("h2", books[CROWN], q2, SPACE, 1, FAILS, placed_in=placed)
    bets = [acc, h1, h2]
    if n_hedges == 3:
        u1 = D(rnd.randint(60, 140)) / 100
        bets.append(accumulator("h3", books[CROWN], [(0, u1, WINS), (1, q2, FAILS)], SPACE,
                                odds_format=OddsFormat.HK))
    return bets, SPACE.labels(), books
