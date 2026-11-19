import unittest
from decimal import Decimal
from fractions import Fraction

from orion.engine.money import D, ends_with, floor_to_increment, money
from orion.engine.odds import OddsFormat, book_sum, to_decimal_odds
from orion.engine.rebate import Eligibility, RebatePolicy
from orion.engine.settlement import (
    HALF_LOSS, HALF_WIN, LOSS, PUSH, WIN, Settlement, Status,
    settle_handicap, settle_over, settle_under, split_line,
)


class MoneyTests(unittest.TestCase):
    def test_float_rejected(self):
        with self.assertRaises(TypeError):
            D(1.95)

    def test_exact_decimal(self):
        self.assertEqual(D("0.1") + D("0.2"), D("0.3"))
        self.assertEqual(D(Fraction(1, 4)), D("0.25"))

    def test_rounding_helpers(self):
        self.assertEqual(money("1.005"), D("1.01"))
        self.assertEqual(floor_to_increment("1001.9", 2), D(1000))
        self.assertTrue(ends_with(D(1253), 3))
        self.assertFalse(ends_with(D("1253.5"), 3))


class OddsTests(unittest.TestCase):
    def test_hk_conversion(self):
        self.assertEqual(to_decimal_odds("0.95", OddsFormat.HK), D("1.95"))
        self.assertEqual(to_decimal_odds("1.95"), D("1.95"))
        with self.assertRaises(ValueError):
            to_decimal_odds("1.00")

    def test_book_sum(self):
        self.assertEqual(book_sum(["2", "2"]), D(1))
        self.assertLess(book_sum(["2.1", "2.1"]), D(1))


class SettlementTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_line("-0.25"), (D("-0.5"), D("0")))
        self.assertEqual(split_line("-0.75"), (D("-1"), D("-0.5")))
        self.assertEqual(split_line("1.25"), (D("1"), D("1.5")))
        self.assertEqual(split_line("-1"), (D("-1"),))
        self.assertEqual(split_line("0.5"), (D("0.5"),))
        with self.assertRaises(ValueError):
            split_line("0.3")

    def test_asian_handicap_table(self):
        # (line, margin of selected side) -> expected
        cases = [
            ("0", 1, WIN), ("0", 0, PUSH), ("0", -1, LOSS),
            ("-0.25", 1, WIN), ("-0.25", 0, HALF_LOSS), ("-0.25", -1, LOSS),
            ("+0.25", 0, HALF_WIN), ("+0.25", -1, LOSS), ("+0.25", 1, WIN),
            ("-0.5", 1, WIN), ("-0.5", 0, LOSS),
            ("-0.75", 2, WIN), ("-0.75", 1, HALF_WIN), ("-0.75", 0, LOSS),
            ("+0.75", 0, WIN), ("+0.75", -1, HALF_LOSS), ("+0.75", -2, LOSS),
            ("-1", 2, WIN), ("-1", 1, PUSH), ("-1", 0, LOSS),
            ("-1.25", 2, WIN), ("-1.25", 1, HALF_LOSS),
            ("-1.75", 2, HALF_WIN), ("-1.75", 3, WIN), ("-1.75", 1, LOSS),
        ]
        for line, margin, exp in cases:
            with self.subTest(line=line, margin=margin):
                self.assertEqual(settle_handicap(line, margin), exp)

    def test_status_names(self):
        self.assertEqual(HALF_WIN.status, Status.HALF_WIN)
        self.assertEqual(HALF_LOSS.status, Status.HALF_LOSS)
        self.assertEqual(PUSH.status, Status.PUSH)

    def test_returns(self):
        self.assertEqual(HALF_WIN.returned_per_unit("1.90"), D("1.45"))
        self.assertEqual(HALF_LOSS.returned_per_unit("1.90"), D("0.5"))
        self.assertEqual(PUSH.returned_per_unit("1.90"), D(1))

    def test_totals(self):
        self.assertEqual(settle_over("2.25", 2), HALF_LOSS)
        self.assertEqual(settle_under("2.25", 2), HALF_WIN)
        self.assertEqual(settle_over("2.75", 3), HALF_WIN)
        self.assertEqual(settle_under("2.75", 3), HALF_LOSS)
        self.assertEqual(settle_over("2.5", 3), WIN)
        self.assertEqual(settle_over("3", 3), PUSH)
        self.assertEqual(settle_over("210.5", 210), LOSS)  # basketball total

    def test_invalid_settlement(self):
        with self.assertRaises(ValueError):
            Settlement(D("0.5"), D("0.4"), D(0))


class RebateTests(unittest.TestCase):
    def test_all_eligibility(self):
        p = RebatePolicy(D("0.025"), Eligibility.ALL)
        self.assertEqual(p.rebate(100, WIN), D("2.5"))
        self.assertEqual(p.rebate(100, LOSS), D("2.5"))
        self.assertEqual(p.rebate(100, PUSH), D(0))
        self.assertEqual(p.rebate(100, HALF_WIN), D("1.25"))
        self.assertEqual(p.rebate(100, HALF_LOSS), D("1.25"))

    def test_push_inclusion(self):
        p = RebatePolicy(D("0.025"), Eligibility.ALL, include_push=True)
        self.assertEqual(p.rebate(100, PUSH), D("2.5"))
        self.assertEqual(p.rebate(100, HALF_WIN), D("2.5"))

    def test_conditional_eligibility(self):
        lo = RebatePolicy(D("0.13"), Eligibility.LOSS_ONLY)
        self.assertEqual(lo.rebate(1000, WIN), D(0))
        self.assertEqual(lo.rebate(1000, LOSS), D(130))
        wo = RebatePolicy(D("0.13"), Eligibility.WIN_ONLY)
        self.assertEqual(wo.rebate(1000, WIN), D(130))
        self.assertEqual(wo.rebate(1000, LOSS), D(0))

    def test_rate_validation(self):
        with self.assertRaises(ValueError):
            RebatePolicy(D("1.2"))


if __name__ == "__main__":
    unittest.main()
