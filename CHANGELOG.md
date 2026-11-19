# Changelog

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
