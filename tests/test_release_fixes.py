"""Regression tests for the Codex audit of 2cd7137 (PR #1 release blockers)."""
import os
import tempfile
import unittest
from decimal import Decimal as D

from fastapi.testclient import TestClient

from orion.engine.markets import selection_map, single
from orion.engine.optimizer import BudgetError, optimize
from orion.engine.settlement import HALF_WIN, settle_handicap
from tests.oracle import SPACE, brute_force, random_case
from tests.test_api import ACTUAL_100, REQ

DC = {"format": "hk", "market": "double_chance", "dc_kind": "team_or_draw"}
HEDGE_TEAM = {1: "Team B", 2: "Team D"}  # the team that beats each JC leg's pick (see test_api.REQ)


def odds(v, leg=1, **kw):
    return dict(DC, value=v, team=HEDGE_TEAM[leg], **kw)


def settle_body(**over):
    body = {
        "date": "2026-11-19", "description": "audit", "legs": REQ["legs"], "jc_stake": "1000",
        "crown_bets": [
            {"kind": "against_leg1", "stake": "854", "odds": odds("0.95")},
            {"kind": "against_leg2", "stake": "1710", "odds": ACTUAL_100, "placed_after_leg1": True},
        ],
        "leg1_result": "W", "leg2_result": "W", "confirm_actual": True,
    }
    body.update(over)
    return body


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["ORION_DB"] = os.path.join(cls.tmp.name, "audit.sqlite")
        from orion.api.main import app
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("ORION_DB", None)
        cls.tmp.cleanup()


# ---------------------------------------------------------------- P0-1 market eligibility
class MarketEligibility(Base):
    def test_quarter_line_draw_is_not_a_full_win(self):
        # engine truth: +0.25 on a draw is a HALF win, never a full win
        self.assertEqual(settle_handicap("+0.25", 0), HALF_WIN)

    def test_quarter_and_whole_lines_rejected(self):
        for line in ("+0.25", "-0.75", "0", "+1", "-1.25"):
            with self.subTest(line=line):
                body = dict(REQ, crown_against_leg1=odds("0.95", market="handicap", line=line))
                r = self.c.post("/api/plan", json=body)
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn("not supported", r.json()["detail"])

    def test_half_ball_line_accepted(self):
        body = dict(REQ, crown_against_leg1=odds("0.95", market="handicap", line="+0.5"))
        self.assertEqual(self.c.post("/api/plan", json=body).status_code, 200)

    def test_market_type_required(self):
        body = dict(REQ, crown_against_leg1={"value": "0.95", "format": "hk"})
        r = self.c.post("/api/plan", json=body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("market type", r.json()["detail"])

    def test_line_only_for_handicap(self):
        body = dict(REQ, crown_against_leg1=odds("0.95", line="+0.25"))
        self.assertEqual(self.c.post("/api/plan", json=body).status_code, 422)

    def test_quarter_line_cannot_be_recorded(self):
        bets = [{"kind": "against_leg1", "stake": "854", "odds": odds("0.95", market="handicap", line="+0.25")}]
        r = self.c.post("/api/ledger/settle", json=settle_body(crown_bets=bets, leg1_result="L"))
        self.assertEqual(r.status_code, 422)


# ---------------------------------------------------------------- P0-2 actual ledger integrity
class ActualLedgerIntegrity(Base):
    def test_unconfirmed_cannot_be_recorded(self):
        r = self.c.post("/api/ledger/settle", json=settle_body(confirm_actual=False))
        self.assertEqual(r.status_code, 422)
        self.assertIn("Confirm", r.json()["detail"])

    def test_projected_h2_cannot_exist_after_leg1_loss(self):
        r = self.c.post("/api/ledger/settle", json=settle_body(leg1_result="L"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("leg 1 LOST", r.json()["detail"])

    def test_actual_odds_drive_the_record_not_projected(self):
        # projected H2 odds were HK 0.90; the record must use the ACTUAL 1.00 supplied
        row = self.c.post("/api/ledger/settle", json=settle_body()).json()
        self.assertEqual(row["entry_type"], "settled")
        self.assertEqual(row["final_pnl"], "50.10")  # 2550 - 0.975*(854+1710)
        self.assertIn('"decimal_odds": "2"', row["details"])
        with_projected = self.c.post("/api/settle/preview", json=settle_body(crown_bets=[
            {"kind": "against_leg1", "stake": "854", "odds": odds("0.95")},
            {"kind": "against_leg2", "stake": "1800", "odds": odds("0.90", leg=2), "placed_after_leg1": True},
        ])).json()
        self.assertEqual(with_projected["final_pnl"], "-37.65")

    def test_manual_entries_are_labelled_manual(self):
        e = {"date": "2026-11-19", "jc_total_stake": "2", "jc_rebate": "0", "jc_actual_payment": "2",
             "crown_hedge_count": 0, "crown_total_stake": "0", "crown_rebate": "0", "final_pnl": "-2"}
        self.assertEqual(self.c.post("/api/ledger", json=e).json()["entry_type"], "manual")

    def test_results_required(self):
        body = settle_body()
        del body["leg2_result"]
        self.assertEqual(self.c.post("/api/ledger/settle", json=body).status_code, 422)

    def test_plans_are_labelled_simulation(self):
        j = self.c.post("/api/plan", json=REQ).json()
        self.assertEqual(j["kind"], "simulation")
        self.assertTrue(all(p["kind"] == "simulation" for p in j["plans"].values()))


# ---------------------------------------------------------------- P1-3 optimizer exactness
OLD_MISSES = [62, 74, 93, 101, 112, 168, 191, 202, 213, 247, 255, 271, 295, 296]


class OptimizerExactness(unittest.TestCase):
    def assert_matches_oracle(self, bets, sc, books):
        bf = brute_force(bets, sc, books)
        res = optimize(bets, sc, books)
        self.assertEqual(res.report.min_profit, bf[0])
        for b in bets:
            if b.stake is None:
                inc = books[b.book].increment
                self.assertEqual(res.stakes[b.name] % inc, 0)
        for name, cfg in books.items():
            used = sum((v for b in bets for k, v in res.stakes.items() if k == b.name and b.book == name), D(0))
            self.assertLessEqual(used, cfg.budget)
        return res, bf

    def test_reproduced_misses_now_exact(self):
        # these 14 seeds made the M2.0 optimizer return a worse worst case than the grid optimum
        for seed in OLD_MISSES:
            with self.subTest(seed=seed):
                self.assert_matches_oracle(*random_case(seed, 2, 40))

    def test_zero_hedge_counterexample(self):
        res, bf = self.assert_matches_oracle(*random_case(62, 2, 40))
        self.assertEqual(bf[1], (D(0), D(0)))
        self.assertEqual((res.stakes["h1"], res.stakes["h2"]), (D(0), D(0)))

    def test_random_staged_and_three_hedges(self):
        for seed in range(6):
            with self.subTest(seed=seed, kind="staged"):
                self.assert_matches_oracle(*random_case(seed, 2, 40, staged=True))
            with self.subTest(seed=seed, kind="3 hedges"):
                self.assert_matches_oracle(*random_case(seed, 3, 14))

    def test_ending_preference_never_costs_profit(self):
        bets, sc, books = random_case(101, 2, 40)
        books = dict(books)
        books["CROWN"] = books["CROWN"].with_(preferred_ending=3)
        res = optimize(bets, sc, books)
        self.assertEqual(res.report.min_profit, brute_force(bets, sc, books)[0])

    def test_fixed_stake_over_budget_is_explicit(self):
        bets, sc, books = random_case(1, 2, 40)
        bets[1].stake = D(41)  # h1 fixed above the Crown budget
        with self.assertRaises(BudgetError):
            optimize(bets, sc, books)


class IncrementsAndBudgets(Base):
    def test_jc_stake_off_grid_rejected(self):
        r = self.c.post("/api/plan", json=dict(REQ, jc_stake="1001"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("multiple", r.json()["detail"])

    def test_restage_h1_over_budget_rejected(self):
        body = dict(REQ, h1_stake="6000", leg1_result="L")
        r = self.c.post("/api/restage", json=body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("budget", r.json()["detail"])

    def test_jc_over_budget_rejected(self):
        self.assertEqual(self.c.post("/api/plan", json=dict(REQ, jc_stake="3002")).status_code, 422)


# ---------------------------------------------------------------- P1-4 canonical money
class CanonicalMoney(Base):
    def test_rebate_rounded_once_from_exact_total(self):
        # Crown stakes 1 and 3 at 2.5%: exact 0.025 + 0.075 = 0.10. Summing rounded parts gives 0.11.
        bets = [{"kind": "against_leg1", "stake": "1", "odds": odds("0.95")},
                {"kind": "against_leg2", "stake": "3", "odds": odds("0.90", leg=2)}]
        row = self.c.post("/api/ledger/settle", json=settle_body(crown_bets=bets, leg1_result="L",
                                                                  leg2_result="L")).json()
        self.assertEqual(row["crown_rebate"], "0.10")
        csv = self.c.get("/api/ledger.csv").text
        self.assertIn(",0.10,", csv)

    def test_plan_view_and_ledger_agree(self):
        plan = self.c.post("/api/plan", json=REQ).json()["plans"]["staged"]
        ww = plan["outcomes"][0]
        stakes = {b["name"]: b["stake"] for b in plan["bets"]}
        rec = self.c.post("/api/settle/preview", json=settle_body(crown_bets=[
            {"kind": "against_leg1", "stake": stakes["Crown H1: against leg 1"], "odds": odds("0.95")},
            {"kind": "against_leg2", "stake": stakes["Crown H2: against leg 2 (staged)"], "odds": odds("0.90", leg=2),
             "placed_after_leg1": True}])).json()
        self.assertEqual(rec["final_pnl"], ww["net"])
        self.assertEqual(rec["crown_rebate"], ww["crown_rebate_total"])
        self.assertEqual(rec["jc_rebate"], ww["jc_rebate"])

    def test_non_finite_ledger_values_rejected(self):
        base = {"date": "2026-11-19", "jc_total_stake": "2", "jc_rebate": "0", "jc_actual_payment": "2",
                "crown_hedge_count": 0, "crown_total_stake": "0", "crown_rebate": "0", "final_pnl": "-2"}
        for field in ("final_pnl", "jc_total_stake", "crown_rebate"):
            for bad in ("NaN", "Infinity", "-Infinity", "sNaN"):
                with self.subTest(field=field, bad=bad):
                    r = self.c.post("/api/ledger", json=dict(base, **{field: bad}))
                    self.assertEqual(r.status_code, 422)
        r = self.c.post("/api/ledger", json=dict(base, jc_total_stake="-5"))
        self.assertEqual(r.status_code, 422)

    def test_negative_and_zero_payout_cap_rejected(self):
        for cap in ("-1", "0", "NaN"):
            with self.subTest(cap=cap):
                r = self.c.post("/api/plan", json=dict(REQ, settings={"jc_payout_cap": cap}))
                self.assertEqual(r.status_code, 422)

    def test_capped_payout_identical_in_every_view(self):
        j = self.c.post("/api/plan", json=dict(REQ, settings={"jc_payout_cap": "3000"})).json()
        self.assertEqual(j["jc"]["winning_payout"], "3000.00")
        for p in j["plans"].values():
            jc_bet = [b for b in p["bets"] if b["book"] == "JC"][0]
            self.assertEqual(jc_bet["winning_payout"], "3000.00")
            self.assertEqual(p["summary"]["jc_winning_payout"], "3000.00")
            self.assertEqual(p["outcomes"][0]["jc_payout"], "3000.00")
        rec = self.c.post("/api/settle/preview",
                          json=settle_body(settings={"jc_payout_cap": "3000"}, crown_bets=[])).json()
        self.assertEqual(rec["jc_payout"], "3000.00")


# ---------------------------------------------------------------- P1-5 parlays disabled
class ParlayDisabled(Base):
    def test_parlay_not_used_until_confirmed(self):
        j = self.c.post("/api/plan", json=REQ).json()
        names = [b["name"] for b in j["plans"]["immediate"]["bets"]]
        self.assertFalse(any("parlay" in n for n in names))
        self.assertTrue(any("disabled" in n for n in j["plans"]["immediate"]["notes"]))

    def test_parlay_enabled_only_with_confirmation(self):
        j = self.c.post("/api/plan", json=dict(REQ, settings={"crown_parlay_rules_confirmed": True})).json()
        self.assertTrue(any("parlay" in b["name"] for b in j["plans"]["immediate"]["bets"]))

    def test_parlay_cannot_be_recorded_unconfirmed(self):
        bets = [{"kind": "parlay", "stake": "947", "odds": odds("0.90", leg=2), "parlay_leg1_win_odds":
                 {"value": "0.90", "format": "hk", "market": "moneyline", "team": "Team A"}}]
        r = self.c.post("/api/ledger/settle", json=settle_body(crown_bets=bets))
        self.assertEqual(r.status_code, 422)


# ================================================================ second Codex review (8f4d540)
class SpaPathTraversal(Base):
    """Finding 1: the SPA catch-all must never serve files outside web/dist."""
    ATTACKS = [
        "/%2e%2e/%2e%2e/pyproject.toml", "/%2e%2e/pyproject.toml", "/..%2f..%2fpyproject.toml",
        "/%2e%2e%5c%2e%2e%5cpyproject.toml", "/%2E%2E/%2E%2E/orion/api/main.py",
        "/assets/%2e%2e/%2e%2e/%2e%2e/pyproject.toml", "/%2e%2e/%2e%2e/data/orion.sqlite",
        "/C:%5cWindows%5cwin.ini", "/%2fetc%2fpasswd", "/x/%2e%2e/%2e%2e/%2e%2e/README.md",
    ]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from orion.api.main import DIST
        if not (DIST / "index.html").exists():
            raise unittest.SkipTest("web/dist not built")

    def test_encoded_traversal_rejected(self):
        for p in self.ATTACKS:
            with self.subTest(path=p):
                r = self.c.get(p)
                self.assertNotIn("[project]", r.text)
                self.assertNotIn("FastAPI", r.text)
                self.assertNotIn("# ORION", r.text)
                self.assertIn(r.status_code, (404, 200))
                if r.status_code == 200:  # only the SPA shell may come back
                    self.assertIn('<div id="root">', r.text)

    def test_dist_file_helper(self):
        from fastapi import HTTPException
        from orion.api.main import DIST, dist_file
        for p in ("../pyproject.toml", "..\\..\\pyproject.toml", "../../orion/api/main.py",
                  "C:\\Windows\\win.ini", "/etc/passwd", "assets/../../README.md", "a\x00b"):
            with self.subTest(path=p):
                with self.assertRaises(HTTPException) as cm:
                    dist_file(DIST, p)
                self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(dist_file(DIST, "index.html"), (DIST / "index.html").resolve())
        self.assertIsNone(dist_file(DIST, "no-such-file.js"))

    def test_spa_and_assets_still_served(self):
        r = self.c.get("/")
        self.assertIn('<div id="root">', r.text)
        js = r.text.split('src="')[1].split('"')[0]
        self.assertEqual(self.c.get(js).status_code, 200)
        self.assertIn('<div id="root">', self.c.get("/some/client/route").text)


class CappedPayoutConsistency(Base):
    """Finding 2: JC 1002 with cap 3000 used to fail the solver self-check (HTTP 500)."""

    def test_reported_case(self):
        r = self.c.post("/api/plan", json=dict(REQ, jc_stake="1002", settings={"jc_payout_cap": "3000"}))
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["jc"]["winning_payout"], "3000.00")
        from orion.api.schemas import PlanRequest
        from orion.api.service import ALL, books_from, build_jc
        from orion.engine.portfolio import evaluate
        req = PlanRequest(**dict(REQ, jc_stake="1002", settings={"jc_payout_cap": "3000"}))
        books = books_from(req.settings)
        acc = build_jc(req, books)
        exact = evaluate([acc], ALL, books)
        for k, p in j["plans"].items():
            self.assertEqual(p["outcomes"][0]["jc_payout"], "3000.00")
            for o in p["outcomes"]:
                # each figure is rounded ONCE from its exact value, so the rounded parts may
                # differ from the rounded net by at most 1.5 cents (three half-cent roundings)
                self.assertLessEqual(abs(D(o["net"]) - (D(o["payouts"]) - D(o["turnover"]) + D(o["rebates"]))),
                                     D("0.015"))
        for o, r in zip(j["plans"]["no_hedge"]["outcomes"], exact.scenarios):
            self.assertEqual(o["net"], str(r.net.quantize(D("0.01"))))  # same number as the engine

    def test_nearby_non_terminating_ratios(self):
        from orion.api.service import capped_return_per_unit
        for stake in ("998", "1002", "1004", "1006", "1994", "2998"):
            for cap in ("3000", "2999.99", "1234.57", "2000"):
                with self.subTest(stake=stake, cap=cap):
                    body = dict(REQ, jc_stake=stake, settings={"jc_payout_cap": cap})
                    r = self.c.post("/api/plan", json=body)
                    self.assertEqual(r.status_code, 200, r.text)
                    rpu = capped_return_per_unit(D(cap), D(stake))
                    paid = D(stake) * rpu
                    self.assertLessEqual(paid, D(cap))                    # never above the cap
                    self.assertLess(D(cap) - paid, D(stake) * D("1e-10"))  # documented shortfall bound
                    ww = r.json()["plans"]["no_hedge"]["outcomes"][0]
                    self.assertEqual(ww["jc_payout"], str(paid.quantize(D("0.01"))))

    def test_engine_self_check_agrees_on_capped_ticket(self):
        from orion.api.service import books_from, build_jc, ALL
        from orion.api.schemas import PlanRequest
        req = PlanRequest(**dict(REQ, jc_stake="1002", settings={"jc_payout_cap": "3000"}))
        books = books_from(req.settings)
        acc = build_jc(req, books)
        h = single("h", books["CROWN"], D("1.95"), SPACE, 0, selection_map(("W", "L"), ["L"]))
        res = optimize([acc, h], ALL, books)  # raises RuntimeError if exact != Decimal
        self.assertEqual(res.report.min_profit, res.strict_best_min_profit)


class PreferredEndingFullKey(unittest.TestCase):
    """Finding 4: compare the complete objective across preferred-ending subsets."""

    def test_codex_case(self):
        from orion.engine.config import BookConfig
        from orion.engine.odds import OddsFormat
        from orion.engine.portfolio import Bet, Outcome
        from orion.engine.rebate import NO_REBATE
        from orion.engine.settlement import LOSS, WIN
        book = BookConfig("CROWN", NO_REBATE, D(3), D(1), 3, OddsFormat.DECIMAL)

        def bet(name, o):
            return Bet(name, "CROWN", D(o), {"A": Outcome(D(0), LOSS), "B": Outcome(D(o), WIN)},
                       placed_in=frozenset({"B"}))
        res = optimize([bet("b1", 2), bet("b2", 3)], ["A", "B"], {"CROWN": book})
        self.assertEqual((res.stakes["b1"], res.stakes["b2"]), (D(0), D(3)))
        self.assertEqual([s.net for s in res.report.scenarios], [D(0), D(6)])

    def test_full_key_matches_brute_force(self):
        # exhaustive check of the complete lexicographic key on small grids with ending preference
        for seed in range(8):
            with self.subTest(seed=seed):
                bets, sc, books = random_case(seed, 2, 30)
                books = dict(books)
                books["CROWN"] = books["CROWN"].with_(preferred_ending=3)
                res = optimize(bets, sc, books)
                var = [b for b in bets if b.stake is None]
                fixed = [b for b in bets if b.stake is not None]
                best = None
                for s1 in range(31):
                    for s2 in range(31 - s1):
                        st = (D(s1), D(s2))
                        prof = [sum((f.stake * f.net_per_unit(x, books[f.book]) for f in fixed), D(0))
                                + sum((s * b.net_per_unit(x, books[b.book]) for b, s in zip(var, st)), D(0))
                                for x in sc]
                        key = (min(prof), sum(1 for s in st if s > 0 and int(s) % 10 == 3), sum(prof), -sum(st))
                        best = key if best is None or key > best else best
                got = res.report
                got_stakes = tuple(res.stakes[b.name] for b in var)
                got_key = (got.min_profit, sum(1 for s in got_stakes if s > 0 and int(s) % 10 == 3),
                           sum((r.net for r in got.scenarios), D(0)), -sum(got_stakes))
                self.assertEqual(got_key, best)


if __name__ == "__main__":
    unittest.main()
