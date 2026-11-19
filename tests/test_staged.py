import unittest

from orion.engine import CROWN, JC, default_books
from orion.engine.money import D
from orion.engine.staged import AccumulatorSpec, accumulator_only, compare, plan_staged, restage

EPS = D("1e-18")


class StagedHedgeTests(unittest.TestCase):
    def setUp(self):
        self.books = default_books()
        # JC 1000 @ 1.80 x 1.90; Crown against-leg odds HK 0.95 and 0.90
        self.spec = AccumulatorSpec(JC, CROWN, 1000, "1.80", "1.90", "0.95", "0.90")

    def test_staged_plan_closed_form(self):
        # Equalising all scenarios (see MATHEMATICS.md section 6):
        #   h2 = P / q2 = 3420 / 1.90 = 1800
        #   h1 = P (1 - (1-r)/q2) / q1 = 1665 / 1.95
        #   net = -870 + h1 * 0.975 = -37.5
        res = plan_staged(self.spec, self.books)
        self.assertLess(abs(res.continuous["H2 vs leg2"] - D(1800)), EPS)
        self.assertLess(abs(res.continuous["H1 vs leg1"] - D(1665) / D("1.95")), EPS)
        self.assertLess(abs(res.continuous_min_profit - D("-37.5")), EPS)
        self.assertFalse(res.report.no_loss)
        self.assertTrue(any("PROJECTED" in w for w in res.report.warnings))
        # H2 costs nothing in branches where leg 1 lost
        self.assertEqual(res.report.net("L|W"), res.report.net("L|L"))

    def test_restage_with_actual_odds(self):
        res = restage(self.spec, self.books, h1_stake=854, actual_hedge2_odds="1.00")
        # h2 = 3420 / 2.00 = 1710 ; net = 2550 - 854*0.975 - 1710*0.975 = 50.1
        self.assertEqual(res.stakes["H2 vs leg2"], D(1710))
        self.assertEqual(res.report.min_profit, D("50.1"))
        self.assertEqual(res.report.max_profit, D("50.1"))
        self.assertEqual([s.scenario for s in res.report.scenarios], ["W|W", "W|L"])

    def test_compare_reports_both(self):
        c = compare(self.spec, self.books)
        self.assertEqual(len(c.immediate.report.scenarios), 4)
        self.assertEqual(len(c.staged.report.scenarios), 4)
        self.assertEqual(c.staged_minus_immediate_worst_case,
                         c.staged.report.min_profit - c.immediate.report.min_profit)
        self.assertIn("Immediate", c.summary())

    def test_immediate_singles_cannot_hedge_parlay(self):
        # WL + LW = 2(rho-s) + h1(q1-1.95) + h2(q2-1.95) = -1740 - 0.05*h2 here
        # (q1 = 1.95, q2 = 1.90) => worst case can never beat -870
        c = compare(self.spec, self.books)
        self.assertEqual(c.immediate.continuous_min_profit, D(-870))
        self.assertTrue(c.immediate.notes)

    def test_immediate_with_hedge_parlay_closed_form(self):
        spec = AccumulatorSpec(JC, CROWN, 1000, "1.80", "1.90", "0.95", "0.90", hedge_leg1_win_odds="0.90")
        c = compare(spec, self.books)
        # h1 = 3420/1.95 ; h3 = 3420/(1.90*1.90) ; net = 2550 - 0.975*(h1 + h3)
        h1 = D(3420) / D("1.95")
        h3 = D(3420) / D("3.61")
        self.assertLess(abs(c.immediate.continuous["H1 vs leg1"] - h1), EPS)
        self.assertLess(abs(c.immediate.continuous["H2 parlay leg1W+leg2L"] - h3), EPS)
        self.assertLess(abs(c.immediate.continuous_min_profit - (2550 - D("0.975") * (h1 + h3))), EPS)
        # at these projected odds staging beats immediate on worst case
        self.assertGreater(c.staged.continuous_min_profit, c.immediate.continuous_min_profit)

    def test_unhedged_matrix(self):
        r = accumulator_only(self.spec, self.books)
        self.assertEqual(r.net("W|W"), D(2550))
        self.assertEqual(r.worst_case_loss, D(870))


if __name__ == "__main__":
    unittest.main()
