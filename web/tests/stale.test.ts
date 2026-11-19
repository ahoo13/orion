// Run: node --experimental-strip-types --test web/tests/stale.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { fingerprint, isFresh } from "../src/stale.ts";

const inputs = {
  legs: [{ match: "A v B", selection: "A", jc_odds: "1.80" }, { match: "C v D", selection: "C", jc_odds: "1.90" }],
  jc_stake: "1000",
  crown_against_leg1: { value: "0.95", format: "hk", market: "double_chance" },
  settings: { jc_budget: "3000", crown_rebate: { rate: "0.025" } },
};

test("result is fresh for identical inputs (key order irrelevant)", () => {
  const fp = fingerprint(inputs);
  const reordered = { settings: inputs.settings, jc_stake: "1000", legs: inputs.legs, crown_against_leg1: inputs.crown_against_leg1 };
  assert.equal(isFresh(fp, reordered), true);
});

test("any odds/stake/rebate/budget/market edit makes the result stale", () => {
  const fp = fingerprint(inputs);
  const edits = [
    { ...inputs, jc_stake: "1002" },
    { ...inputs, legs: [{ ...inputs.legs[0], jc_odds: "1.81" }, inputs.legs[1]] },
    { ...inputs, crown_against_leg1: { ...inputs.crown_against_leg1, value: "0.96" } },
    { ...inputs, crown_against_leg1: { ...inputs.crown_against_leg1, format: "decimal" } },
    { ...inputs, crown_against_leg1: { ...inputs.crown_against_leg1, market: "handicap", line: "+0.5" } },
    { ...inputs, settings: { ...inputs.settings, jc_budget: "2000" } },
    { ...inputs, settings: { ...inputs.settings, crown_rebate: { rate: "0.02" } } },
  ];
  for (const e of edits) assert.equal(isFresh(fp, e), false, JSON.stringify(e));
});

test("no result is never fresh", () => {
  assert.equal(isFresh(null, inputs), false);
});
