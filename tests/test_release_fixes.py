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

DC = {"format": "hk", "market": "double_chance"}


def odds(v, **kw):
    return dict(DC, value=v, **kw)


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
            {"kind": "against_leg2", "stake": "1800", "odds": odds("0.90"), "placed_after_leg1": True},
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
                {"kind": "against_leg2", "stake": "3", "odds": odds("0.90")}]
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
            {"kind": "against_leg2", "stake": stakes["Crown H2: against leg 2 (staged)"], "odds": odds("0.90"),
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
        bets = [{"kind": "parlay", "stake": "947", "odds": odds("0.90"), "parlay_leg1_win_odds":
                 {"value": "0.90", "format": "hk", "market": "moneyline"}}]
        r = self.c.post("/api/ledger/settle", json=settle_body(crown_bets=bets))
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
