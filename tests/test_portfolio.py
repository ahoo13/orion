import unittest
from decimal import Decimal

from orion.engine import CROWN, JC, default_books
from orion.engine.config import BookConfig
from orion.engine.hedge import equal_profit_with_rebate, equal_return_stakes
from orion.engine.markets import (
    FOOTBALL_1X2, TWO_WAY, WIN_LOSE, accumulator, handicap_map, margin_outcomes,
    selection_map, single, total_map, total_outcomes,
)
from orion.engine.money import D, ends_with
from orion.engine.odds import OddsFormat
from orion.engine.optimizer import optimize
from orion.engine.portfolio import ScenarioSpace, evaluate
from orion.engine.rebate import NO_REBATE, Eligibility, RebatePolicy

EPS = D("1e-18")


def crown_only(budget="1000", increment="1", ending=None, rate="0.025"):
    return {CROWN: BookConfig(CROWN, RebatePolicy(D(rate), Eligibility.ALL), D(budget), D(increment), ending,
                              OddsFormat.HK)}


class AccumulatorTests(unittest.TestCase):
    def setUp(self):
        self.books = default_books()
        self.space = ScenarioSpace.of(WIN_LOSE, WIN_LOSE)
        win = selection_map(WIN_LOSE, ["W"])
        self.acc = accumulator("acc", self.books[JC], [(0, "1.80", win), (1, "1.90", win)], self.space, stake=1000)

    def test_four_outcomes(self):
        r = evaluate([self.acc], self.space.labels(), self.books)
        self.assertEqual([s.scenario for s in r.scenarios], ["W|W", "W|L", "L|W", "L|L"])
        self.assertEqual(r.net("W|W"), D(2550))   # 3420 - 1000 + 130
        for sc in ("W|L", "L|W", "L|L"):
            self.assertEqual(r.net(sc), D(-870))  # -1000 + 130

    def test_required_output_fields(self):
        r = evaluate([self.acc], self.space.labels(), self.books)
        jc = r.books[JC]
        self.assertEqual(jc.gross_stake, D(1000))
        self.assertEqual(jc.nominal_rebate, D(130))
        self.assertEqual(jc.actual_cash_cost, D(870))
        self.assertEqual(jc.winning_payout, D(3420))
        self.assertEqual(r.total_invested, D(1000))
        self.assertEqual(r.max_profit, D(2550))
        self.assertEqual(r.min_profit, D(-870))
        self.assertEqual(r.worst_case_loss, D(870))
        self.assertEqual(r.roi_min, D("-0.87"))
        self.assertFalse(r.no_loss)
        self.assertTrue(r.label.startswith("LOSS POSSIBLE"))
        self.assertTrue(any("unconfirmed" in w for w in r.warnings))

    def test_rebate_not_double_counted(self):
        r = evaluate([self.acc], self.space.labels(), self.books)
        for s in r.scenarios:
            self.assertEqual(s.net, s.payouts - s.stakes + s.rebates)
            self.assertEqual(s.rebates, D(130))

    def test_loss_only_rebate_policy(self):
        books = dict(self.books)
        books[JC] = books[JC].with_(rebate=RebatePolicy(D("0.13"), Eligibility.LOSS_ONLY, confirmed=False))
        r = evaluate([self.acc], self.space.labels(), books)
        self.assertEqual(r.net("W|W"), D(2420))
        self.assertEqual(r.net("L|L"), D(-870))
        self.assertEqual(r.books[JC].actual_cash_cost, D(1000))

    def test_accumulator_push_leg(self):
        space = ScenarioSpace.of(("W", "P", "L"), WIN_LOSE)
        from orion.engine.settlement import LOSS, PUSH, WIN
        leg1 = {"W": WIN, "P": PUSH, "L": LOSS}
        acc = accumulator("acc", self.books[JC], [(0, "1.80", leg1), (1, "1.90", selection_map(WIN_LOSE, ["W"]))],
                          space, stake=100)
        self.assertEqual(acc.outcomes["P|W"].returned_per_unit, D("1.90"))
        self.assertEqual(acc.outcomes["W|W"].returned_per_unit, D("3.42"))
        self.assertEqual(acc.outcomes["P|L"].returned_per_unit, D(0))


class SingleEventTests(unittest.TestCase):
    def test_two_way_arbitrage_lp_matches_closed_form(self):
        books = crown_only(increment="0.01")
        sp = ScenarioSpace.of(TWO_WAY)
        a = single("home", books[CROWN], "0.95", sp, 0, selection_map(TWO_WAY, ["H"]))
        b = single("away", books[CROWN], "1.00", sp, 0, selection_map(TWO_WAY, ["A"]))
        res = optimize([a, b], sp.labels(), books)
        expected = equal_profit_with_rebate(["1.95", "2.00"], "0.025", 1000)
        self.assertLess(abs(res.continuous_min_profit - expected), EPS)
        self.assertLess(abs(expected - (D(3900) / D("3.95") - 975)), EPS)
        cs = equal_return_stakes(["1.95", "2.00"], 1000)
        self.assertLess(abs(res.continuous["home"] - cs[0]), EPS)
        self.assertTrue(res.report.no_loss)
        self.assertLessEqual(res.report.total_invested, D(1000))

    def test_three_way_1x2_equal_return(self):
        books = {CROWN: BookConfig(CROWN, NO_REBATE, D(1000), D("0.01"), None, OddsFormat.DECIMAL)}
        sp = ScenarioSpace.of(FOOTBALL_1X2)
        odds = {"H": "2.60", "D": "3.60", "A": "3.30"}  # book sum 0.9654 < 1
        bets = [single(k, books[CROWN], v, sp, 0, selection_map(FOOTBALL_1X2, [k])) for k, v in odds.items()]
        res = optimize(bets, sp.labels(), books)
        cs = equal_return_stakes(list(odds.values()), 1000)
        for (k, _), c in zip(odds.items(), cs):
            self.assertLess(abs(res.continuous[k] - c), EPS)
        self.assertTrue(res.report.no_loss)

    def test_three_way_no_edge(self):
        books = {CROWN: BookConfig(CROWN, NO_REBATE, D(1000), D("0.01"), None, OddsFormat.DECIMAL)}
        sp = ScenarioSpace.of(FOOTBALL_1X2)
        odds = {"H": "2.60", "D": "3.40", "A": "3.10"}  # book sum 1.0013 > 1
        bets = [single(k, books[CROWN], v, sp, 0, selection_map(FOOTBALL_1X2, [k])) for k, v in odds.items()]
        # optimizer: best worst case is to stake nothing
        res = optimize(bets, sp.labels(), books)
        self.assertEqual(sum(res.continuous.values()), 0)
        self.assertEqual(res.report.min_profit, 0)
        # forced equal-return split must be labelled as a loss, never risk-free
        cs = equal_return_stakes(list(odds.values()), 1000)
        r = evaluate(bets, sp.labels(), books, dict(zip(odds, cs)))
        self.assertFalse(r.no_loss)
        self.assertIn("LOSS POSSIBLE", r.label)
        self.assertLess(r.max_profit - r.min_profit, EPS)

    def test_asian_handicap_portfolio(self):
        books = crown_only()
        margins = margin_outcomes(["-0.25"])
        sp = ScenarioSpace.of(tuple(margins))
        home = single("home -0.25", books[CROWN], "1.02", sp, 0, handicap_map("home", "-0.25", margins), stake=100)
        away = single("away +0.25", books[CROWN], "0.98", sp, 0, handicap_map("away", "-0.25", margins), stake=100)
        r = evaluate([home, away], sp.labels(), books)
        self.assertEqual(r.net("+0"), D("1.5"))   # 50 + 149 - 200 + 2.5
        self.assertEqual(r.net("+1"), D(7))       # 202 - 200 + 5
        self.assertEqual(r.net("-1"), D(3))       # 198 - 200 + 5
        self.assertEqual(r.min_profit, D("1.5"))
        self.assertTrue(r.no_loss)

    def test_basketball_spread_and_total(self):
        books = crown_only()
        margins = margin_outcomes(["-5.5"])
        sp = ScenarioSpace.of(tuple(margins))
        home = single("home -5.5", books[CROWN], "0.90", sp, 0, handicap_map("home", "-5.5", margins), stake=100)
        r = evaluate([home], sp.labels(), books)
        self.assertEqual(r.net("+6"), D("92.5"))
        self.assertEqual(r.net("+5"), D("-97.5"))
        totals = total_outcomes(["210.5"])
        sp2 = ScenarioSpace.of(tuple(totals))
        over = single("over", books[CROWN], "0.90", sp2, 0, total_map("over", "210.5", totals), stake=100)
        r2 = evaluate([over], sp2.labels(), books)
        self.assertEqual(r2.net("T=211"), D("92.5"))
        self.assertEqual(r2.net("T=210"), D("-97.5"))

    def test_basketball_moneyline_cross_book(self):
        books = default_books()
        sp = ScenarioSpace.of(TWO_WAY)
        h = single("JC home", books[JC], "2.05", sp, 0, selection_map(TWO_WAY, ["H"]), stake=1000)
        a = single("Crown away", books[CROWN], "0.90", sp, 0, selection_map(TWO_WAY, ["A"]))
        res = optimize([h, a], sp.labels(), books)
        # equal-profit hedge: 2050 - h*0.975 = h*(1.9 - 0.975)  => h = 2050/1.9
        self.assertLess(abs(res.continuous["Crown away"] - D(2050) / D("1.9")), EPS)
        self.assertEqual(res.stakes["Crown away"] % 1, 0)


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        self.sp = ScenarioSpace.of(TWO_WAY)

    def _bets(self, books):
        a = single("home", books[CROWN], "0.95", self.sp, 0, selection_map(TWO_WAY, ["H"]))
        b = single("away", books[CROWN], "1.00", self.sp, 0, selection_map(TWO_WAY, ["A"]))
        return [a, b]

    def test_discrete_respects_budget_and_increment(self):
        books = crown_only(budget="1000", increment="1", ending=3)
        res = optimize(self._bets(books), self.sp.labels(), books)
        for v in res.stakes.values():
            self.assertEqual(v % 1, 0)
        self.assertLessEqual(sum(res.stakes.values()), D(1000))
        self.assertLessEqual(res.report.min_profit, res.continuous_min_profit)
        self.assertEqual(res.report.min_profit, res.strict_best_min_profit)  # tol 0: ending never costs profit
        self.assertGreater(res.report.min_profit, res.continuous_min_profit - 2)

    def test_ending_preference_is_secondary(self):
        books = crown_only(budget="1000", increment="1", ending=3)
        strict = optimize(self._bets(books), self.sp.labels(), books)
        loose = optimize(self._bets(books), self.sp.labels(), books, ending_tolerance="5")
        self.assertGreaterEqual(loose.report.min_profit, strict.report.min_profit - 5)
        self.assertGreaterEqual(sum(1 for v in loose.stakes.values() if ends_with(v, 3)), 1)

    def test_jc_increment_two(self):
        books = default_books()
        sp = ScenarioSpace.of(TWO_WAY)
        h = single("JC home", books[JC], "2.05", sp, 0, selection_map(TWO_WAY, ["H"]))
        a = single("Crown away", books[CROWN], "0.98", sp, 0, selection_map(TWO_WAY, ["A"]))
        res = optimize([h, a], sp.labels(), books)
        self.assertEqual(res.stakes["JC home"] % 2, 0)
        self.assertLessEqual(res.stakes["JC home"], D(3000))
        self.assertLessEqual(res.stakes["Crown away"], D(5000))

    def test_unbounded_rejected(self):
        books = {CROWN: BookConfig(CROWN, NO_REBATE, None, D(1), None, OddsFormat.HK)}
        with self.assertRaises(ValueError):
            optimize(self._bets(books), self.sp.labels(), books)


if __name__ == "__main__":
    unittest.main()
