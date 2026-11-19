# ORION Mathematics

Notation: stake `s`, decimal odds `o` (HK odds `h` → `o = h + 1`), rebate rate `r`.

## 1. Settlement portions
Every settled bet is `(w, p, l)` with `w + p + l = 1`: portions of stake won, pushed
(refunded), lost. Gross return per unit: `R = w·o + p`.

| Result | (w, p, l) | R |
|---|---|---|
| full win | (1, 0, 0) | o |
| half win | (½, ½, 0) | (o+1)/2 |
| push | (0, 1, 0) | 1 |
| half loss | (0, ½, ½) | ½ |
| full loss | (0, 0, 1) | 0 |

## 2. Asian handicap
Line `L` applied to the selected side, margin `m` = selected − opponent.
Quarter lines split into two halves: `L ∈ {x.25, x.75}` → `{L−¼, L+¼}`, half stake each.
For each component line `c`: `m + c > 0` win, `= 0` push, `< 0` loss.
Totals: over `T` ≡ handicap with line `−T` on margin `total`; under `T` ≡ line `T` on
margin `−total`.
Scenario buckets: every integer margin in `[−(|L|max+3), |L|max+3]`, extremes standing
for the open tails (settlement is constant beyond them).

## 3. Rebate
`rebate = s · r · q`, qualifying fraction
`q = w·[win eligible] + l·[loss eligible] + p·[include_push]`.
Crown default: win+loss eligible, push excluded → half win/half loss qualify on ½ stake.
JC default (unconfirmed): win+loss eligible, upfront.
Rebate is added once, in scenario net. **Actual cash cost** = `s − upfront rebate`
(display only).

## 4. Scenario P&L
For scenario `k`: `net_k = Σ_b [placed_b(k)] · s_b · (R_bk − 1 + r_b q_bk)`.
Report: `max = max_k net_k`, `min = min_k net_k`, `worst-case loss = max(0, −min)`,
`ROI_min = min / total invested`, `ROI_max = max / total invested`,
`total invested = Σ_b s_b` (includes conditional staged bets).

## 5. Accumulator
Per unit return `Π_legs (w_i o_i + p_i)`; pushed legs count at odds 1. Rebate status:
LOSS if any leg lost, PUSH if all pushed, else WIN.
Example (tested): `s = 1000`, `1.80 × 1.90 = 3.42`, JC 13 %:
W|W = 3420 − 1000 + 130 = **2550**; other three = **−870**.

## 6. Two-leg hedging
JC parlay payout `P = s·o1·o2`, JC rebate `ρ = r_J s`, hedge rebate `r`,
hedge odds against leg 1 `q1`, against leg 2 `q2`.

**Staged** (H2 placed only if leg 1 wins). Equalising all branches:
`h2 = P / q2`, `h1 = P(1 − (1−r)/q2) / q1`, net `= −s + ρ + h1(q1 − 1 + r)`.
Tested: s=1000, o=1.80/1.90, q1=1.95, q2=1.90, r=2.5 % → h2 = 1800, h1 = 1665/1.95,
net = **−37.50**.

**Immediate with two singles** (H1 vs leg 1, H2 vs leg 2, both placed now):
```
net(W|L) = ρ − s − (1−r)h1 + (q2 − 1 + r)h2
net(L|W) = ρ − s + (q1 − 1 + r)h1 − (1−r)h2
net(W|L) + net(L|W) = 2(ρ − s) + h1(q1 − 2(1−r)) + h2(q2 − 2(1−r))
```
If `q1 ≤ 2(1−r)` and `q2 ≤ 2(1−r)` (with Crown r = 2.5 %: both hedge odds ≤ 1.95
decimal, i.e. HK ≤ 0.95 — the usual case), then `min(W|L, L|W) ≤ ρ − s`: two singles
can never beat the unhedged worst case. Tested: q1 = 1.95, q2 = 1.90 →
`W|L + L|W = −1740 − 0.05·h2`; the optimiser returns zero hedge stakes and a note.
With higher hedge odds singles can help, and the LP finds that automatically.

**Immediate with hedge parlay** (leg1 W at `u1` × leg2 L at `q2`, odds `Q = u1 q2`):
`h3 = P / Q`, `h1 = P / q1`, net `= P − s + ρ − (1 − r)(h1 + h3)`.
Tested: u1 = 1.90 → net ≈ −83.68 (continuous), staged better at projected odds.

**Restage** after leg 1 wins with actual `q2'`: `h2 = P / q2'`. Tested: q2' = 2.00,
h1 = 854 sunk → h2 = 1710, net = **+50.10** in both remaining outcomes.

## 7. Optimisation
Continuous problem (exact LP):
maximise `z` s.t. `z ≤ f_k + Σ_j c_kj x_j` ∀k, `Σ_{j∈book} x_j ≤ budget_book − fixed`,
`min_j ≤ x_j ≤ max_j`, where `c_kj` = net per unit of variable bet j in scenario k and
`f_k` = net of fixed bets. Solved by enumerating vertices with `Fraction` arithmetic;
ties broken by max Σ_k profit then min capital.
Discretisation: per variable, candidates `floor(x/inc)·inc + i·inc`, `i ∈ [−3, 4]`,
plus the nearest values with the preferred ending; exhaustive product search under
budgets. Choose max worst case; preferred ending only among candidates within
`ending_tolerance` of the best worst case.
Single-event equal return (cross-check): `s_i = T (1/o_i) / Σ_j 1/o_j`.
