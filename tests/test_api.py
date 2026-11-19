"""API smoke tests (FastAPI TestClient). Skipped if FastAPI is not installed."""
import os
import tempfile
import unittest
from decimal import Decimal as D

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

REQ = {
    # Hedge validation (mandatory since cc/hedge-validation): teams as on the JC ticket + exact pick,
    # and every Crown quote names the team it is on.
    "legs": [{"match": "Team A v Team B", "selection": "A win", "jc_odds": "1.80",
              "team1": "Team A", "team2": "Team B", "jc_pick": "team1"},
             {"match": "Team C v Team D", "selection": "C win", "jc_odds": "1.90",
              "team1": "Team C", "team2": "Team D", "jc_pick": "team1"}],
    "jc_stake": "1000",
    # Crown market type is a required input since the M2 release fixes (binary markets only).
    "crown_against_leg1": {"value": "0.95", "format": "hk", "market": "double_chance",
                           "dc_kind": "team_or_draw", "team": "Team B"},
    "crown_against_leg2": {"value": "0.90", "format": "hk", "market": "double_chance",
                           "dc_kind": "team_or_draw", "team": "Team D"},
    "crown_leg1_win": {"value": "0.90", "format": "hk", "market": "moneyline", "team": "Team A"},
}
ACTUAL_100 = {"value": "1.00", "format": "hk", "market": "double_chance", "dc_kind": "team_or_draw", "team": "Team D"}


@unittest.skipIf(TestClient is None, "fastapi not installed")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["ORION_DB"] = os.path.join(cls.tmp.name, "test.sqlite")
        from orion.api.main import app
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("ORION_DB", None)
        cls.tmp.cleanup()

    def test_health(self):
        self.assertEqual(self.c.get("/api/health").json()["status"], "ok")

    def test_plan_four_outcomes_and_jc_fields(self):
        r = self.c.post("/api/plan", json=REQ)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["jc"], {"combined_odds": "3.42", "gross_stake": "1000.00", "rebate": "130.00",
                                   "actual_payment": "870.00", "winning_payout": "3420.00"})
        for key in ("no_hedge", "immediate", "staged"):
            p = j["plans"][key]
            self.assertEqual([o["key"] for o in p["outcomes"]], ["W|W", "W|L", "L|W", "L|L"])
            for o in p["outcomes"]:  # net = payouts - turnover + rebates, rebate counted once
                self.assertEqual(D(o["net"]), D(o["payouts"]) - D(o["turnover"]) + D(o["rebates"]))
        nh = j["plans"]["no_hedge"]["outcomes"]
        self.assertEqual([o["net"] for o in nh], ["2550.00", "-870.00", "-870.00", "-870.00"])
        # staged plan at projected odds: H1 = 854, H2 = 1800 (conditional), worst case -37.65
        st = j["plans"]["staged"]
        stakes = {b["name"]: b for b in st["bets"]}
        self.assertEqual(stakes["Crown H1: against leg 1"]["stake"], "854.00")
        h2 = stakes["Crown H2: against leg 2 (staged)"]
        self.assertEqual((h2["stake"], h2["odds_source"], h2["conditional"]), ("1800.00", "projected", True))
        self.assertEqual(st["summary"]["worst"], "-37.65")
        self.assertFalse(st["summary"]["no_loss"])
        self.assertIn("LOSS POSSIBLE", st["summary"]["label"])
        self.assertEqual(j["recommended"], "staged")
        self.assertEqual(len(st["branches"]["leg1_win"]), 2)

    def test_restage_requires_actual_odds(self):
        body = dict(REQ, h1_stake="854", leg1_result="W")
        r = self.c.post("/api/restage", json=body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("ACTUAL", r.json()["detail"])

    def test_restage_actual_odds(self):
        body = dict(REQ, h1_stake="854", leg1_result="W", actual_crown_against_leg2=ACTUAL_100)
        j = self.c.post("/api/restage", json=body).json()
        self.assertEqual([o["net"] for o in j["outcomes"]], ["50.10", "50.10"])
        self.assertEqual(j["actual_odds_used"], "2")
        h2 = [b for b in j["bets"] if "H2" in b["name"]][0]
        self.assertEqual((h2["stake"], h2["odds_source"]), ("1710.00", "actual"))

    def test_restage_leg1_lost(self):
        body = dict(REQ, h1_stake="854", leg1_result="L")
        j = self.c.post("/api/restage", json=body).json()
        # -1000 + 130 + 854*0.95 + 854*0.025 = -37.35
        self.assertEqual([o["net"] for o in j["outcomes"]], ["-37.35", "-37.35"])

    def test_budget_editable(self):
        body = dict(REQ, settings={"crown_budget": "500"})
        j = self.c.post("/api/plan", json=body).json()
        for key in ("immediate", "staged"):
            self.assertLessEqual(D(j["plans"][key]["summary"]["crown_total_stake"]), D(500))

    def test_bad_input(self):
        r = self.c.post("/api/plan", json=dict(REQ, jc_stake="abc"))
        self.assertEqual(r.status_code, 422)

    def test_payout_cap_configurable(self):
        j = self.c.post("/api/plan", json=dict(REQ, settings={"jc_payout_cap": "3000"})).json()
        self.assertEqual(j["plans"]["no_hedge"]["outcomes"][0]["jc_payout"], "3000.00")

    def test_ledger_roundtrip_and_csv(self):
        entry = {"date": "2026-11-19", "description": "test", "jc_total_stake": "1000", "jc_rebate": "130",
                 "jc_actual_payment": "870", "crown_hedge_count": 2, "crown_total_stake": "2654",
                 "crown_rebate": "66.35", "final_pnl": "-37.65"}
        r = self.c.post("/api/ledger", json=entry)
        self.assertEqual(r.status_code, 200, r.text)
        rid = r.json()["id"]
        rows = self.c.get("/api/ledger").json()
        self.assertTrue(any(x["id"] == rid and x["final_pnl"] == "-37.65" for x in rows))
        csv = self.c.get("/api/ledger.csv")
        self.assertIn("text/csv", csv.headers["content-type"])
        self.assertIn("-37.65", csv.text)
        self.assertEqual(self.c.delete(f"/api/ledger/{rid}").status_code, 200)
        bad = dict(entry, final_pnl="x")
        self.assertEqual(self.c.post("/api/ledger", json=bad).status_code, 422)

    def test_ocr_stub(self):
        # V1: the M2 "501 not implemented" stub is now a real endpoint. A request without an
        # image is still rejected and never produces values (full OCR tests: test_ocr.py).
        r = self.c.post("/api/ocr")
        self.assertIn(r.status_code, (422, 501))
        self.assertNotIn("candidates", r.json())


if __name__ == "__main__":
    unittest.main()
