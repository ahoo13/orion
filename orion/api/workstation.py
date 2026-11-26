"""Scanner -> hedge workstation: ranked single and multi-leg (staged) JC/Crown hedge plans.

Pipeline (every candidate passes the mandatory hedge gate BEFORE any stake is computed):
  1. each selected JC leg + its manually entered Crown quote -> engine.hedge_check (exact
     outcome sets; football or basketball). Invalid / incomplete / unconfirmed quotes never
     reach the optimiser.
  2. candidates: JC single + Crown hedge (single-eligible pools only) and JC parlays of
     min..max legs (parlay-eligible pools, one sport, distinct fixtures) hedged STAGED in
     kickoff order: Crown hedge i is placed only after legs 1..i-1 have won.
  3. rank all candidates by the exact continuous LP worst case, then re-solve the best ones
     exactly on the stake grids (engine.optimize) and sort by exact worst-case net profit.
Stale legs are excluded. Plans that can lose or rely on future hedge prices are listed separately
from guaranteed-positive plans.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from itertools import combinations
from typing import Literal, Optional

from pydantic import BaseModel, Field

from orion.engine.config import CROWN, JC, BookConfig
from orion.engine.hedge_check import CrownQuote, HedgeSpecError, JcSelection, Match, check_hedge
from orion.engine.lp import maximin
from orion.engine.money import ZERO, D, F, money
from orion.engine.odds import OddsFormat, to_decimal_odds
from orion.engine.optimizer import BudgetError, optimize
from orion.engine.portfolio import Bet, Outcome, evaluate
from orion.engine.rebate import Eligibility, RebatePolicy, Timing
from orion.engine.settlement import LOSS, WIN

from .schemas import RebateIn

BEIJING = timezone(timedelta(hours=8))
MATCH_DURATION = {"football": timedelta(hours=2), "basketball": timedelta(hours=2, minutes=30)}
MAX_LEGS_SELECTED = 12
MAX_CANDIDATES = 400


class WsCrown(BaseModel):
    market: Optional[Literal["double_chance", "handicap", "moneyline", "total"]] = None
    team: Optional[str] = None
    line: Optional[str] = None
    dc_kind: Optional[Literal["team_or_draw", "either_team"]] = None
    side: Optional[Literal["over", "under"]] = None
    value: str = ""
    format: Literal["decimal", "hk"] = "hk"
    source: Literal["manual", "ocr", "import"] = "manual"
    confirmed: bool = False
    entered_at: Optional[str] = None  # ISO time the user entered/confirmed this price


class WsLeg(BaseModel):
    fixture_id: str
    sport: Literal["football", "basketball"]
    num: str = ""
    league: str = ""
    kickoff: str                       # "YYYY-MM-DD HH:MM:SS" Beijing time (from the JC source)
    home: str
    away: str
    market_code: str                   # HAD / HHAD / MNL / HDC / HILO
    market_kind: Literal["1x2", "handicap", "total"]
    line: Optional[str] = None
    pick: Literal["team1", "draw", "team2", "over", "under"]
    jc_odds: str
    jc_updated: str = ""
    jc_status: str = "ok"              # feed status for this sport (ok / stale / unavailable)
    single: bool = False
    parlay: bool = False
    crown: Optional[WsCrown] = None


class WsSettings(BaseModel):
    jc_single_football: RebateIn = RebateIn(rate="0.10", eligibility="all", timing="upfront")
    jc_parlay_football: RebateIn = RebateIn(rate="0.13", eligibility="all", timing="upfront")
    jc_single_basketball: RebateIn = RebateIn(rate="0.10", eligibility="all", timing="upfront")
    jc_parlay_basketball: RebateIn = RebateIn(rate="0.13", eligibility="all", timing="upfront")
    crown_single: RebateIn = RebateIn(rate="0.025", eligibility="all", timing="on_settlement")
    jc_rebates_confirmed: bool = False
    jc_stake: str = "1000"
    jc_budget: str = "2000"
    crown_budget: str = "6000"
    jc_increment: str = "2"
    crown_increment: str = "1"
    prefer_crown_ending_3: bool = True
    jc_payout_cap: Optional[str] = None
    min_legs: int = Field(2, ge=2, le=8)
    max_legs: int = Field(3, ge=2, le=8)
    include_singles: bool = True
    crown_quote_max_age_min: int = Field(10, ge=1, le=1440)
    exact_top: int = Field(6, ge=1, le=20)
    auto_refresh_sec: int = Field(60, ge=0, le=3600)


class RankRequest(BaseModel):
    legs: list[WsLeg] = Field(default_factory=list, max_length=MAX_LEGS_SELECTED)
    settings: WsSettings = WsSettings()
    now: Optional[str] = None  # ISO; defaults to server time (tests pass a fixed time)


class WsError(ValueError):
    pass


# ---------------------------------------------------------------- helpers
def _num(text, what) -> Decimal:
    try:
        v = D(str(text).strip())
    except Exception as e:  # noqa: BLE001
        raise WsError(f"{what}: not a number") from e
    if not v.is_finite():
        raise WsError(f"{what}: must be finite")
    return v


def _policy(r: RebateIn, confirmed: bool, note: str) -> RebatePolicy:
    rate = _num(r.rate, "rebate rate")
    if not (ZERO <= rate < 1):
        raise WsError("rebate rates must be between 0 and 1 (e.g. 0.13 for 13%)")
    return RebatePolicy(rate=rate, eligibility=Eligibility(r.eligibility), include_push=r.include_push,
                        timing=Timing(r.timing), confirmed=confirmed, note=note)


def books_for(st: WsSettings, sport: str, ticket: str) -> dict[str, BookConfig]:
    jc_r = getattr(st, f"jc_{ticket}_{sport}")
    jc = BookConfig(JC, _policy(jc_r, st.jc_rebates_confirmed,
                                f"JC {ticket} {sport} rebate {jc_r.rate} - eligibility/timing unconfirmed"),
                    budget=_num(st.jc_budget, "JC budget"), increment=_num(st.jc_increment, "JC increment"))
    cr = BookConfig(CROWN, _policy(st.crown_single, True, ""), budget=_num(st.crown_budget, "Crown budget"),
                    increment=_num(st.crown_increment, "Crown increment"),
                    preferred_ending=3 if st.prefer_crown_ending_3 else None)
    for b in (jc, cr):
        if b.budget < 0 or b.increment <= 0:
            raise WsError("budgets must be >= 0 and increments > 0")
    return {JC: jc, CROWN: cr}


def _kickoff(leg: WsLeg) -> datetime:
    return datetime.strptime(leg.kickoff[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING)


def _pick_label(leg: WsLeg) -> str:
    if leg.market_kind == "total":
        return f"{'Over' if leg.pick == 'over' else 'Under'} {leg.line}"
    who = {"team1": leg.home, "team2": leg.away, "draw": "Draw"}[leg.pick]
    if leg.market_kind == "handicap":
        return f"{who} (JC line {leg.line} on {leg.home})" if leg.pick != "draw" else f"Draw (JC line {leg.line} on {leg.home})"
    return who if leg.pick == "draw" else f"{who} win"


def _crown_label(c: WsCrown) -> str:
    if c.market == "double_chance":
        return "Either team (no draw)" if c.dc_kind == "either_team" else f"{c.team} or draw"
    if c.market == "total":
        return f"{(c.side or '?').title()} {c.line}"
    if c.market == "handicap":
        return f"{c.team} {c.line}"
    return f"{c.team} win"


def leg_check(leg: WsLeg, now: datetime, max_age_min: int) -> dict:
    """Mandatory gate for one leg. Returns status, verdict and parsed prices."""
    out = {"fixture_id": leg.fixture_id, "pick": _pick_label(leg), "status": "ok", "reasons": [],
           "check": None, "crown_odds": None, "jc_odds": None, "stale": False}
    try:
        jo = _num(leg.jc_odds, "JC odds")
        if jo <= 1:
            raise WsError("JC odds must be > 1")
        out["jc_odds"] = jo
    except WsError as e:
        out.update(status="invalid", reasons=[str(e)])
        return out
    if leg.jc_status != "ok":
        out.update(status="stale", stale=True, reasons=[f"JC odds feed is {leg.jc_status}"])
        return out
    c = leg.crown
    if c is None or c.market is None or not c.value.strip():
        out.update(status="needs_crown", reasons=out["reasons"] + ["enter the Crown hedge quote"])
        return out
    if c.source != "manual" and not c.confirmed:
        out.update(status="invalid", reasons=["Crown price from a screenshot must be confirmed first"])
        return out
    try:
        jc_line = leg.line if leg.market_kind != "1x2" else None
        sel = JcSelection(leg.pick, leg.market_kind, jc_line)
        q = CrownQuote(c.market, c.team, c.line, c.dc_kind, c.side)
        res = check_hedge(Match(leg.home, leg.away, leg.sport), sel, q, what="Crown hedge")
    except HedgeSpecError as e:
        out.update(status="no_valid_hedge", reasons=[f"NO VALID HEDGE - {e}"])
        return out
    out["check"] = res.to_dict()
    if not res.valid:
        out.update(status="no_valid_hedge", reasons=["NO VALID HEDGE - " + "; ".join(res.failures[:3])])
        return out
    try:
        out["crown_odds"] = to_decimal_odds(_num(c.value, "Crown odds"), OddsFormat(c.format))
    except (WsError, ValueError) as e:
        out.update(status="invalid", reasons=[f"Crown odds: {e}"])
        return out
    if not c.entered_at:
        reason = "Crown quote has no entry time"
    else:
        try:
            t = datetime.fromisoformat(c.entered_at.replace("Z", "+00:00"))
            if t.utcoffset() is None:
                raise ValueError("missing timezone")
            age = now - t
            if age >= timedelta(minutes=max_age_min):
                reason = f"Crown quote reached its {max_age_min} min limit - re-check the price"
            else:
                reason = ""
        except (ValueError, TypeError):
            reason = "Crown quote time unreadable"
    if reason:
        out.update(status="stale", stale=True, reasons=[reason])
    return out


# ---------------------------------------------------------------- plan construction
def _jc_bet(name, odds: Decimal, stake: Decimal, labels, win_label, cap: Optional[Decimal]) -> Bet:
    ret = odds
    if cap is not None and odds * stake > cap:
        from .service import capped_return_per_unit
        ret = capped_return_per_unit(cap, stake)
    outs = {l: (Outcome(ret, WIN) if l == win_label else Outcome(ZERO, LOSS)) for l in labels}
    return Bet(name, JC, odds, outs, stake=stake, kind="accumulator")


def build_single(leg: WsLeg, chk: dict, st: WsSettings, stake: Decimal, cap):
    labels = ["JC wins", "JC loses"]
    jc = _jc_bet("JC single", chk["jc_odds"], stake, labels, "JC wins", cap)
    q = chk["crown_odds"]
    h = Bet("Crown hedge", CROWN, q, {"JC wins": Outcome(ZERO, LOSS), "JC loses": Outcome(q, WIN)})
    return [jc, h], labels


def build_parlay(legs: list[WsLeg], chks: list[dict], stake: Decimal, cap):
    """Staged: hedge i placed only if legs 1..i-1 won. Outcome labels: 'Leg i loses' (first loss) / 'All legs win'."""
    n = len(legs)
    labels = [f"Leg {i + 1} loses" for i in range(n)] + ["All legs win"]
    combined = Decimal(1)
    for c in chks:
        combined *= c["jc_odds"]
    bets = [_jc_bet(f"JC {n}-leg parlay", combined, stake, labels, "All legs win", cap)]
    for i, c in enumerate(chks):
        q = c["crown_odds"]
        outs = {l: (Outcome(q, WIN) if l == labels[i] else Outcome(ZERO, LOSS)) for l in labels}
        placed = frozenset(labels[i:])
        bets.append(Bet(f"Crown hedge {i + 1}", CROWN, q, outs, placed_in=placed))
    return bets, labels


def _lp_worst(bets, labels, books) -> Optional[Fraction]:
    var = [b for b in bets if b.stake is None]
    fixed = [b for b in bets if b.stake is not None]
    const = [sum((F(b.stake) * F(b.net_per_unit(s, books[b.book])) for b in fixed), Fraction(0)) for s in labels]
    coef = [[F(b.net_per_unit(s, books[b.book])) for b in var] for s in labels]
    cap = books[CROWN].budget
    try:
        return maximin(coef, const, [(list(range(len(var))), F(cap))], [Fraction(0)] * len(var),
                       [None] * len(var)).z
    except Exception:  # noqa: BLE001
        return None


def _timing(legs: list[WsLeg]) -> list[str]:
    issues = []
    for a, b in zip(legs, legs[1:]):
        if _kickoff(b) < _kickoff(a) + MATCH_DURATION[a.sport]:
            issues.append(f"{b.num or b.fixture_id} starts before {a.num or a.fixture_id} is expected to finish - "
                          "the staged hedge for it cannot wait for the earlier result")
    return issues


def _render(plan_type, legs, chks, bets, labels, books, stakes, worst_cont, now, flags) -> dict:
    rep = evaluate(bets, labels, books, stakes)
    outcomes = []
    for r in rep.scenarios:
        lines = []
        for b in bets:
            if not b.is_placed(r.scenario):
                continue
            s = stakes[b.name]
            o = b.outcomes[r.scenario]
            pol = books[b.book].rebate
            lines.append({"bet": b.name, "stake": str(money(s)), "payout": str(money(s * o.returned_per_unit)),
                          "rebate": str(money(pol.rebate(s, o.settlement))), "result": o.settlement.status.value})
        outcomes.append({"outcome": r.scenario, "turnover": str(money(r.stakes)), "payouts": str(money(r.payouts)),
                         "rebates": str(money(r.rebates)), "net": str(money(r.net)), "bets": lines})
    jc_b = bets[0]
    jc_stake = stakes[jc_b.name]
    jc_pol = books[JC].rebate
    total = rep.total_invested
    hedges = []
    for i, b in enumerate(bets[1:]):
        c = legs[i].crown if plan_type == "parlay" else legs[0].crown
        hedges.append({"name": b.name, "crown": _crown_label(c), "odds": str(b.odds.normalize()),
                       "stake": str(money(stakes[b.name])),
                       "when": ("placed now" if b.placed_in is None or i == 0 else
                                f"only after legs 1-{i} have won (price is PROJECTED)"),
                       "quote_time": c.entered_at, "quote_source": c.source})
    worst = rep.min_profit
    if plan_type == "parlay" and any(stakes[b.name] > 0 for b in bets[2:]):
        flags = [*flags, "后续皇冠补注按预估赔率测算，实际可得赔率尚未锁定"]
    guaranteed = worst > 0 and not flags
    return {
        "type": plan_type, "sport": legs[0].sport, "n_legs": len(legs),
        "id": f"{plan_type}:" + "+".join(f"{l.fixture_id}/{l.market_code}/{l.pick}" for l in legs),
        "legs": [{"fixture_id": l.fixture_id, "num": l.num, "league": l.league, "kickoff": l.kickoff,
                  "match": f"{l.home} vs {l.away}", "market": l.market_code, "pick": _pick_label(l),
                  "jc_odds": str(c["jc_odds"]), "jc_updated": l.jc_updated,
                  "crown": _crown_label(l.crown), "crown_odds": str(c["crown_odds"].normalize()),
                  "crown_quote_time": l.crown.entered_at} for l, c in zip(legs, chks)],
        "jc": {"stake": str(money(jc_stake)), "odds": str(jc_b.odds.normalize()),
               "rebate": str(money(jc_stake * jc_pol.rate)),
               "cash_cost": str(money(jc_stake - jc_pol.upfront_amount(jc_stake))),
               "payout_if_win": str(money(max(jc_stake * o.returned_per_unit for o in jc_b.outcomes.values())))},
        "hedges": hedges, "outcomes": outcomes,
        "worst": str(money(worst)), "best": str(money(rep.max_profit)), "total_capital": str(money(total)),
        "roi_worst_pct": str(money(worst / total * 100)) if total else "0.00",
        "worst_continuous": str(money(D(worst_cont))) if worst_cont is not None else None,
        "category": "guaranteed" if guaranteed else "conditional",
        "label": ("NO LOSS IN ANY MODELLED OUTCOME (subject to stated assumptions)" if guaranteed else
                  f"LOSS POSSIBLE - worst case {money(-worst)}" if worst < 0 else
                  "CONDITIONAL - " + ("; ".join(flags) if flags else "no profit in the worst case")),
        "flags": flags, "warnings": rep.warnings,
        "computed_at": now.isoformat(timespec="seconds"),
    }


def rank(req: RankRequest) -> dict:
    st = req.settings
    now = datetime.fromisoformat(req.now.replace("Z", "+00:00")) if req.now else datetime.now(timezone.utc)
    stake = _num(st.jc_stake, "JC stake")
    if stake <= 0:
        raise WsError("JC stake must be positive")
    cap = None
    if st.jc_payout_cap not in (None, ""):
        cap = _num(st.jc_payout_cap, "JC payout cap")
        if cap <= 0:
            raise WsError("JC payout cap must be positive")
    if st.min_legs > st.max_legs:
        raise WsError("min legs must not exceed max legs")
    if len({(l.fixture_id) for l in req.legs}) != len(req.legs):
        raise WsError("select at most one pick per fixture")

    checks = [leg_check(l, now, st.crown_quote_max_age_min) for l in req.legs]
    ok = [(l, c) for l, c in zip(req.legs, checks) if c["status"] == "ok"]

    candidates = []
    if st.include_singles:
        for l, c in ok:
            if not l.single:
                continue
            books = books_for(st, l.sport, "single")
            bets, labels = build_single(l, c, st, stake, cap)
            candidates.append(("single", [l], [c], bets, labels, books, []))
    truncated = False
    for sport in ("football", "basketball"):
        pool = sorted([(l, c) for l, c in ok if l.sport == sport and l.parlay], key=lambda x: (_kickoff(x[0]), x[0].num))
        for k in range(st.min_legs, min(st.max_legs, len(pool)) + 1):
            for combo in combinations(pool, k):
                if len(candidates) >= MAX_CANDIDATES:
                    truncated = True
                    break
                legs = [x[0] for x in combo]
                chks = [x[1] for x in combo]
                books = books_for(st, sport, "parlay")
                bets, labels = build_parlay(legs, chks, stake, cap)
                flags = _timing(legs)
                candidates.append(("parlay", legs, chks, bets, labels, books, flags))

    scored = []
    for cand in candidates:
        _, legs, _, bets, labels, books, _ = cand
        if books[JC].budget is not None and stake > books[JC].budget:
            continue
        scored.append((_lp_worst(bets, labels, books), cand))
    scored.sort(key=lambda x: (x[0] is not None, x[0] if x[0] is not None else 0), reverse=True)

    plans, errors = [], []
    for worst_cont, (ptype, legs, chks, bets, labels, books, flags) in scored[: st.exact_top]:
        try:
            res = optimize(bets, labels, books)
        except (BudgetError, ValueError) as e:
            errors.append(f"{ptype} {'+'.join(l.num or l.fixture_id for l in legs)}: {e}")
            continue
        plans.append(_render(ptype, legs, chks, bets, labels, books, res.stakes, worst_cont, now, flags))
    plans.sort(key=lambda p: D(p["worst"]), reverse=True)
    return {
        "computed_at": now.isoformat(timespec="seconds"),
        "legs": [{k: v for k, v in c.items() if k not in ("jc_odds", "crown_odds")} for c in checks],
        "guaranteed": [p for p in plans if p["category"] == "guaranteed"],
        "conditional": [p for p in plans if p["category"] == "conditional"],
        "candidates": len(candidates), "exactly_solved": len(plans), "truncated": truncated, "errors": errors,
        "assumptions": [
            f"JC rebates (single/parlay, football/basketball) are "
            f"{'confirmed' if st.jc_rebates_confirmed else 'UNCONFIRMED'}; Crown rebate {st.crown_single.rate} "
            "on win and loss.",
            "Parlay hedges are STAGED in kickoff order: hedge i is placed only after legs 1..i-1 win, at the "
            "Crown price entered now (PROJECTED). Re-check the price before placing each later hedge.",
            "Every hedge passed the exact outcome-set check (draws, pushes, half results) before sizing.",
            f"JC stake fixed at {stake}; Crown stakes optimised on a {st.crown_increment} grid within "
            f"{st.crown_budget}. Candidates ranked by exact LP worst case; the top {st.exact_top} re-solved exactly.",
        ],
    }
