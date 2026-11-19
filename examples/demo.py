"""Demo with TEST odds only (not real market data).

Run from the repository root:  python -m examples.demo
"""
from orion.engine import CROWN, JC, default_books
from orion.engine.staged import AccumulatorSpec, accumulator_only, compare, restage


def main() -> None:
    books = default_books()
    spec = AccumulatorSpec(JC, CROWN, stake=1000, leg1_odds="1.80", leg2_odds="1.90",
                           hedge1_odds="0.95", hedge2_odds="0.90", hedge_leg1_win_odds="0.90")

    print("=== Unhedged JC 2-leg accumulator ===")
    print(accumulator_only(spec, books).to_text())

    c = compare(spec, books)
    print("\n=== Immediate hedge ===")
    print(c.immediate.report.to_text())
    print("\n=== Staged hedge (H2 at projected odds) ===")
    print(c.staged.report.to_text())
    print("\n" + c.summary())

    h1 = c.staged.stakes["H1 vs leg1"]
    print(f"\n=== Leg 1 won; restage H2 with actual Crown odds 1.00 (H1 sunk = {h1}) ===")
    print(restage(spec, books, h1_stake=h1, actual_hedge2_odds="1.00").report.to_text())


if __name__ == "__main__":
    main()
