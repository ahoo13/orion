"""Translate API requests into engine calls and engine results into display JSON.

Uses the frozen M1 engine primitives (markets, optimizer, portfolio) only.
"""
from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Optional

from orion.engine.config import CROWN, JC, BookConfig
from orion.engine.markets import WIN_LOSE, accumulator, selection_map, single
from orion.engine.money import ZERO, D, money
from orion.engine.odds import OddsFormat, to_decimal_odds
from orion.engine.optimizer import optimize
from orion.engine.portfolio import Bet, Outcome, Report, ScenarioSpace, evaluate
from orion.engine.rebate import Eligibility, RebatePolicy, Timing

from .schemas import OddsIn, PlanRequest, RebateIn, RestageRequest, SettingsIn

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


class InputError(ValueError):
    pass


def s(x: Decimal) -> str:
    return str(money(x))


def _num(text: str, what: str) -> Decimal:
    try:
        v = D(str(text).strip())
    except Exception as e:  # noqa: BLE001
        raise InputError(f"{what}: '{text}' is not a number") from e
    if not v.is_finite():
        raise InputError(f"{what}: not a finite number")
    return v


def _odds(o: OddsIn, what: str) -> Decimal:
    v = _num(o.value, what)
    try:
        return to_decimal_odds(v, OddsFormat(o.format))
    except ValueError as e:
        raise InputError(f"{what}: {e}") from e


def _policy(r: RebateIn, confirmed: bool, note: str) -> RebatePolicy:
    rate = _num(r.rate, "rebate rate")
    if not (ZERO <= rate < 1):
        raise InputError("rebate rate must be between 0 and 1 (e.g. 0.13 for 13%)")
    return RebatePolicy(rate=rate, eligibility=Eligibility(r.eligibility), include_push=r.include_push,
                        timing=Timing(r.timing), confirmed=confirmed, note=note)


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


def build_jc(req: PlanRequest, books) -> Bet:
    stake = _num(req.jc_stake, "JC stake")
    if stake <= 0:
        raise InputError("JC stake must be positive")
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
        for k, out in acc.outcomes.items():
            if out.returned_per_unit * stake > c:
                acc.outcomes[k] = Outcome(c / stake, out.settlement)
    return acc


# ------------------------------------------------------------------ rendering

def _bet_view(b: Bet, stake: Decimal, odds_source: str) -> dict:
    return {
        "name": b.name, "book": b.book, "kind": b.kind, "odds": str(b.odds.normalize()),
        "odds_source": odds_source, "stake": s(stake), "stake_exact": str(stake),
        "conditional": b.placed_in is not None,
        "condition": "only if Leg 1 wins" if b.placed_in is not None else "placed now",
        "winning_payout": s(stake * b.odds),
    }


def render(name: str, bets: list[Bet], stakes: dict[str, Decimal], books, report: Report,
           odds_sources: dict[str, str], notes: list[str]) -> dict:
    jc_pol = books[JC].rebate
    outcomes = []
    for r in report.scenarios:
        sc = r.scenario
        lines = []
        jc_payout = jc_rebate = upfront = ZERO
        for b in bets:
            st = stakes[b.name]
            placed = b.is_placed(sc)
            o = b.outcomes[sc]
            pol = books[b.book].rebate
            pay = st * o.returned_per_unit if placed else ZERO
            reb = pol.rebate(st, o.settlement) if placed else ZERO
            if placed:
                upfront += pol.upfront_amount(st)
            if b.book == JC:
                jc_payout += pay
                jc_rebate += reb
            else:
                lines.append({"name": b.name, "placed": placed and st > 0, "stake": s(st if placed else ZERO),
                              "payout": s(pay), "rebate": s(reb), "result": o.settlement.status.value})
        cash = r.stakes - upfront
        outcomes.append({
            "key": sc, "label": LABELS.get(sc, sc),
            "jc_payout": s(jc_payout), "jc_rebate": s(jc_rebate), "crown": lines,
            "turnover": s(r.stakes), "net_cash_cost": s(cash), "payouts": s(r.payouts),
            "rebates": s(r.rebates), "net": s(r.net),
            "roi_pct": str(money(r.net / r.stakes * 100)) if r.stakes else "0.00",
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
            # from settled outcomes so a configured payout cap / rounding is reflected
            "jc_winning_payout": max((o["jc_payout"] for o in outcomes), key=D) if jc else "0.00",
            "crown_total_stake": s(crown.gross_stake) if crown else "0.00",
            "crown_rebate_nominal": s(crown.nominal_rebate) if crown else "0.00",
            "crown_hedge_count": sum(1 for b in bets if b.book == CROWN and stakes[b.name] > 0),
            "total_turnover": s(report.total_invested),
            "best": s(report.max_profit), "worst": s(report.min_profit),
            "worst_case_loss": s(report.worst_case_loss),
            "roi_min_pct": str(money(report.roi_min * 100)), "roi_max_pct": str(money(report.roi_max * 100)),
            "no_loss": report.no_loss, "label": report.label,
        },
        "warnings": report.warnings,
        "notes": notes,
    }


# -------------------------------------------------------------------- plans

def _hedges(req: PlanRequest, books):
    cb = books[CROWN]
    q1 = _odds(req.crown_against_leg1, "Crown odds against leg 1")
    q2 = _odds(req.crown_against_leg2, "Crown odds against leg 2")
    h1 = single("Crown H1: against leg 1", cb, q1, SPACE, 0, LEG_FAILS)
    return cb, q1, q2, h1


def plan_all(req: PlanRequest) -> dict:
    books = books_from(req.settings)
    acc = build_jc(req, books)
    if acc.stake > books[JC].budget:
        raise InputError(f"JC stake {acc.stake} exceeds JC budget {books[JC].budget}")
    cb, q1, q2, h1 = _hedges(req, books)

    # 0) no hedge
    nh = evaluate([acc], ALL, books)
    plans = {"no_hedge": render("No additional hedge", [acc], {acc.name: acc.stake}, books, nh, {}, [])}

    # 1) immediate: H1 + H2 single (+ Crown parlay if leg-1-win odds given), all placed now
    h2 = single("Crown H2: against leg 2", cb, q2, SPACE, 1, LEG_FAILS)
    im_bets = [acc, h1, h2]
    if req.crown_leg1_win is not None and req.crown_leg1_win.value.strip():
        u1 = _odds(req.crown_leg1_win, "Crown odds for leg 1 win")
        im_bets.append(accumulator("Crown H3: parlay leg1 W + leg2 L", cb,
                                   [(0, u1, LEG_WINS), (1, q2, LEG_FAILS)], SPACE))
    im = optimize(im_bets, ALL, books)
    im_notes = list(im.notes)
    if len(im_bets) == 3:
        im_notes.append("No Crown odds for leg 1 WIN entered, so no Crown parlay hedge was considered. "
                        "Two singles alone usually cannot reduce a parlay's worst case.")
    plans["immediate"] = render("Immediate hedge (all Crown bets now)", im_bets, im.stakes, books, im.report,
                                {}, im_notes)

    # 2) staged: H1 now, H2 only after leg 1 wins, sized on PROJECTED odds
    h2s = single("Crown H2: against leg 2 (staged)", cb, q2, SPACE, 1, LEG_FAILS,
                 placed_in=[l for l in ALL if l.startswith("W")])
    st_bets = [acc, h1, h2s]
    st = optimize(st_bets, ALL, books)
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
        "jc": {
            "combined_odds": str(acc.odds.normalize()),
            "gross_stake": s(acc.stake),
            "rebate": s(acc.stake * books[JC].rebate.rate),
            "actual_payment": s(acc.stake - books[JC].rebate.upfront_amount(acc.stake)),
            "winning_payout": s(acc.outcomes["W|W"].returned_per_unit * acc.stake),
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
    h1 = single("Crown H1: against leg 1", cb, q1, SPACE, 0, LEG_FAILS, stake=h1_stake)

    if req.leg1_result == "L":
        branch = [l for l in ALL if l.startswith("L")]
        rep = evaluate([acc, h1], branch, books)
        out = render("Leg 1 LOST - final position (no further hedge needed)", [acc, h1],
                     {acc.name: acc.stake, h1.name: h1_stake}, books, rep, {}, [])
        out["actual_odds_used"] = None
        return out

    if req.actual_crown_against_leg2 is None or not req.actual_crown_against_leg2.value.strip():
        raise InputError("Leg 1 won: enter the ACTUAL current Crown odds against leg 2. "
                         "Projected odds are never reused for the second hedge.")
    q2a = _odds(req.actual_crown_against_leg2, "Actual Crown odds against leg 2")
    branch = [l for l in ALL if l.startswith("W")]
    h2 = single("Crown H2: against leg 2 (actual odds)", cb, q2a, SPACE, 1, LEG_FAILS, placed_in=branch)
    res = optimize([acc, h1, h2], branch, books)
    out = render("Leg 1 WON - second hedge at ACTUAL odds", [acc, h1, h2], res.stakes, books, res.report,
                 {h2.name: "actual", h1.name: "placed"}, list(res.notes))
    out["actual_odds_used"] = str(q2a.normalize())
    return out


def _pct(rate: str) -> str:
    v = (D(rate) * 100).normalize()
    return format(v, "f")


def _assumptions(st: SettingsIn) -> list[str]:
    a = [
        f"JC rebate {_pct(st.jc_rebate.rate)}% of stake, eligibility '{st.jc_rebate.eligibility}', "
        f"timing '{st.jc_rebate.timing}'" + ("" if st.jc_rebate_confirmed else " (UNCONFIRMED)."),
        f"Crown rebate {_pct(st.crown_rebate.rate)}% of stake, eligibility '{st.crown_rebate.eligibility}', "
        f"pushed stake {'qualifies' if st.crown_rebate.include_push else 'does not qualify'}.",
        "Crown hedge odds must be for the outcome that wins exactly when the JC leg loses "
        "(e.g. double chance / AH against the JC selection).",
        f"JC combined-odds rounding: {st.jc_odds_rounding}; JC payout cap: {st.jc_payout_cap or 'none'} "
        "(official JC rules not assumed).",
        "Rebates are counted once, in net profit. 'Actual payment' is display only.",
    ]
    return a
