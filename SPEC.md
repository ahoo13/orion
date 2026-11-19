# ORION Specification (v0.1, M0/M1)

## 1. Objective
Responsive web tool (desktop + mobile) for match/odds analysis, manual and OCR odds
entry, automated stake allocation, full outcome-by-outcome P&L, single-match hedging,
two-leg accumulators, sequential/staged hedging, Asian-handicap settlement and
budget-constrained optimisation. Functional references are the product owner's
screenshots of a commercial tool; ORION is an independent reimplementation.

## 2. Default parameters (all configurable — `orion/engine/config.py`)

| Parameter | Default | Status |
|---|---:|---|
| JC accumulator rebate | 13 % of stake | rate confirmed; **eligibility/timing UNCONFIRMED** |
| JC rebate eligibility (engine default) | win and loss, credited upfront | **assumption A1** |
| Crown rebate | 2.5 % of stake, win and loss | confirmed |
| Crown rebate on pushed stake | not eligible | **assumption A2** |
| JC budget | CNY 3,000 | reference |
| Crown budget | CNY 5,000 | reference |
| JC stake increment | CNY 2 | **assumption A3** |
| Crown stake increment | CNY 1 | assumption A4 |
| Crown preferred stake ending | 3 | secondary objective only |
| Crown odds format | HK (net) odds | **assumption A5** |
| JC odds format | decimal | assumption |

## 3. Required output for every calculation
Implemented by `portfolio.Report`: JC gross stake, JC rebate (nominal and per outcome),
JC actual cash cost, JC winning payout, Crown stake allocation (per bet), Crown rebate,
Crown winning payout, total invested capital, net profit per outcome, max profit, min
profit, worst-case loss, net ROI (min and max).

Labels: `NO LOSS IN ANY MODELLED OUTCOME (subject to stated assumptions)` only when
every outcome is > 0; `LOSS POSSIBLE - worst case X` whenever any outcome is < 0.
The words "risk-free" are never emitted.

## 4. Decisions (D) and open assumptions (A)

- **D1** Money is `decimal.Decimal` end to end; floats are rejected at the boundary.
  The LP uses exact `fractions.Fraction`.
- **D2** Display rounding is 0.01 half-up; engine math keeps full precision.
- **D3** Rebate is counted exactly once, inside scenario net profit. "Actual cash cost"
  is a display figure and never enters P&L.
- **D4** Optimiser objective (strict order): max worst-case profit → preferred
  stake ending (only within `ending_tolerance`, default 0) → max mean profit →
  min capital.
- **D5** If no allocation improves on doing nothing, the optimiser stakes zero
  (e.g. a 1X2 book with no edge).
- **D6** Budgets are enforced on the gross stake of every bet in a plan, including
  conditional staged bets (conservative).
- **D7** Immediate hedging of a 2-leg parlay with two independent singles cannot reduce
  worst-case loss whenever both hedge odds are ≤ 2(1−r) (≈ 1.95 decimal at Crown 2.5 %;
  proof in MATHEMATICS.md §6). The immediate plan therefore uses a hedge-book parlay
  (leg1 win × leg2 fail) when its odds are supplied.

Open — need product-owner / architect confirmation:
- **A1** JC 13 % rebate: on all settled tickets? losing only? credited when? clawed back
  on void? Engine default = all, upfront; every report carries a warning until confirmed.
- **A2** Crown: does pushed / half-pushed stake earn rebate? Default no.
- **A3** JC minimum unit and whether JC rounds combined odds / payouts (and the JC
  payout cap). Engine applies no JC rounding unless `payout_rounding` is supplied.
- **A4** Crown minimum stake and increment.
- **A5** Crown odds are HK/net format for AH, totals and parlays; Crown 1X2 is
  typically decimal — caller passes `odds_format` per bet.
- **A6** Crown parlay rebate rate (engine uses the same 2.5 %).
- **A7** Does the rebate apply to JC singles as well as accumulators? Engine applies
  the JC policy to all JC bets.

## 5. Constraints
No software purchases, no paid odds APIs, no bookmaker account operations, no
real-money betting, manually entered or test odds only, never fabricate real-time data,
never claim tests passed unless executed.
