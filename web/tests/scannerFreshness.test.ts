import { test } from "node:test";
import assert from "node:assert/strict";
import { quoteDeadline, refreshPicks } from "../src/scannerFreshness.ts";
import type { Crown, Feed, Fixture, Market, Slip } from "../src/scannerFreshness.ts";

const market: Market = {
  code: "HAD", kind: "1x2", line: null, single: false, parlay: true, pool_status: "Selling",
  updated: "", selections: [{ key: "h", pick: "team1", label: "主胜", odds: "2.00" }],
};
const fixture: Fixture = {
  id: "FO-test", sport: "football", num: "test", league: "test", kickoff: "", home: "A", away: "B",
  status: "Selling", markets: [market], single: false, parlay: true,
};
const crown: Crown = {
  market: "double_chance", dc_kind: "team_or_draw", team: "B", line: null, side: null, value: "0.95",
  format: "hk", source: "manual", confirmed: false, entered_at: "2026-11-19T07:30:00Z",
};
const entry: Slip = { fixture, code: "HAD", pick: "team1", crown, oddsAtPick: "2.00" };
function feed(fixtures: Fixture[], status = "ok"): Feed {
  return { fixtures, status, source: "test", source_updated: null, error: null, fetched_at: null,
    checked_at: null, count: fixtures.length };
}

test("an authoritative refresh drops withdrawn, closed or redefined picks and their Crown quotes", () => {
  for (const fixtures of [
    [], [{ ...fixture, markets: [] }], [{ ...fixture, status: "Closed" }], [{ ...fixture, away: "C" }],
    ...[{ selections: [] }, { pool_status: "Suspended" }, { single: false, parlay: false },
        { kind: "handicap" as const, line: "+1" }].map((change) => [{ ...fixture, markets: [{ ...market, ...change }] }]),
  ]) {
    assert.deepEqual(refreshPicks([entry], "football", feed(fixtures)), []);
  }
  assert.deepEqual(refreshPicks([], "football", feed([fixture])), []);
});

test("valid selections use new odds and eligibility, retaining the paired quote", () => {
  const updated = { ...fixture, markets: [{ ...market, single: true, parlay: false,
    selections: [{ ...market.selections[0], odds: "1.80" }] }] };
  assert.deepEqual(refreshPicks([entry], "football", feed([updated])), [{ ...entry, fixture: updated }]);
});

test("failures and updates to the other sport preserve editable selections", () => {
  assert.deepEqual(refreshPicks([entry], "football", feed([], "stale")), [entry]);
  assert.deepEqual(refreshPicks([entry], "basketball", feed([])), [entry]);
});

test("quotes expire exactly at the configured deadline and invalid times cannot extend it", () => {
  const deadline = quoteDeadline(crown, 1);
  assert.equal(deadline, Date.parse("2026-11-19T07:31:00Z"));
  assert.equal(quoteDeadline({ ...crown, entered_at: null }, 1), -Infinity);
  assert.equal(quoteDeadline({ ...crown, entered_at: "invalid" }, 1), -Infinity);
  assert.equal(quoteDeadline({ ...crown, value: "" }, 1), Infinity);
});
