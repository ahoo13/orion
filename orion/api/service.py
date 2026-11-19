"""Translate API requests into engine calls and engine results into display JSON.

Uses the M1 engine primitives (markets, optimizer, portfolio). This release is BINARY:
every Crown hedge must settle as a full win or full loss (see ``_crown_odds``).
All money shown anywhere (UI, ledger, CSV) comes from ``money()`` applied once to an
exact Decimal total -- never from sums of rounded parts.
"""
from __future__ import annotations

import re
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext
from typing import Optional

from orion.engine.config import CROWN, JC, BookConfig
from orion.engine.hedge_check import MAX_LINE, CrownQuote, shown, HedgeCheck, HedgeSpecError, JcSelection, Match, check_hedge
from orion.engine.markets import WIN_LOSE, accumulator, selection_map, single
from orion.engine.money import ENGINE_PREC, ZERO, D, money
from orion.engine.odds import OddsFormat, to_decimal_odds
from orion.engine.optimizer import BudgetError, optimize
from orion.engine.portfolio import Bet, Outcome, Report, ScenarioSpace, evaluate
from orion.engine.rebate import Eligibility, RebatePolicy, Timing

from .schemas import LegIn, OddsIn, PlanRequest, RebateIn, RestageRequest, SettingsIn, SettleRequest

SPACE = ScenarioSpace.of(WIN_LOSE, WIN_LOSE)
ALL = SPACE.labels()  # ["W|W", "W|L", "L|W", "L|L"]
LABELS = {
    "W|W": "Leg 1 wins + Leg 2 wins",
    "W|L": "Leg 1 wins + Leg 2 loses",
    "L|W": "Leg 1 loses + Leg 2 wins",
    "L|L": "Leg 1 loses + Leg 2 loses",
}
LEG_WINS = selection_map(WIN_LOSE, ["W"])
LEG_FAILS = selection_map(WIN_LOSE, ["L"])
PARLAY_DISABLED = ("Crown 2-leg parlay hedges are disabled until the Crown accumulator rebate/settlement "
                   "rules are confirmed (Settings: 'Crown parlay rules confirmed').")


class InputError(ValueError):
    pass


def s(x: Decimal) -> str:
    """THE canonical money formatter (0.01, half-up) used for every displayed/stored amount."""
    return str(money(x))


def _num(text, what: str) -> Decimal:
    try:
        v = D(str(text).strip())
    except Exception as e:  # noqa: BLE001
        raise InputError(f"{what}: '{text}' is not a number") from e
    if not v.is_finite():
        raise InputError(f"{what}: must be a finite number")
    return v


def _on_grid(v: Decimal, inc: Decimal, what: str) -> None:
    if (v / inc) != (v / inc).to_integral_value():
        raise InputError(f"{what} {v} is not a multiple of the stake increment {inc}")


def _require_confirmed(source: str, confirmed: bool, what: str) -> None:
    if source != "manual" and not confirmed:
        raise InputError(f"{what}: value read from a screenshot ({source}) must be checked and confirmed "
                         "by you before it can be used.")


def _odds(o: OddsIn, what: str) -> Decimal:
    _require_confirmed(o.source, o.confirmed, what)
    v = _num(o.value, what)
    try:
        return to_decimal_odds(v, OddsFormat(o.format))
    except ValueError as e:
        raise InputError(f"{what}: {e}") from e


def _crown_odds(o: Optional[OddsIn], what: str) -> Decimal:
    """Crown quote for a BINARY outcome. Rejects markets that can push or settle by halves."""
    if o is None or not str(o.value).strip():
        raise InputError(f"{what}: odds are required")
    if o.market is None:
        raise InputError(f"{what}: select the Crown market type (double chance, moneyline, or half-ball handicap)")
    if o.market == "handicap":
        if not o.line or not str(o.line).strip():
            raise InputError(f"{what}: enter the handicap line (e.g. +0.5)")
        line = _num(o.line, f"{what} handicap line")
        if line.copy_abs() > MAX_LINE:  # context-free, before any arithmetic on the value (e.g. "+1e1000000")
            raise InputError(f"NO VALID HEDGE - {what}: handicap line {shown(o.line)} is outside the supported range "
                             f"(-{MAX_LINE} to +{MAX_LINE} goals)")
        if (abs(line) * 2) % 2 != 1:  # only x.5 lines settle as full win / full loss
            raise InputError(
                f"{what}: handicap line {line} is not supported. Only half-ball lines (±0.5, ±1.5, ...) are "
                "supported in this release; whole lines can push and quarter lines settle by halves.")
    elif o.line not in (None, ""):
        raise InputError(f"{what}: a line is only valid for the handicap market")
    return _odds(o, what)


def _policy(r: RebateIn, confirmed: bool, note: str) -> RebatePolicy:
    rate = _num(r.rate, "rebate rate")
    if not (ZERO <= rate < 1):
        raise InputError("rebate rate must be between 0 and 1 (e.g. 0.13 for 13%)")
    return RebatePolicy(rate=rate, eligibility=Eligibility(r.eligibility), include_push=r.include_push,
                        timing=Timing(r.timing), confirmed=confirmed, note=note)


def validate_settings(st: SettingsIn) -> None:
    """Reject settings that every calculation would reject (used before saving them)."""
    books_from(st)
    if st.jc_payout_cap not in (None, ""):
        if _num(st.jc_payout_cap, "JC payout cap") <= 0:
            raise InputError("JC payout cap must be a positive amount (leave blank for no cap)")


def books_from(st: SettingsIn) -> dict[str, BookConfig]:
    jc = BookConfig(
        JC,
        _policy(st.jc_rebate, st.jc_rebate_confirmed,
                "JC rebate eligibility/settlement conditions are unconfirmed; using the settings shown."),
        budget=_num(st.jc_budget, "JC budget"),
        increment=_num(st.jc_increment, "JC increment"),
        odds_format=OddsFormat.DECIMAL,
    )
    cr = BookConfig(
        CROWN,
        _policy(st.crown_rebate, True, ""),
        budget=_num(st.crown_budget, "Crown budget"),
        increment=_num(st.crown_increment, "Crown increment"),
        preferred_ending=3 if st.prefer_crown_ending_3 else None,
        odds_format=OddsFormat.DECIMAL,  # odds are converted explicitly per input
    )
    for b in (jc, cr):
        if b.budget < 0 or b.increment <= 0:
            raise InputError("budgets must be >= 0 and increments > 0")
    return {JC: jc, CROWN: cr}


def _jc_rounding(st: SettingsIn):
    if st.jc_odds_rounding == "round2":
        return lambda x: x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if st.jc_odds_rounding == "floor2":
        return lambda x: x.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return None


def build_jc(req, books, check_budget: bool = True) -> Bet:
    stake = _num(req.jc_stake, "JC stake")
    if stake <= 0:
        raise InputError("JC stake must be positive")
    _on_grid(stake, books[JC].increment, "JC stake")
    if check_budget and stake > books[JC].budget:
        raise InputError(f"JC stake {stake} exceeds the JC budget {books[JC].budget}")
    for i, leg in enumerate(req.legs, 1):
        _require_confirmed(leg.odds_source, leg.odds_confirmed, f"JC leg {i} odds")
    o1 = _num(req.legs[0].jc_odds, "JC leg 1 odds")
    o2 = _num(req.legs[1].jc_odds, "JC leg 2 odds")
    for o in (o1, o2):
        if o <= 1:
            raise InputError("JC decimal odds must be > 1")
    acc = accumulator("JC 2-leg accumulator", books[JC], [(0, o1, LEG_WINS), (1, o2, LEG_WINS)], SPACE,
                      stake=stake, payout_rounding=_jc_rounding(req.settings))
    cap = req.settings.jc_payout_cap
    if cap not in (None, ""):
        c = _num(cap, "JC payout cap")
        if c <= 0:
            raise InputError("JC payout cap must be a positive amount (leave blank for no cap)")
        capped = capped_return_per_unit(c, stake)
        for k, out in acc.outcomes.items():
            if out.returned_per_unit * stake > c:
                acc.outcomes[k] = Outcome(capped, out.settlement)
    return acc


CAP_QUANTUM = Decimal("1e-10")


def capped_return_per_unit(cap: Decimal, stake: Decimal) -> Decimal:
    """Capped-payout model (single source of truth for every view and the optimizer).

    The per-unit return is cap/stake FLOORED to 10 decimal places. cap/stake is often
    non-terminating (3000/1002); flooring makes stake * return an exact, short Decimal,
    so the exact (Fraction) solver, the Decimal evaluator, the UI and the ledger all see
    the same number, and the capped payout never exceeds the cap (shortfall < stake*1e-10).
    """
    return (cap / stake).quantize(CAP_QUANTUM, rounding=ROUND_DOWN)


def _optimize(bets, scenarios, books):
    try:
        return optimize(bets, scenarios, books)
    except BudgetError as e:
        raise InputError(str(e)) from e


# ------------------------------------------------------------------ rendering

def _bet_view(b: Bet, stake: Decimal, odds_source: str) -> dict:
    # winning payout = the largest amount this bet can actually return (cap/rounding applied)
    best = max((stake * o.returned_per_unit for o in b.outcomes.values()), default=ZERO)
    return {
        "name": b.name, "book": b.book, "kind": b.kind, "odds": str(b.odds.normalize()),
        "odds_source": odds_source, "stake": s(stake), "stake_exact": str(stake),
        "conditional": b.placed_in is not None,
        "condition": "only if Leg 1 wins" if b.placed_in is not None else "placed now",
        "winning_payout": s(best),
    }


def _outcome_exact(bets, stakes, books, sc: str) -> dict:
    """Canonical exact settlement of one scenario (shared by plan views and the ledger).
    Runs at the engine's working precision so it agrees exactly with engine.evaluate."""
    with localcontext() as ctx:
        ctx.prec = ENGINE_PREC
        return _outcome_exact_impl(bets, stakes, books, sc)


def _outcome_exact_impl(bets, stakes, books, sc: str) -> dict:
    jc_payout = jc_rebate = cr_payout = cr_rebate = cr_stake = upfront = turnover = ZERO
    lines = []
    for b in bets:
        st = stakes[b.name]
        placed = b.is_placed(sc)
        o = b.outcomes[sc]
        pol = books[b.book].rebate
        pay = st * o.returned_per_unit if placed else ZERO
        reb = pol.rebate(st, o.settlement) if placed else ZERO
        if placed:
            upfront += pol.upfront_amount(st)
            turnover += st
        if b.book == JC:
            jc_payout += pay
            jc_rebate += reb
        else:
            cr_payout += pay
            cr_rebate += reb
            if placed:
                cr_stake += st
            lines.append({"name": b.name, "placed": placed and st > 0, "stake": st if placed else ZERO,
                          "payout": pay, "rebate": reb, "result": o.settlement.status.value})
    payouts = jc_payout + cr_payout
    rebates = jc_rebate + cr_rebate
    return {"jc_payout": jc_payout, "jc_rebate": jc_rebate, "crown_payout": cr_payout, "crown_rebate": cr_rebate,
            "crown_stake": cr_stake, "crown": lines, "turnover": turnover, "cash": turnover - upfront,
            "payouts": payouts, "rebates": rebates, "net": payouts - turnover + rebates}


def render(name: str, bets: list[Bet], stakes: dict[str, Decimal], books, report: Report,
           odds_sources: dict[str, str], notes: list[str]) -> dict:
    outcomes = []
    for r in report.scenarios:
        sc = r.scenario
        e = _outcome_exact(bets, stakes, books, sc)
        if e["net"] != r.net:  # two independent exact paths must agree
            raise RuntimeError(f"settlement mismatch in {sc}: {e['net']} != {r.net}")
        outcomes.append({
            "key": sc, "label": LABELS.get(sc, sc),
            "jc_payout": s(e["jc_payout"]), "jc_rebate": s(e["jc_rebate"]),
            "crown": [dict(l, stake=s(l["stake"]), payout=s(l["payout"]), rebate=s(l["rebate"])) for l in e["crown"]],
            "crown_stake_total": s(e["crown_stake"]), "crown_rebate_total": s(e["crown_rebate"]),
            "turnover": s(e["turnover"]), "net_cash_cost": s(e["cash"]), "payouts": s(e["payouts"]),
            "rebates": s(e["rebates"]), "net": s(e["net"]),
            "roi_pct": s(e["net"] / e["turnover"] * 100) if e["turnover"] else "0.00",
        })
    jc = report.books.get(JC)
    crown = report.books.get(CROWN)
    return {
        "name": name,
        "bets": [_bet_view(b, stakes[b.name], odds_sources.get(b.name, "current")) for b in bets],
        "outcomes": outcomes,
        "summary": {
            "jc_gross_stake": s(jc.gross_stake) if jc else "0.00",
            "jc_rebate_nominal": s(jc.nominal_rebate) if jc else "0.00",
            "jc_actual_payment": s(jc.actual_cash_cost) if jc else "0.00",
            "jc_winning_payout": s(max(jc.payout_by_scenario.values())) if jc else "0.00",
            "crown_total_stake": s(crown.gross_stake) if crown else "0.00",
            "crown_rebate_nominal": s(crown.nominal_rebate) if crown else "0.00",
            "crown_hedge_count": sum(1 for b in bets if b.book == CROWN and stakes[b.name] > 0),
            "total_turnover": s(report.total_invested),
            "best": s(report.max_profit), "worst": s(report.min_profit),
            "worst_case_loss": s(report.worst_case_loss),
            "roi_min_pct": s(report.roi_min * 100), "roi_max_pct": s(report.roi_max * 100),
            "no_loss": report.no_loss, "label": report.label,
        },
        "warnings": report.warnings,
        "notes": notes,
        "kind": "simulation",
    }


# -------------------------------------------------------------------- plans

def hedge_check(leg: LegIn, quote: Optional[OddsIn], what: str, mode: str = "against") -> HedgeCheck:
    """Exact outcome-set comparison of a JC leg and a Crown quote (see engine.hedge_check)."""
    if quote is None:
        raise InputError(f"{what}: no Crown quote")
    if quote.market is None:
        raise InputError(f"{what}: select the Crown market type")
    if leg.jc_pick is None:
        raise InputError(f"NO VALID HEDGE - {what}: select the exact JC pick for this leg "
                         "(team 1 win / draw / team 2 win) so the hedge can be checked.")
    try:
        match = Match(leg.team1, leg.team2)
        sel = JcSelection(leg.jc_pick, leg.jc_market, leg.jc_line)
        q = CrownQuote(quote.market, quote.team, quote.line, quote.dc_kind)
        return check_hedge(match, sel, q, mode=mode, what=what)
    except HedgeSpecError as e:
        raise InputError(f"NO VALID HEDGE - {e}") from e


def require_valid_hedge(leg: LegIn, quote: Optional[OddsIn], what: str, mode: str = "against") -> None:
    """Mandatory gate before ANY stake is calculated or recorded for a Crown bet."""
    r = hedge_check(leg, quote, what, mode)
    if not r.valid:
        more = f" (+{len(r.failures) - 3} more)" if len(r.failures) > 3 else ""
        raise InputError(f"NO VALID HEDGE - {what}: " + "; ".join(r.failures[:3]) + more +
                         ". No stake is calculated.")


def _hedges(req: PlanRequest, books):
    cb = books[CROWN]
    q1 = _crown_odds(req.crown_against_leg1, "Crown odds against leg 1")
    q2 = _crown_odds(req.crown_against_leg2, "Crown odds against leg 2")
    require_valid_hedge(req.legs[0], req.crown_against_leg1, "Crown hedge against leg 1")
    require_valid_hedge(req.legs[1], req.crown_against_leg2, "Crown hedge against leg 2")
    h1 = single("Crown H1: against leg 1", cb, q1, SPACE, 0, LEG_FAILS)
    return cb, q1, q2, h1


def _parlay_requested(o: Optional[OddsIn]) -> bool:
    return o is not None and bool(str(o.value).strip())


def plan_all(req: PlanRequest) -> dict:
    books = books_from(req.settings)
    acc = build_jc(req, books)
    cb, q1, q2, h1 = _hedges(req, books)

    nh = evaluate([acc], ALL, books)
    plans = {"no_hedge": render("No additional hedge", [acc], {acc.name: acc.stake}, books, nh, {}, [])}

    h2 = single("Crown H2: against leg 2", cb, q2, SPACE, 1, LEG_FAILS)
    im_bets = [acc, h1, h2]
    im_notes = []
    if _parlay_requested(req.crown_leg1_win):
        if req.settings.crown_parlay_rules_confirmed:
            u1 = _crown_odds(req.crown_leg1_win, "Crown odds for leg 1 win")
            require_valid_hedge(req.legs[0], req.crown_leg1_win, "Crown parlay leg 1 (must match the JC pick)", "same")
            im_bets.append(accumulator("Crown H3: parlay leg1 W + leg2 L", cb,
                                       [(0, u1, LEG_WINS), (1, q2, LEG_FAILS)], SPACE))
        else:
            im_notes.append(PARLAY_DISABLED)
    im = _optimize(im_bets, ALL, books)
    im_notes = im_notes + list(im.notes)
    if len(im_bets) == 3:
        im_notes.append("Immediate plan uses Crown singles only. Two singles usually cannot reduce a "
                        "parlay's worst case; the optimizer then keeps the hedge at zero.")
    plans["immediate"] = render("Immediate hedge (all Crown bets now)", im_bets, im.stakes, books, im.report,
                                {}, im_notes)

    h2s = single("Crown H2: against leg 2 (staged)", cb, q2, SPACE, 1, LEG_FAILS,
                 placed_in=[l for l in ALL if l.startswith("W")])
    st_bets = [acc, h1, h2s]
    st = _optimize(st_bets, ALL, books)
    staged = render("Staged hedge (H2 after leg 1 settles)", st_bets, st.stakes, books, st.report,
                    {h2s.name: "projected"}, list(st.notes))
    staged["branches"] = {
        "leg1_win": [o for o in staged["outcomes"] if o["key"].startswith("W")],
        "leg1_loss": [o for o in staged["outcomes"] if o["key"].startswith("L")],
    }
    plans["staged"] = staged

    order = ["no_hedge", "immediate", "staged"]
    worst = {k: D(plans[k]["summary"]["worst"]) for k in order}
    best_key = max(order, key=lambda k: (worst[k], -order.index(k)))
    return {
        "kind": "simulation",
        "jc": {
            "combined_odds": str(acc.odds.normalize()),
            "gross_stake": s(acc.stake),
            "rebate": s(acc.stake * books[JC].rebate.rate),
            "actual_payment": s(acc.stake - books[JC].rebate.upfront_amount(acc.stake)),
            "winning_payout": s(max(o.returned_per_unit for o in acc.outcomes.values()) * acc.stake),
        },
        "plans": plans,
        "recommended": best_key,
        "recommendation_note": (
            "Highest worst-case profit. Staged figures use PROJECTED leg-2 odds and must be "
            "recalculated with actual odds after leg 1 settles." if best_key == "staged"
            else "Highest worst-case profit among the plans."
        ),
        "assumptions": _assumptions(req.settings),
    }


def restage(req: RestageRequest) -> dict:
    books = books_from(req.settings)
    acc = build_jc(req, books)
    cb, q1, _q2_projected, _ = _hedges(req, books)
    h1_stake = _num(req.h1_stake, "H1 stake")
    if h1_stake < 0:
        raise InputError("H1 stake must be >= 0")
    _on_grid(h1_stake, books[CROWN].increment, "H1 stake")
    if h1_stake > books[CROWN].budget:
        raise InputError(f"H1 stake {h1_stake} exceeds the Crown budget {books[CROWN].budget}")
    h1 = single("Crown H1: against leg 1", cb, q1, SPACE, 0, LEG_FAILS, stake=h1_stake)

    if req.leg1_result == "L":
        branch = [l for l in ALL if l.startswith("L")]
        rep = evaluate([acc, h1], branch, books)
        out = render("Leg 1 LOST - final position (no further hedge needed)", [acc, h1],
                     {acc.name: acc.stake, h1.name: h1_stake}, books, rep, {}, [])
        out["actual_odds_used"] = None
        return out

    if req.actual_crown_against_leg2 is None or not str(req.actual_crown_against_leg2.value).strip():
        raise InputError("Leg 1 won: enter the ACTUAL current Crown odds against leg 2. "
                         "Projected odds are never reused for the second hedge.")
    q2a = _crown_odds(req.actual_crown_against_leg2, "Actual Crown odds against leg 2")
    require_valid_hedge(req.legs[1], req.actual_crown_against_leg2, "Actual Crown hedge against leg 2")
    branch = [l for l in ALL if l.startswith("W")]
    h2 = single("Crown H2: against leg 2 (actual odds)", cb, q2a, SPACE, 1, LEG_FAILS, placed_in=branch)
    res = _optimize([acc, h1, h2], branch, books)
    out = render("Leg 1 WON - second hedge at ACTUAL odds", [acc, h1, h2], res.stakes, books, res.report,
                 {h2.name: "actual", h1.name: "placed"}, list(res.notes))
    out["actual_odds_used"] = str(q2a.normalize())
    return out


# -------------------------------------------------------------- actual settlement

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def settle(req: SettleRequest, require_confirmation: bool = True) -> dict:
    """Compute an ACTUAL settled transaction from confirmed bets and results.

    Nothing from a plan/simulation is trusted: every stake, odds and result is supplied
    explicitly and confirmed by the user, and all money is recomputed here. The preview
    endpoint calls this with require_confirmation=False and never saves.
    """
    if require_confirmation and not req.confirm_actual:
        raise InputError("Confirm that these bets were actually placed at these odds and that the "
                         "leg results are final before recording.")
    if not _DATE.match(req.date):
        raise InputError("date must be YYYY-MM-DD")
    # Early settlement: a 2-leg accumulator is already lost when leg 1 loses, so leg 2 need
    # not have been played. We never invent its result: the record is computed for BOTH
    # possible leg-2 results and is only accepted if they are identical.
    early = req.leg2_result == "unsettled"
    if early and req.leg1_result != "L":
        raise InputError("Leg 1 WON, so the JC ticket is still live and awaiting leg 2. It cannot be "
                         "finalised until leg 2 settles.")
    books = books_from(req.settings)
    acc = build_jc(req, books, check_budget=False)
    sc = "L|W" if early else f"{req.leg1_result}|{req.leg2_result}"
    cb = books[CROWN]
    bets: list[Bet] = [acc]
    stakes = {acc.name: acc.stake}
    details = []
    for i, cbet in enumerate(req.crown_bets, 1):
        st = _num(cbet.stake, f"Crown bet {i} stake")
        if st <= 0:
            raise InputError(f"Crown bet {i}: stake must be positive")
        _on_grid(st, cb.increment, f"Crown bet {i} stake")
        if cbet.placed_after_leg1 and req.leg1_result != "W":
            raise InputError(f"Crown bet {i} is marked as placed after leg 1 settled, but leg 1 LOST - "
                             "a staged second hedge cannot exist in that case.")
        name = f"Crown bet {i}: {cbet.kind}"
        if cbet.kind == "parlay":
            if not req.settings.crown_parlay_rules_confirmed:
                raise InputError(PARLAY_DISABLED)
            u1 = _crown_odds(cbet.parlay_leg1_win_odds, f"Crown bet {i} leg 1 win odds")
            q2 = _crown_odds(cbet.odds, f"Crown bet {i} odds against leg 2")
            require_valid_hedge(req.legs[0], cbet.parlay_leg1_win_odds, f"Crown bet {i} parlay leg 1", "same")
            require_valid_hedge(req.legs[1], cbet.odds, f"Crown bet {i} parlay leg 2")
            b = accumulator(name, cb, [(0, u1, LEG_WINS), (1, q2, LEG_FAILS)], SPACE, stake=st)
        else:
            q = _crown_odds(cbet.odds, f"Crown bet {i} odds")
            leg = 0 if cbet.kind == "against_leg1" else 1
            require_valid_hedge(req.legs[leg], cbet.odds, f"Crown bet {i} (against leg {leg + 1})")
            b = single(name, cb, q, SPACE, leg, LEG_FAILS, stake=st)
        bets.append(b)
        stakes[name] = st
        details.append({"name": name, "stake": str(st), "decimal_odds": str(b.odds.normalize()),
                        "market": cbet.odds.market, "line": cbet.odds.line,
                        "placed_after_leg1": cbet.placed_after_leg1,
                        "result": b.outcomes[sc].settlement.status.value})

    e = _outcome_exact(bets, stakes, books, sc)
    rep = evaluate(bets, [sc], books)
    if rep.scenarios[0].net != e["net"]:
        raise RuntimeError("settlement mismatch")
    if early:
        other = _outcome_exact(bets, stakes, books, "L|L")
        for k in ("jc_payout", "jc_rebate", "crown_payout", "crown_rebate", "crown_stake", "net"):
            if other[k] != e[k]:
                dep = [d["name"] for d, l1, l2 in zip(details, e["crown"], other["crown"])
                       if (l1["payout"], l1["rebate"]) != (l2["payout"], l2["rebate"])]
                raise InputError("Leg 2 has not settled, but " + (", ".join(dep) or "this position") +
                                 " depends on leg 2. Record it after leg 2 settles.")
        for d, line in zip(details, e["crown"]):
            d["result"] = line["result"]
    warnings = list(rep.warnings)
    cr_total = sum((st for n, st in stakes.items() if n != acc.name), ZERO)
    if acc.stake > books[JC].budget:
        warnings.append(f"JC stake exceeds the configured JC budget {books[JC].budget}.")
    if cr_total > cb.budget:
        warnings.append(f"Crown stakes exceed the configured Crown budget {cb.budget}.")
    return {
        "entry_type": "settled",
        "date": req.date,
        "description": req.description,
        "note": req.note,
        "scenario": "L|-" if early else sc,
        "early_settlement": early,
        "jc_total_stake": s(acc.stake),
        "jc_rebate": s(e["jc_rebate"]),
        "jc_actual_payment": s(acc.stake - books[JC].rebate.upfront_amount(acc.stake)),
        "jc_payout": s(e["jc_payout"]),
        "crown_hedge_count": len(req.crown_bets),
        "crown_total_stake": s(e["crown_stake"]),
        "crown_rebate": s(e["crown_rebate"]),
        "crown_payout": s(e["crown_payout"]),
        "final_pnl": s(e["net"]),
        "details": {"legs": [l.model_dump() for l in req.legs], "jc_combined_odds": str(acc.odds.normalize()),
                    "leg_results": {"leg1": req.leg1_result,
                                    "leg2": "not required (leg 1 lost; leg 2 unsettled)" if early
                                    else req.leg2_result},
                    "crown_bets": details, "warnings": warnings,
                    "exact": {k: str(e[k]) for k in ("jc_rebate", "crown_rebate", "net")}},
    }


def _pct(rate: str) -> str:
    v = (D(rate) * 100).normalize()
    return format(v, "f")


def _assumptions(st: SettingsIn) -> list[str]:
    return [
        f"JC rebate {_pct(st.jc_rebate.rate)}% of stake, eligibility '{st.jc_rebate.eligibility}', "
        f"timing '{st.jc_rebate.timing}'" + ("" if st.jc_rebate_confirmed else " (UNCONFIRMED)."),
        f"Crown rebate {_pct(st.crown_rebate.rate)}% of stake, eligibility '{st.crown_rebate.eligibility}', "
        f"pushed stake {'qualifies' if st.crown_rebate.include_push else 'does not qualify'}.",
        "BINARY markets only: Crown hedges must settle as a full win exactly when the JC leg loses "
        "(double chance, two-way moneyline, or half-ball handicap ±0.5/±1.5...). Whole and quarter "
        "handicap lines are not supported in this release.",
        "Crown parlay hedges: " + ("enabled (rules confirmed)." if st.crown_parlay_rules_confirmed
                                   else "disabled until the Crown accumulator rules are confirmed."),
        f"JC combined-odds rounding: {st.jc_odds_rounding}; JC payout cap: {st.jc_payout_cap or 'none'} "
        "(official JC rules not assumed; a capped ticket pays stake x floor(cap/stake, 10 dp), never above the cap).",
        "Rebates are counted once, in net profit. 'Actual payment' is display only. Plans are SIMULATIONS; "
        "only confirmed settled transactions are recorded as actual.",
    ]
