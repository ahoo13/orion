"""ORION quantitative engine (UI-independent). All money is ``decimal.Decimal``."""
from .config import CROWN, DEFAULT_CROWN, DEFAULT_JC, JC, BookConfig, default_books
from .money import D, money
from .odds import OddsFormat, book_sum, to_decimal_odds
from .optimizer import OptimizeResult, optimize
from .portfolio import Bet, Outcome, Report, ScenarioSpace, evaluate
from .rebate import Eligibility, RebatePolicy, Timing
from .settlement import Settlement, Status, settle_handicap, settle_over, settle_under, split_line

__all__ = [
    "BookConfig", "CROWN", "DEFAULT_CROWN", "DEFAULT_JC", "JC", "default_books",
    "D", "money", "OddsFormat", "book_sum", "to_decimal_odds",
    "OptimizeResult", "optimize", "Bet", "Outcome", "Report", "ScenarioSpace", "evaluate",
    "Eligibility", "RebatePolicy", "Timing",
    "Settlement", "Status", "settle_handicap", "settle_over", "settle_under", "split_line",
]
