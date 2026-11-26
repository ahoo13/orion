"""Issue #5 MVP-A: JC source adapter, basketball hedge validation, ranked single/parlay planner.

JC data: tests/fixtures/jc_*_recorded_20261119.json are REAL responses of the public
sporttery.cn calculator API recorded on 2026-11-19 (not invented). Crown prices below are
TEST values (Crown is never fetched).
"""
import json
import os
import shutil
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from orion.api import workstation as W
from orion.engine.hedge_check import CrownQuote, HedgeSpecError, JcSelection, Match, check_hedge
from orion.sources import jc as JC

FIX = Path(__file__).parent / "fixtures"
NOW = "2026-11-19T07:30:00+00:00"


def recorded(sport):
    return json.loads((FIX / f"jc_{sport}_recorded_20261119.json").read_text(encoding="utf-8"))


FB = JC.parse("football", recorded("football"))["fixtures"]
BB = JC.parse("basketball", recorded("basketball"))["fixtures"]


def leg(f, code, pick, crown=None, **over):
    m = next(x for x in f["markets"] if x["code"] == code)
    s = next(x for x in m["selections"] if x["pick"] == pick)
    d = dict(fixture_id=f["id"], sport=f["sport"], num=f["num"], league=f["league"], kickoff=f["kickoff"],
             home=f["home"], away=f["away"], market_code=code, market_kind=m["kind"], line=m["line"], pick=pick,
             jc_odds=s["odds"], jc_updated=m["updated"], single=m["single"], parlay=m["parlay"],
             crown=None if crown is None else W.WsCrown(**{"entered_at": NOW, "format": "hk", **crown}))
    d.update(over)
    return W.WsLeg(**d)


def away_or_draw(f, price="0.95"):
    return {"market": "double_chance", "dc_kind": "team_or_draw", "team": f["away"], "value": price}


def had_legs(n):
    fs = [f for f in FB if any(m["code"] == "HAD" for m in f["markets"])][:n]
    return [leg(f, "HAD", "team1", away_or_draw(f)) for f in fs], fs


def rank(legs, **st):
    return W.rank(W.RankRequest(legs=legs, settings=W.WsSettings(**st), now=NOW))


# ------------------------------------------------------------------ source adapter
class JcAdapter(unittest.TestCase):
    def test_parse_recorded_football(self):
        d = JC.parse("football", recorded("football"))
        self.assertEqual(d["count"], 12)
        self.assertEqual(d["source_updated"], "2026-11-19 15:03:54")
        f = d["fixtures"][0]
        self.assertEqual(f["kickoff"], "2026-11-20 06:30:00")
        had = next(m for m in f["markets"] if m["code"] == "HAD")
        hhad = next(m for m in f["markets"] if m["code"] == "HHAD")
        self.assertEqual([s["odds"] for s in had["selections"]], ["2.76", "3.23", "2.14"])
        self.assertEqual((hhad["line"], hhad["kind"]), ("+1", "handicap"))
        self.assertEqual(had["updated"], "2026-11-19 15:03:48")          # source timestamp kept verbatim
        self.assertEqual((had["single"], had["parlay"]), (False, True))   # from poolList flags
        missing = [x for x in d["fixtures"] if not any(m["code"] == "HAD" for m in x["markets"])]
        self.assertEqual(len(missing), 1)                                  # not offered -> not invented

    def test_parse_recorded_basketball(self):
        d = JC.parse("basketball", recorded("basketball"))
        self.assertEqual(d["count"], 8)
        f = d["fixtures"][0]
        codes = {m["code"]: m for m in f["markets"]}
        self.assertEqual(set(codes), {"MNL", "HDC", "HILO"})
        self.assertEqual([s["pick"] for s in codes["MNL"]["selections"]], ["team1", "team2"])  # no draw
        self.assertEqual(codes["HDC"]["line"], "+4.5")
        self.assertEqual([s["pick"] for s in codes["HILO"]["selections"]], ["over", "under"])

    def test_feed_keeps_last_good_snapshot_marked_stale_and_never_invents(self):
        clock = [1000.0]
        calls = {"n": 0}

        def fetch(url):
            calls["n"] += 1
            if calls["n"] == 1:
                return recorded("football")
            raise OSError("network down")
        feed = JC.JcFeed(fetch=fetch, clock=lambda: clock[0])
        a = feed.get("football")
        self.assertEqual((a["status"], a["count"], a["error"]), ("ok", 12, None))
        clock[0] += 5
        self.assertEqual(feed.get("football", refresh=True)["count"], 12)  # rate-limited: no refetch
        self.assertEqual(calls["n"], 1)
        clock[0] += JC.STALE_AFTER + 1
        b = feed.get("football", refresh=True)
        self.assertEqual(b["status"], "stale")
        self.assertIn("network down", b["error"])
        self.assertEqual(b["count"], 12)                       # last good data, clearly marked
        self.assertEqual(b["source_updated"], "2026-11-19 15:03:54")

    def test_feed_with_no_data_is_unavailable_and_empty(self):
        feed = JC.JcFeed(fetch=lambda u: (_ for _ in ()).throw(OSError("dns")), clock=lambda: 1.0)
        r = feed.get("basketball")
        self.assertEqual((r["status"], r["count"], r["fixtures"]), ("unavailable", 0, []))

    def test_missing_or_malformed_collections_preserve_last_good_snapshot(self):
        for value in ({}, {"matchInfoList": {}}, {"matchInfoList": None},
                      {"matchInfoList": [{}]}, {"matchInfoList": [{"subMatchList": {}}]},
                      {"matchInfoList": [{"subMatchList": None}]}):
            with self.subTest(value=value):
                replies = iter([recorded("football"), {"success": True, "value": value}])
                clock = iter([1000, 1000 + JC.MIN_INTERVAL])
                feed = JC.JcFeed(fetch=lambda _: next(replies), clock=lambda: next(clock))
                good = feed.get("football")
                failed = feed.get("football", refresh=True)
                self.assertEqual(failed["status"], "stale")
                self.assertEqual(failed["fixtures"], good["fixtures"])
                self.assertEqual(failed["fetched_at"], good["fetched_at"])
                self.assertIn("must be a list", failed["error"])

    def test_explicit_empty_collections_replace_previous_schedule(self):
        for days in ([], [{"subMatchList": []}]):
            with self.subTest(days=days):
                replies = iter([recorded("football"), {"success": True, "value": {"matchInfoList": days}}])
                clock = iter([1000, 1000 + JC.MIN_INTERVAL])
                feed = JC.JcFeed(fetch=lambda _: next(replies), clock=lambda: next(clock))
                self.assertGreater(feed.get("football")["count"], 0)
                empty = feed.get("football", refresh=True)
                self.assertEqual((empty["status"], empty["fixtures"], empty["error"]), ("ok", [], None))

    def test_source_failure_payload_rejected(self):
        with self.assertRaises(ValueError):
            JC.parse("football", {"success": False, "errorCode": "500", "errorMessage": "x"})


# ------------------------------------------------------------------ basketball hedge validation
class BasketballHedges(unittest.TestCase):
    m = Match("Illawarra Hawks", "Adelaide 36ers", "basketball")

    def test_moneyline_has_no_draw(self):
        r = check_hedge(self.m, JcSelection("team1"), CrownQuote("moneyline", "Adelaide 36ers"))
        self.assertTrue(r.valid)
        self.assertNotIn("draw", r.hedge_wins_on + r.jc_wins_on)
        with self.assertRaises(HedgeSpecError):
            check_hedge(self.m, JcSelection("draw"), CrownQuote("moneyline", "Adelaide 36ers"))

    def test_spread_side_sign_and_push(self):
        sel = JcSelection("team1", "handicap", "+4.5")
        self.assertTrue(check_hedge(self.m, sel, CrownQuote("handicap", "Adelaide 36ers", "-4.5")).valid)
        self.assertFalse(check_hedge(self.m, sel, CrownQuote("handicap", "Adelaide 36ers", "+4.5")).valid)  # sign
        self.assertFalse(check_hedge(self.m, sel, CrownQuote("handicap", "Illawarra Hawks", "-4.5")).valid)  # side
        r = check_hedge(self.m, sel, CrownQuote("handicap", "Adelaide 36ers", "-4"))
        self.assertTrue(any("PUSHES" in f for f in r.failures))

    def test_totals(self):
        sel = JcSelection("over", "total", "+197.5")
        self.assertTrue(check_hedge(self.m, sel, CrownQuote("total", line="197.5", side="under")).valid)
        self.assertFalse(check_hedge(self.m, sel, CrownQuote("total", line="197.5", side="over")).valid)
        r = check_hedge(self.m, sel, CrownQuote("total", line="198", side="under"))
        self.assertTrue(any("PUSHES" in f for f in r.failures))

    def test_mixed_variables_and_bad_lines_rejected(self):
        for sel, q in [(JcSelection("over", "total", "+197.5"), CrownQuote("moneyline", "Adelaide 36ers")),
                       (JcSelection("team1"), CrownQuote("total", line="197.5", side="under")),
                       (JcSelection("team1"), CrownQuote("double_chance", "Adelaide 36ers", dc_kind="team_or_draw")),
                       (JcSelection("team1", "handicap", "+4"), CrownQuote("handicap", "Adelaide 36ers", "-4.5")),
                       (JcSelection("team1", "handicap", "+1e9"), CrownQuote("handicap", "Adelaide 36ers", "-4.5")),
                       (JcSelection("over", "total", "+9999.5"), CrownQuote("total", line="197.5", side="under")),
                       (JcSelection("over", "total", "+197.5"), CrownQuote("total", line="1e9", side="under"))]:
            with self.subTest(sel=sel, q=q), self.assertRaises(HedgeSpecError):
                check_hedge(self.m, sel, q)

    def test_football_totals_not_supported(self):
        with self.assertRaises(HedgeSpecError):
            check_hedge(Match("A", "B"), JcSelection("over", "total", "+2.5"), CrownQuote("total", line="2.5", side="under"))


# ------------------------------------------------------------------ ranked planner
class Planner(unittest.TestCase):
    def test_ranked_by_worst_case_and_outcome_pnl_consistent(self):
        legs, _ = had_legs(4)
        r = rank(legs)
        plans = r["guaranteed"] + r["conditional"]
        self.assertEqual(r["candidates"], 10)  # C(4,2) + C(4,3)
        worsts = [D(p["worst"]) for p in r["conditional"]]
        self.assertEqual(worsts, sorted(worsts, reverse=True))
        self.assertGreater(len(worsts), 0)
        for p in plans:
            self.assertEqual(p["worst"], min((o["net"] for o in p["outcomes"]), key=D))
            for o in p["outcomes"]:
                self.assertLessEqual(abs(D(o["net"]) - (D(o["payouts"]) - D(o["turnover"]) + D(o["rebates"]))), D("0.015"))
            self.assertEqual(len(p["outcomes"]), p["n_legs"] + 1)  # each first-loss leg + all win

    def test_staged_hedges_only_after_earlier_legs_win(self):
        legs, _ = had_legs(2)
        result = rank(legs)
        self.assertEqual(result["guaranteed"], [])
        p = result["conditional"][0]
        self.assertGreater(D(p["worst"]), 0)
        self.assertTrue(any("预估赔率" in flag for flag in p["flags"]))
        self.assertEqual(p["hedges"][0]["when"], "placed now")
        self.assertIn("only after legs 1-1 have won", p["hedges"][1]["when"])
        first_loss = next(o for o in p["outcomes"] if o["outcome"] == "Leg 1 loses")
        self.assertEqual([b["bet"] for b in first_loss["bets"]], ["JC 2-leg parlay", "Crown hedge 1"])  # hedge 2 never placed

    def test_invalid_hedge_never_reaches_optimiser(self):
        legs, fs = had_legs(3)
        bad = leg(fs[1], "HAD", "team1", {"market": "double_chance", "dc_kind": "team_or_draw", "team": fs[1]["home"], "value": "0.95"})
        with mock.patch.object(W, "optimize", wraps=W.optimize) as opt:
            r = rank([legs[0], bad, legs[2]])
        self.assertEqual([x["status"] for x in r["legs"]], ["ok", "no_valid_hedge", "ok"])
        self.assertIn("NO VALID HEDGE", r["legs"][1]["reasons"][0])
        for call in opt.call_args_list:
            bets = call.args[0]
            self.assertNotIn(fs[1]["home"], json.dumps([b.name for b in bets]))
        for p in r["guaranteed"] + r["conditional"]:
            self.assertNotIn(fs[1]["id"], p["id"])

    def test_reversed_team_and_sign_rejected(self):
        f = next(x for x in FB if any(m["code"] == "HHAD" for m in x["markets"]))
        # JC HHAD line applies to the HOME team; "+1" home pick team1 wins if home wins or draws... exact sets
        good = leg(f, "HAD", "team1", {"market": "handicap", "team": f["away"], "line": "+0.5", "value": "0.9"})
        rev_team = leg(f, "HAD", "team1", {"market": "handicap", "team": f["home"], "line": "+0.5", "value": "0.9"})
        rev_sign = leg(f, "HAD", "team1", {"market": "handicap", "team": f["away"], "line": "-0.5", "value": "0.9"})
        now = W.datetime.fromisoformat(NOW)
        self.assertEqual(W.leg_check(good, now, 10)["status"], "ok")
        self.assertEqual(W.leg_check(rev_team, now, 10)["status"], "no_valid_hedge")
        self.assertEqual(W.leg_check(rev_sign, now, 10)["status"], "no_valid_hedge")

    def test_draw_pick_needs_either_team(self):
        f = next(x for x in FB if any(m["code"] == "HAD" for m in x["markets"]))
        now = W.datetime.fromisoformat(NOW)
        ok = leg(f, "HAD", "draw", {"market": "double_chance", "dc_kind": "either_team", "value": "0.3"})
        bad = leg(f, "HAD", "draw", away_or_draw(f))
        self.assertEqual(W.leg_check(ok, now, 10)["status"], "ok")
        self.assertEqual(W.leg_check(bad, now, 10)["status"], "no_valid_hedge")

    def test_jc_handicap_whole_line_and_crown_push_rejected(self):
        f = next(x for x in FB if any(m["code"] == "HHAD" and m["line"] == "+1" for m in x["markets"]))
        now = W.datetime.fromisoformat(NOW)
        # JC HHAD home +1, pick home: wins when margin + 1 > 0, i.e. home wins OR draws.
        # Exact complement = away wins by 1 or more = "away -0.5".
        ok = leg(f, "HHAD", "team1", {"market": "handicap", "team": f["away"], "line": "-0.5", "value": "0.9"})
        misses_by_one = leg(f, "HHAD", "team1", {"market": "handicap", "team": f["away"], "line": "-1.5", "value": "0.9"})
        push = leg(f, "HHAD", "team1", {"market": "handicap", "team": f["away"], "line": "-1", "value": "0.9"})
        self.assertEqual(W.leg_check(ok, now, 10)["status"], "ok")
        self.assertEqual(W.leg_check(misses_by_one, now, 10)["status"], "no_valid_hedge")
        self.assertEqual(W.leg_check(push, now, 10)["status"], "no_valid_hedge")

    def test_single_vs_parlay_eligibility(self):
        legs, fs = had_legs(3)
        r = rank(legs, include_singles=True)
        self.assertFalse(any(p["type"] == "single" for p in r["guaranteed"] + r["conditional"]))  # recorded pools: parlay only
        single_ok = [l.model_copy(update={"single": True}) for l in legs]
        r = rank(single_ok, include_singles=True, max_legs=2)
        self.assertTrue(any(p["type"] == "single" for p in r["guaranteed"] + r["conditional"]))
        no_parlay = [l.model_copy(update={"parlay": False, "single": True}) for l in legs]
        r = rank(no_parlay)
        self.assertFalse(any(p["type"] == "parlay" for p in r["guaranteed"] + r["conditional"]))

    def test_single_uses_single_rebate_parlay_uses_parlay_rebate(self):
        legs, _ = had_legs(2)
        sl = [l.model_copy(update={"single": True}) for l in legs]
        base = rank(sl, max_legs=2, exact_top=20)
        changed = rank(sl, max_legs=2, exact_top=20, jc_single_football={"rate": "0.03", "eligibility": "all", "timing": "upfront"})
        pick = lambda r, t: sorted([p for p in r["guaranteed"] + r["conditional"] if p["type"] == t], key=lambda p: p["id"])
        for a, b in zip(pick(base, "single"), pick(changed, "single")):
            self.assertEqual(D(a["worst"]) - D(b["worst"]), D("70.00"))  # 1000 x (10% - 3%)
        for a, b in zip(pick(base, "parlay"), pick(changed, "parlay")):
            self.assertEqual(a["worst"], b["worst"])                     # parlay rate untouched

    def test_rebate_change_reorders_and_recalculates(self):
        legs, _ = had_legs(2)
        a = rank(legs)["conditional"][0]
        b = rank(legs, jc_parlay_football={"rate": "0.05", "eligibility": "all", "timing": "upfront"})["conditional"][0]
        self.assertEqual(D(a["worst"]) - D(b["worst"]), D("80.00"))  # 1000 x (13% - 5%)

    def test_expiry_boundary_and_source_failure_exclude_leg_before_pricing(self):
        legs, _ = had_legs(2)
        def quoted_at(t):
            return legs[1].model_copy(update={"crown": legs[1].crown.model_copy(update={"entered_at": t})})
        self.assertEqual(rank([legs[0], quoted_at("2026-11-19T07:20:00.001Z")])["candidates"], 1)
        for bad in (quoted_at("2026-11-19T07:20:00Z"), quoted_at("invalid"), quoted_at(None),
                    quoted_at("2026-11-19T07:20:00"), legs[1].model_copy(update={"jc_status": "stale"})):
            with self.subTest(bad=bad), mock.patch.object(W, "optimize") as optimize:
                result = rank([legs[0], bad])
                self.assertEqual(result["legs"][1]["status"], "stale")
                self.assertEqual((result["guaranteed"], result["conditional"], result["candidates"]), ([], [], 0))
                optimize.assert_not_called()

    def test_kickoff_overlap_is_conditional(self):
        same_time = [f for f in FB if f["kickoff"] == "2026-11-20 08:30:00" and any(m["code"] == "HAD" for m in f["markets"])][:2]
        legs = [leg(f, "HAD", "team1", away_or_draw(f)) for f in same_time]
        r = rank(legs)
        self.assertEqual(r["guaranteed"], [])
        self.assertTrue(any("starts before" in x for x in r["conditional"][0]["flags"]))

    def test_unconfirmed_ocr_and_missing_quote(self):
        legs, fs = had_legs(2)
        ocr = legs[0].model_copy(update={"crown": legs[0].crown.model_copy(update={"source": "ocr", "confirmed": False})})
        none = legs[1].model_copy(update={"crown": None})
        r = rank([ocr, none])
        self.assertEqual([x["status"] for x in r["legs"]], ["invalid", "needs_crown"])
        self.assertEqual(r["candidates"], 0)

    def test_one_pick_per_fixture_and_settings_validation(self):
        legs, _ = had_legs(1)
        with self.assertRaises(W.WsError):
            rank([legs[0], legs[0]])
        with self.assertRaises(W.WsError):
            rank(legs, min_legs=4, max_legs=3)
        with self.assertRaises(W.WsError):
            rank(legs, jc_payout_cap="0")

    def test_basketball_parlay_from_recorded_data(self):
        f1, f2 = BB[1], BB[2]
        l1 = leg(f1, "HDC", "team1", {"market": "handicap", "team": f1["away"],
                                      "line": ("-" if next(m for m in f1["markets"] if m["code"] == "HDC")["line"].startswith("+") else "+")
                                      + next(m for m in f1["markets"] if m["code"] == "HDC")["line"][1:], "value": "0.95"})
        l2 = leg(f2, "HILO", "over", {"market": "total", "side": "under",
                                      "line": next(m for m in f2["markets"] if m["code"] == "HILO")["line"].lstrip("+"), "value": "0.95"})
        r = rank([l1, l2])
        self.assertEqual([x["status"] for x in r["legs"]], ["ok", "ok"])
        plans = r["guaranteed"] + r["conditional"]
        self.assertTrue(plans and all(p["sport"] == "basketball" for p in plans))
        self.assertFalse(any(o["outcome"] == "draw" for p in plans for o in p["outcomes"]))


# ------------------------------------------------------------------ API
class WorkstationApi(unittest.TestCase):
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

    def test_feed_endpoint_uses_adapter(self):
        feed = JC.JcFeed(fetch=lambda u: recorded("basketball" if "basketball" in u else "football"), clock=lambda: 5.0)
        with mock.patch.object(JC, "FEED", feed):
            r = self.c.get("/api/jc/football").json()
            self.assertEqual((r["count"], r["status"]), (12, "ok"))
            self.assertEqual(self.c.get("/api/jc/basketball").json()["count"], 8)
            self.assertEqual(self.c.get("/api/jc/tennis").status_code, 404)

    def test_settings_persist_and_validate(self):
        st = self.c.get("/api/workstation/settings").json()
        self.assertEqual(st["jc_parlay_football"]["rate"], "0.13")
        self.assertEqual(st["jc_single_football"]["rate"], "0.10")
        self.assertEqual((st["jc_budget"], st["crown_budget"]), ("2000", "6000"))
        st["jc_parlay_basketball"]["rate"] = "0.11"
        st["crown_single"]["rate"] = "0.02"
        self.assertEqual(self.c.put("/api/workstation/settings", json=st).status_code, 200)
        again = TestClient(self.c.app).get("/api/workstation/settings").json()
        self.assertEqual((again["jc_parlay_basketball"]["rate"], again["crown_single"]["rate"]), ("0.11", "0.02"))
        bad = dict(st, jc_budget="-1")
        self.assertEqual(self.c.put("/api/workstation/settings", json=bad).status_code, 422)

    def test_rank_endpoint(self):
        legs, _ = had_legs(2)
        body = {"legs": [l.model_dump() for l in legs], "now": NOW}
        r = self.c.post("/api/workstation/rank", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["guaranteed"])
        self.assertTrue(r.json()["conditional"])
        r = self.c.post("/api/workstation/rank", json=dict(body, legs=body["legs"] * 2))
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
