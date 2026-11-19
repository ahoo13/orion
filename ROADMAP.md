# ORION Roadmap

| Milestone | Scope | Status |
|---|---|---|
| **M0** Foundation | Repo, docs, data structures, interfaces, branch/PR policy | Done locally; **GitHub repo not yet created** (git/gh not installed on build machine) |
| **M1** Quant engine | Rebates, settlement (AH/totals), accumulators, staged hedging, budget optimiser, tests | Done — 36 tests passing |
| **M2** Web app | FastAPI endpoints, React+TS responsive UI, manual odds entry, editable parameters, P&L matrices, SQLite | Next |
| **M3** Data input | OCR recogniser behind `orion.ocr.OddsRecogniser`, structured import (CSV/JSON), match filter/scan framework | Planned |
| **M4** Verification | Codex audit, independent reproduction of MATHEMATICS.md examples, defect fixes, RC | Planned |

## Next tasks (M1 hardening → M2)
1. Product owner / architect to resolve SPEC.md assumptions A1–A7 (JC rebate terms first).
2. Create private GitHub repo `orion`; push `main` + `feature/m1-engine`; open PR for Codex review.
3. JC payout rules: combined-odds rounding and payout cap (needs official rule text from PO).
4. Generic N-match staged hedging (currently 2 legs) and 3-way leg hedging (X+A or double-chance) helpers.
5. FastAPI layer with string-encoded Decimal JSON; React UI scaffold; first screen = 2-leg accumulator hedge.
6. Property-based tests (random odds) comparing LP vs brute-force grid on small budgets.
