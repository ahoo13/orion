# ORION Architecture

```
            React + TypeScript (M2, responsive)
                         │  JSON (odds as strings, money as strings)
                FastAPI service (M2)  ── SQLite (M2: matches, odds snapshots, plans)
                         │
     ┌───────────────────┴────────────────────┐
     │      orion.engine  (pure Python, Decimal, no I/O)      │
     │  money ─ odds ─ settlement ─ rebate ─ config            │
     │  markets → portfolio(evaluate) → optimizer(lp) → staged │
     └─────────────────────────────────────────────────────────┘
                         ▲
              orion.ocr (M3, pluggable OddsRecogniser)
```

The engine has no dependency on the API, UI, database or OCR. Everything above it
converts user input to engine objects and renders `Report`.

## Engine modules

| Module | Responsibility |
|---|---|
| `money.py` | `D()` (rejects floats), `F()` exact Fraction, display rounding, increments, stake endings |
| `odds.py` | `OddsFormat` (decimal / HK), conversion, implied probability, book sum |
| `settlement.py` | `Settlement(win, push, loss)` portions; AH quarter-line split; handicap and totals settlement |
| `rebate.py` | `RebatePolicy(rate, eligibility, include_push, timing, confirmed)` |
| `config.py` | `BookConfig` (rebate, budget, increment, preferred ending, odds format); JC/Crown defaults |
| `markets.py` | Builders: 1X2, moneyline, AH, totals, margin/total scenario buckets, `single`, `accumulator` |
| `portfolio.py` | `ScenarioSpace`, `Bet`, `Outcome`, `evaluate()` → `Report` (all required outputs) |
| `lp.py` | Exact max-min LP by vertex enumeration (Fraction) |
| `optimizer.py` | Budget/increment/ending-aware optimiser on top of the LP |
| `staged.py` | 2-leg accumulator: immediate vs staged plans, `restage`, `compare` |
| `hedge.py` | Closed-form helpers used as cross-checks |

## Core data model

- **Scenario** — a string label for one element of the Cartesian product of per-match
  outcomes, e.g. `"W|L"` or `"+1"` (home margin +1). Scenarios are exhaustive and
  mutually exclusive.
- **Bet** — `book`, display `odds`, `outcomes[scenario] = Outcome(returned_per_unit,
  settlement)`, `stake` (None = optimiser variable), `placed_in` (staged bets),
  `min_stake`, `max_stake`.
- **Report** — per-bet lines, per-book summaries, per-scenario results, aggregates,
  label and warnings.

## Planned API (M2, not yet implemented)

```
POST /api/evaluate   {books, scenario_space, bets[stake]}      -> Report
POST /api/optimize   {books, scenario_space, bets, tolerance}  -> OptimizeResult
POST /api/staged/compare | /api/staged/restage
POST /api/ocr        multipart image -> OcrResult (requires user confirmation)
```
Money and odds cross the wire as **strings** to preserve Decimal precision.

## Planned SQLite schema (M2)

`book_config`, `match(id, sport, home, away, kickoff)`, `odds_snapshot(match_id, book,
market, selection, line, odds_text, odds_format, source{manual|ocr|import}, entered_at)`,
`plan(id, created_at, input_json, result_json, engine_version)`.
