"""Mandatory hedge-market validation: Seattle Sounders vs Real Salt Lake regressions.

Team names are only identifiers; prices are TEST odds (not real quotes). The JC ticket lists
"Seattle Sounders" first, so margin = goals(Seattle) - goals(Real Salt Lake).
Every case checks the DRAW explicitly.
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from orion.engine.hedge_check import CrownQuote, HedgeSpecError, JcSelection, Match, check_hedge

SEA, RSL = "Seattle Sounders", "Real Salt Lake"
MATCH = Match(SEA, RSL)
DRAW = "draw"


def hc(team, line):
    return CrownQuote("handicap", team=team, line=line)


def dc(team=None, kind="team_or_draw"):
    return CrownQuote("double_chance", team=team, dc_kind=kind)


def win(team):
    return CrownQuote("moneyline", team=team)


class OutcomeSets(unittest.TestCase):
    def test_jc_outcome_sets_include_draw_correctly(self):
        r = check_hedge(MATCH, JcSelection("team1"), hc(RSL, "+0.5"))
        self.assertIn(f"{SEA} wins by 1", r.jc_wins_on)
        self.assertNotIn(DRAW, r.jc_wins_on)                 # JC "Seattle win" LOSES on a draw
        self.assertIn(DRAW, r.hedge_must_win_on)             # so the hedge must WIN on a draw
        self.assertIn(f"{RSL} wins by 1", r.hedge_must_win_on)
        self.assertEqual(check_hedge(MATCH, JcSelection("draw"), dc(kind="either_team")).jc_wins_on, [DRAW])


class SeattleWinJcPick(unittest.TestCase):
    """JC pick: Seattle Sounders to win (1X2). Complement: draw or Real Salt Lake win."""
    sel = JcSelection("team1")

    def assert_valid(self, q):
        r = check_hedge(MATCH, self.sel, q)
        self.assertTrue(r.valid, r.failures)
        self.assertIn(DRAW, r.hedge_wins_on)
        return r

    def assert_invalid(self, q, draw_reason=None):
        r = check_hedge(MATCH, self.sel, q)
        self.assertFalse(r.valid)
        self.assertIn("NO VALID HEDGE", r.verdict)
        if draw_reason:
            draw = [f for f in r.failures if f.startswith("draw:")]
            self.assertTrue(draw and draw_reason in draw[0], r.failures)
        return r

    def test_valid_real_salt_lake_plus_half(self):
        self.assert_valid(hc(RSL, "+0.5"))

    def test_valid_real_salt_lake_or_draw(self):
        self.assert_valid(dc(RSL))

    def test_rsl_quarter_line_half_wins_on_draw(self):
        self.assert_invalid(hc(RSL, "+0.25"), "HALF-WINS")

    def test_rsl_level_ball_pushes_on_draw(self):
        self.assert_invalid(hc(RSL, "0"), "PUSHES")

    def test_rsl_wrong_sign_loses_on_draw(self):
        self.assert_invalid(hc(RSL, "-0.5"), "LOSES")

    def test_rsl_1x2_win_loses_on_draw(self):
        self.assert_invalid(win(RSL), "LOSES")

    def test_same_direction_seattle_minus_half_rejected(self):
        r = self.assert_invalid(hc(SEA, "-0.5"))
        self.assertTrue(any(f.startswith(f"{SEA} wins by 1") and "must LOSE" in f for f in r.failures))

    def test_seattle_plus_half_rejected(self):  # e.g. a quote misread as "the other team +0.5"
        self.assert_invalid(hc(SEA, "+0.5"))

    def test_seattle_or_draw_rejected(self):
        self.assert_invalid(dc(SEA))

    def test_either_team_rejected(self):
        self.assert_invalid(dc(kind="either_team"), "LOSES")

    def test_rsl_plus_one_and_a_half_overlaps_seattle_win_by_one(self):
        r = self.assert_invalid(hc(RSL, "+1.5"))
        self.assertTrue(any(f.startswith(f"{SEA} wins by 1") for f in r.failures))


class DrawJcPick(unittest.TestCase):
    """JC pick: draw. Complement: either team wins."""
    sel = JcSelection("draw")

    def test_only_either_team_is_valid(self):
        r = check_hedge(MATCH, self.sel, dc(kind="either_team"))
        self.assertTrue(r.valid, r.failures)
        self.assertNotIn(DRAW, r.hedge_wins_on)

    def test_single_team_markets_rejected(self):
        for q in (hc(RSL, "+0.5"), hc(SEA, "+0.5"), hc(RSL, "-0.5"), win(RSL), win(SEA), dc(RSL), dc(SEA)):
            with self.subTest(q=q):
                self.assertFalse(check_hedge(MATCH, self.sel, q).valid)


class RealSaltLakeWinJcPick(unittest.TestCase):
    """JC pick: Real Salt Lake to win. Complement: draw or Seattle win."""
    sel = JcSelection("team2")

    def test_valid(self):
        for q in (hc(SEA, "+0.5"), dc(SEA)):
            with self.subTest(q=q):
                r = check_hedge(MATCH, self.sel, q)
                self.assertTrue(r.valid, r.failures)
                self.assertIn(DRAW, r.hedge_wins_on)

    def test_invalid(self):
        for q in (hc(RSL, "+0.5"), hc(SEA, "+0.25"), hc(SEA, "0"), win(SEA)):
            with self.subTest(q=q):
                self.assertFalse(check_hedge(MATCH, self.sel, q).valid)


class JcHandicapPick(unittest.TestCase):
    """JC 让球: Seattle -1, pick Seattle (wins only if Seattle wins by 2+)."""
    sel = JcSelection("team1", "handicap", "-1")

    def test_rsl_plus_one_and_a_half_is_exact_complement(self):
        r = check_hedge(MATCH, self.sel, hc(RSL, "+1.5"))
        self.assertTrue(r.valid, r.failures)
        self.assertIn(DRAW, r.hedge_wins_on)
        self.assertIn(f"{SEA} wins by 1", r.hedge_wins_on)

    def test_rsl_plus_half_misses_seattle_by_one(self):
        r = check_hedge(MATCH, self.sel, hc(RSL, "+0.5"))
        self.assertFalse(r.valid)
        self.assertTrue(any(f.startswith(f"{SEA} wins by 1") for f in r.failures))

    def test_jc_line_must_be_signed_whole_number(self):
        for bad in ("1", "-0.5", "", None):
            with self.subTest(bad=bad), self.assertRaises(HedgeSpecError):
                check_hedge(MATCH, JcSelection("team1", "handicap", bad), hc(RSL, "+1.5"))


class QuoteMustBeExplicit(unittest.TestCase):
    def test_unsigned_line_rejected(self):
        with self.assertRaises(HedgeSpecError):
            check_hedge(MATCH, JcSelection("team1"), hc(RSL, "0.5"))

    def test_team_must_be_one_of_the_two(self):
        for team in ("Seattle", "Seattle Reign", "home", "away", "", None):
            with self.subTest(team=team), self.assertRaises(HedgeSpecError):
                check_hedge(MATCH, JcSelection("team1"), hc(team, "+0.5"))

    def test_name_matching_is_exact_except_case_and_spacing(self):
        self.assertTrue(check_hedge(MATCH, JcSelection("team1"), hc("  real   salt lake ", "+0.5")).valid)

    def test_crown_listing_order_is_irrelevant(self):
        # Crown may list Real Salt Lake first (or call it "home"): only the named team + sign matter.
        flipped = Match(RSL, SEA)  # a ticket that lists RSL first, pick = Seattle (team2)
        self.assertTrue(check_hedge(flipped, JcSelection("team2"), hc(RSL, "+0.5")).valid)
        self.assertFalse(check_hedge(flipped, JcSelection("team2"), hc(SEA, "+0.5")).valid)


# ------------------------------------------------------------------ API: no stake without a valid hedge
LEGS = [{"match": f"{SEA} v {RSL}", "selection": "home win", "jc_odds": "1.80",
         "team1": SEA, "team2": RSL, "jc_pick": "team1"},
        {"match": "Team C v Team D", "selection": "C win", "jc_odds": "1.90",
         "team1": "Team C", "team2": "Team D", "jc_pick": "team1"}]
LEG2_HEDGE = {"value": "0.90", "format": "hk", "market": "double_chance", "dc_kind": "team_or_draw", "team": "Team D"}


def body(q1, **kw):
    b = {"legs": LEGS, "jc_stake": "1000", "crown_against_leg1": q1, "crown_against_leg2": LEG2_HEDGE}
    b.update(kw)
    return b


class ApiGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = mock.patch.dict(os.environ, {"ORION_HOME": cls.tmp})
        cls._env.start()
        from orion.api.main import app
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_valid_rsl_plus_half_plans(self):
        q = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.5"}
        r = self.c.post("/api/plan", json=body(q))
        self.assertEqual(r.status_code, 200, r.text)

    def test_invalid_hedges_return_no_valid_hedge_and_no_stake(self):
        bad = [
            {"value": "0.95", "format": "hk", "market": "handicap", "team": SEA, "line": "-0.5"},  # same direction
            {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "-0.5"},  # wrong sign
            {"value": "0.95", "format": "hk", "market": "moneyline", "team": RSL},                  # loses on draw
            {"value": "0.95", "format": "hk", "market": "double_chance", "dc_kind": "team_or_draw", "team": SEA},
        ]
        for q in bad:
            with self.subTest(q=q):
                r = self.c.post("/api/plan", json=body(q))
                self.assertEqual(r.status_code, 422)
                self.assertIn("NO VALID HEDGE", r.json()["detail"])
                self.assertNotIn("plans", r.json())

    def test_missing_team_or_pick_is_refused(self):
        q = {"value": "0.95", "format": "hk", "market": "handicap", "line": "+0.5"}  # no team
        r = self.c.post("/api/plan", json=body(q))
        self.assertEqual(r.status_code, 422)
        self.assertIn("NO VALID HEDGE", r.json()["detail"])
        legs = [dict(LEGS[0], jc_pick=None), LEGS[1]]
        good = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.5"}
        r = self.c.post("/api/plan", json=body(good, legs=legs))
        self.assertEqual(r.status_code, 422)
        self.assertIn("JC pick", r.json()["detail"])

    def test_free_text_home_away_words_are_ignored(self):
        q = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.5"}
        for text in ("home win", "away win", "主胜", "客胜", ""):
            legs = [dict(LEGS[0], selection=text, match=f"{RSL} (home) v {SEA} (away)"), LEGS[1]]
            with self.subTest(text=text):
                self.assertEqual(self.c.post("/api/plan", json=body(q, legs=legs)).status_code, 200)

    def test_restage_and_settlement_are_gated_too(self):
        bad2 = dict(LEG2_HEDGE, team="Team C")  # "Team C or draw" vs JC pick Team C win
        good1 = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.5"}
        r = self.c.post("/api/restage", json=body(good1, h1_stake="854", leg1_result="W", actual_crown_against_leg2=bad2))
        self.assertEqual(r.status_code, 422)
        self.assertIn("NO VALID HEDGE", r.json()["detail"])
        settle = {"date": "2026-11-19", "legs": LEGS, "jc_stake": "1000", "leg1_result": "L",
                  "leg2_result": "unsettled", "confirm_actual": True,
                  "crown_bets": [{"kind": "against_leg1", "stake": "854",
                                  "odds": dict(good1, team=SEA, line="-0.5")}]}
        r = self.c.post("/api/ledger/settle", json=settle)
        self.assertEqual(r.status_code, 422)
        self.assertIn("NO VALID HEDGE", r.json()["detail"])
        self.assertEqual(self.c.get("/api/ledger").json(), [])

    def test_check_endpoint_reports_draw(self):
        r = self.c.post("/api/hedge/check", json={"leg": LEGS[0], "quote": {
            "value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.25"}}).json()
        self.assertFalse(r["valid"])
        self.assertTrue(any(f.startswith("draw:") and "HALF-WINS" in f for f in r["failures"]))
        r = self.c.post("/api/hedge/check", json={"leg": LEGS[0], "quote": {
            "value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+0.5"}}).json()
        self.assertTrue(r["valid"])
        self.assertIn("draw", r["hedge_wins_on"])


if __name__ == "__main__":
    unittest.main()
