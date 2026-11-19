# ORION Testing

## Run
```powershell
python -m unittest discover -s tests -t . -v
```
Stdlib `unittest` only (no third-party deps required). pytest also discovers these tests.

## Coverage by requirement

| Requirement | Tests |
|---|---|
| Decimal only, float rejection | `test_basics.MoneyTests` |
| HK/decimal odds | `test_basics.OddsTests` |
| AH quarter split; full/half win, push, half/full loss | `test_basics.SettlementTests.test_asian_handicap_table`, `test_split` |
| Totals (football quarter lines, basketball) | `test_totals`, `test_basketball_spread_and_total` |
| Rebate eligibility variants, push handling | `test_basics.RebateTests` |
| 2-leg accumulator, all 4 outcomes, rebate, required outputs | `test_portfolio.AccumulatorTests` |
| Rebate never double-counted | `test_rebate_not_double_counted` |
| 2-way and 3-way (1X2) hedging vs closed form | `test_two_way_arbitrage_lp_matches_closed_form`, `test_three_way_1x2_equal_return`, `test_three_way_no_edge` |
| AH two-sided hedge P&L incl. half results | `test_asian_handicap_portfolio` |
| Basketball moneyline cross-book hedge | `test_basketball_moneyline_cross_book` |
| Budgets, increments (JC 2, Crown 1), ending preference secondary | `test_portfolio.OptimizerTests` |
| Staged hedge closed form, restage, immediate vs staged | `test_staged.StagedHedgeTests` |
| Never "risk-free" when a loss exists | `test_required_output_fields`, `test_three_way_no_edge` |

Expected values in tests are hand-derived (see MATHEMATICS.md), not copied from engine output.

## Latest run (2026-11-18, Windows 10, Python 3.12.5)
```
Ran 36 tests in 0.2s
OK
```
