# Changelog

## [0.2.0] — 2026-11-19 (M2 MVP)
### Added
- FastAPI backend (`orion/api`): `/api/plan` (no hedge / immediate / staged), `/api/restage`
  (requires ACTUAL odds), ledger CRUD + CSV export (SQLite), `/api/ocr` stub for M3.
- React + Vite responsive UI (`web/`): JC 2-leg entry, Crown HK/decimal odds, editable
  rebates/budgets/push rule/JC rounding & payout cap, four-outcome cards, staged follow-up, ledger.
- 10 API tests + 1 end-to-end test against a live uvicorn server (47 total). M1 engine unchanged.

## [0.1.0] — 2026-11-18 (M0 + M1)
### Added
- Project documentation: README, SPEC, ARCHITECTURE, MATHEMATICS, ROADMAP, TESTING, CONTRIBUTING.
- `orion.engine`: Decimal money helpers, odds formats, settlement portions with Asian
  handicap / totals (quarter lines), configurable rebate policies, JC/Crown default configs.
- Scenario-based portfolio evaluator producing every required output field and safe labels.
- Exact max-min LP (vertex enumeration over Fractions) and budget/increment/stake-ending optimiser.
- Two-leg accumulator: immediate (singles or hedge-book parlay) vs staged hedging, restage with actual odds.
- OCR interface contract (`orion.ocr`), no recogniser yet.
- 36 unit tests; `examples/demo.py`.
