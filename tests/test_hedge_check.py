"""Mandatory hedge-market validation: Seattle Sounders vs Real Salt Lake regressions.

Team names are only identifiers; prices are TEST odds (not real quotes). The JC ticket lists
"Seattle Sounders" first, so margin = goals(Seattle) - goals(Real Salt Lake).
Every case checks the DRAW explicitly.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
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


# ------------------------------------------------------------------ Codex finding 1 on 2897142: bounded work
EXTREME = ("+1000000000.5", "-1000000000.5", "+200000.5", "-200000.5", "+10.5", "-10.25")


class BoundedComplexity(unittest.TestCase):
    def assert_fast_rejection(self, fn):
        import time
        t = time.perf_counter()
        with self.assertRaises(HedgeSpecError) as cm:
            fn()
        self.assertLess(time.perf_counter() - t, 0.5)
        return str(cm.exception)

    def test_extreme_crown_lines_rejected_before_enumeration(self):
        for line in EXTREME:
            for team in (SEA, RSL):
                with self.subTest(line=line, team=team):
                    msg = self.assert_fast_rejection(lambda: check_hedge(MATCH, JcSelection("team1"), hc(team, line)))
                    self.assertIn("outside the supported range", msg)

    def test_extreme_jc_lines_rejected(self):
        for jl in ("+1000000", "-1000000", "+11", "-11"):
            with self.subTest(jc_line=jl):
                msg = self.assert_fast_rejection(
                    lambda: check_hedge(MATCH, JcSelection("team1", "handicap", jl), hc(RSL, "+1.5")))
                self.assertIn("outside the supported range", msg)

    def test_malformed_huge_numbers_rejected_fast(self):
        for line in ("1e999999999", "+1e9", "999999999999999999999.5"):
            with self.subTest(line=line):
                self.assert_fast_rejection(lambda: check_hedge(MATCH, JcSelection("team1"), hc(RSL, line)))

    def test_enumeration_is_bounded_and_exact_inside_range(self):
        from orion.engine import hedge_check as H
        limit = 2 * (int(H.MAX_LINE) + 4) + 1
        for line in ("+0.5", "+9.5", "-9.75", "+10", "-10"):
            with self.subTest(line=line):
                r = check_hedge(MATCH, JcSelection("team1"), hc(RSL, line))
                outcomes = set(r.jc_wins_on) | set(r.hedge_must_win_on)  # disjoint, together = every margin
                self.assertLessEqual(len(outcomes), limit)
                self.assertIn(DRAW, outcomes)
        self.assertTrue(check_hedge(MATCH, JcSelection("team1"), hc(RSL, "+0.5")).valid)       # unchanged
        self.assertFalse(check_hedge(MATCH, JcSelection("team1"), hc(RSL, "+9.5")).valid)      # overlaps Seattle wins
        self.assertTrue(check_hedge(MATCH, JcSelection("team1", "handicap", "-9"), hc(RSL, "+9.5")).valid)


# ------------------------------------------------------------------ no invalid hedge reaches stake calculation or the ledger
class GateMatrix(unittest.TestCase):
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

    QUOTES = ([("handicap", team, line, None) for team in (SEA, RSL)
               for line in ("+0.5", "-0.5", "+0.25", "-0.25", "0", "+1", "-1", "+0.75", "+1.5", "-1.5", "0.5",
                            "+1000000000.5")]
              + [("moneyline", team, None, None) for team in (SEA, RSL, "Seattle")]
              + [("double_chance", team, None, "team_or_draw") for team in (SEA, RSL)]
              + [("double_chance", None, None, "either_team"), ("double_chance", None, None, None)])
    PICKS = [("team1", "1x2", None), ("draw", "1x2", None), ("team2", "1x2", None), ("team1", "handicap", "-1")]

    def test_every_invalid_combination_is_stopped_before_optimiser_and_ledger(self):
        from orion.api import ledger, service
        stats = {"valid": 0, "blocked": 0}
        for pick, jm, jl in self.PICKS:
            leg = dict(LEGS[0], jc_pick=pick, jc_market=jm, jc_line=jl)
            for market, team, line, dck in self.QUOTES:
                q = {"value": "0.95", "format": "hk", "market": market, "team": team, "line": line, "dc_kind": dck}
                try:
                    valid = check_hedge(MATCH, JcSelection(pick, jm, jl), CrownQuote(market, team, line, dck)).valid
                except HedgeSpecError:
                    valid = False
                with self.subTest(pick=pick, jc_line=jl, quote=q):
                    if valid:
                        stats["valid"] += 1
                        continue  # valid hedges are exercised end-to-end in ApiGate / existing suites
                    stats["blocked"] += 1
                    with mock.patch.object(service, "_optimize", side_effect=AssertionError("stake calculation reached")):
                        r = self.c.post("/api/plan", json=body(q, legs=[leg, LEGS[1]]))
                    self.assertEqual(r.status_code, 422, r.text)
                    # rejected either by the outcome-set gate or, earlier, by the existing
                    # "half-ball lines only" market check - both before any stake is computed
                    self.assertRegex(r.json()["detail"], "NO VALID HEDGE|is not supported")
                    settle = {"date": "2026-11-19", "legs": [leg, LEGS[1]], "jc_stake": "1000", "leg1_result": "L",
                              "leg2_result": "unsettled", "confirm_actual": True,
                              "crown_bets": [{"kind": "against_leg1", "stake": "854", "odds": q}]}
                    with mock.patch.object(ledger, "add_settled", side_effect=AssertionError("ledger write reached")):
                        r = self.c.post("/api/ledger/settle", json=settle)
                    self.assertEqual(r.status_code, 422, r.text)
                    self.assertRegex(r.json()["detail"], "NO VALID HEDGE|is not supported")
        self.assertGreater(stats["blocked"], 80)
        self.assertGreater(stats["valid"], 5)
        self.assertEqual(self.c.get("/api/ledger").json(), [])

    def test_extreme_lines_via_check_endpoint_are_controlled(self):
        import time
        for line in ("+1000000000.5", "-1000000000.5"):
            with self.subTest(line=line):
                t = time.perf_counter()
                r = self.c.post("/api/hedge/check", json={"leg": LEGS[0], "quote": {
                    "value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": line}})
                self.assertLess(time.perf_counter() - t, 2)
                self.assertEqual(r.status_code, 422)
                self.assertIn("outside the supported range", r.json()["detail"])
        r = self.c.post("/api/hedge/check", json={"leg": dict(LEGS[0], jc_market="handicap", jc_line="-1000000"),
                                                  "quote": {"value": "0.95", "format": "hk", "market": "handicap",
                                                            "team": RSL, "line": "+1.5"}})
        self.assertEqual(r.status_code, 422)


# ------------------------------------------------------------------ Codex finding on 3d1750e: exponent / overflow lines
class ExponentAndOverflowLines(unittest.TestCase):
    """Signed exponential JC lines (e.g. "+1e1000000") used to be converted with int() before
    the range check, hanging validation. A regression here must FAIL, not hang the suite, so
    the core case runs in a subprocess with a timeout."""

    def test_signed_exponential_jc_line_rejected_in_bounded_time(self):
        import subprocess
        import sys
        code = "\n".join([
            "from orion.engine.hedge_check import *",
            "m = Match('Seattle Sounders', 'Real Salt Lake')",
            "for jl in ('+1e1000000', '-1e1000000'):",
            "    try:",
            "        check_hedge(m, JcSelection('team1', 'handicap', jl), CrownQuote('handicap', 'Real Salt Lake', '+1.5'))",
            "        print('ACCEPTED', jl)",
            "    except HedgeSpecError:",
            "        print('REJECTED', jl)",
        ])
        root = str(Path(__file__).resolve().parents[1])
        out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=20)
        self.assertEqual(out.stdout.split(), ["REJECTED", "+1e1000000", "REJECTED", "-1e1000000"], out.stderr)

    def test_non_plain_jc_lines_rejected_fast(self):
        import time
        for jl in ("+1E5", "1e9", "+inf", "-Infinity", "NaN", "+1_000", "+１", "+1000000000000000", "+1.0", " "):
            with self.subTest(jc_line=jl):
                t = time.perf_counter()
                with self.assertRaises(HedgeSpecError):
                    check_hedge(MATCH, JcSelection("team1", "handicap", jl), hc(RSL, "+1.5"))
                self.assertLess(time.perf_counter() - t, 0.5)
        self.assertTrue(check_hedge(MATCH, JcSelection("team1", "handicap", "-1"), hc(RSL, "+1.5")).valid)
        self.assertTrue(check_hedge(MATCH, JcSelection("team1", "handicap", "0"), hc(RSL, "+0.5")).valid)

    def test_crown_exponential_and_huge_lines_return_controlled_422_everywhere(self):
        tmp = tempfile.mkdtemp()
        try:
            with mock.patch.dict(os.environ, {"ORION_HOME": tmp}):
                from orion.api.main import app
                c = TestClient(app, raise_server_exceptions=False)
                huge = "+" + "9" * 1_000_005 + ".5"
                for line in ("+1e1000000", "-1e1000000", "+1E3", huge):
                    q = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": line}
                    settle = {"date": "2026-11-19", "legs": LEGS, "jc_stake": "1000", "leg1_result": "L",
                              "leg2_result": "unsettled", "confirm_actual": True,
                              "crown_bets": [{"kind": "against_leg1", "stake": "854", "odds": q}]}
                    for ep, payload in (("/api/plan", body(q)), ("/api/hedge/check", {"leg": LEGS[0], "quote": q}),
                                        ("/api/ledger/settle", settle)):
                        with self.subTest(line=line[:12], endpoint=ep):
                            r = c.post(ep, json=payload)
                            self.assertEqual(r.status_code, 422, r.text[:200])  # never a 500
                            self.assertIn("NO VALID HEDGE", r.json()["detail"])
                            self.assertLess(len(r.text), 600)  # submitted value is not echoed in full
                leg = dict(LEGS[0], jc_market="handicap", jc_line="+1e1000000")
                q = {"value": "0.95", "format": "hk", "market": "handicap", "team": RSL, "line": "+1.5"}
                for ep, payload in (("/api/plan", body(q, legs=[leg, LEGS[1]])),
                                    ("/api/hedge/check", {"leg": leg, "quote": q})):
                    with self.subTest(jc_line="+1e1000000", endpoint=ep):
                        r = c.post(ep, json=payload)
                        self.assertEqual(r.status_code, 422)
                        self.assertIn("NO VALID HEDGE", r.json()["detail"])
                self.assertEqual(c.get("/api/ledger").json(), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
