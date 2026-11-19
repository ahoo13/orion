// Run: node --experimental-strip-types --test web/tests/rc2.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { withMarket, withSide } from "../src/odds.ts";
import { applicable, rowBlocker } from "../src/ocrLogic.ts";

const dc = { value: "0.95", format: "hk" as const, source: "ocr" as const, confirmed: true, market: "double_chance" as const, line: null };

test("changing market clears an old price and its OCR confirmation", () => {
  const { quote, cleared } = withMarket(dc, "handicap");
  assert.equal(cleared, true);
  assert.equal(quote.value, "");
  assert.equal(quote.confirmed, false);
  assert.equal(quote.source, "manual");
  assert.equal(quote.market, "handicap");
  assert.equal(quote.line, "");
});

test("manual price typed before any market is kept when the market is first chosen", () => {
  const { quote, cleared } = withMarket({ value: "0.90", format: "hk", market: null }, "moneyline");
  assert.equal(cleared, false);
  assert.equal(quote.value, "0.90");
});

test("OCR price placed before a market is chosen must be re-entered", () => {
  const { quote, cleared } = withMarket({ ...dc, market: null }, "double_chance");
  assert.equal(cleared, true);
  assert.equal(quote.value, "");
});

test("same market is a no-op", () => {
  assert.equal(withMarket(dc, "double_chance").cleared, false);
});

const line = { kind: "handicap" as const, supported: true };
const price = { kind: "odds" as const, supported: true };
const rowLine = { target: "q1line" as const, value: "+0.5", format: "" as const, checked: true };

test("OCR handicap line needs an explicitly selected Handicap market", () => {
  assert.match(rowBlocker(line, rowLine, { q1: "double_chance", q2: null, u1: null })!, /Handicap/);
  assert.match(rowBlocker(line, rowLine, { q1: null, q2: null, u1: null })!, /Handicap/);
  assert.equal(rowBlocker(line, rowLine, { q1: "handicap", q2: null, u1: null }), null);
  assert.match(rowBlocker(line, { ...rowLine, value: "0.5" }, { q1: "handicap", q2: null, u1: null })!, /signed/);
  assert.match(rowBlocker(line, { ...rowLine, value: "+0.25" }, { q1: "handicap", q2: null, u1: null })!, /half-ball/);
});

test("OCR Crown price needs a market and a format; unsupported never applies", () => {
  const r = { target: "q2" as const, value: "0.90", format: "hk" as const, checked: true };
  assert.match(rowBlocker(price, r, { q1: null, q2: null, u1: null })!, /market type/);
  assert.equal(rowBlocker(price, r, { q1: null, q2: "double_chance", u1: null }), null);
  assert.match(rowBlocker(price, { ...r, format: "" }, { q1: null, q2: "double_chance", u1: null })!, /HK/);
  assert.equal(rowBlocker({ kind: "handicap", supported: false }, rowLine, { q1: "handicap", q2: null, u1: null }), "not supported");
});

test("Apply is bound to the latest upload: image and result must both belong to it", () => {
  const cands = [{ id: 1, ...price }];
  const rows = { 1: { target: "jc1" as const, value: "1.80", format: "" as const, checked: true } };
  const m = { q1: null, q2: null, u1: null };
  assert.deepEqual(applicable(cands, rows, m, 2, 2, 2, false), [1]);
  assert.deepEqual(applicable(cands, rows, m, 1, 2, 2, false), []);   // old image still shown
  assert.deepEqual(applicable(cands, rows, m, 2, 1, 2, false), []);   // old OCR result
  assert.deepEqual(applicable(cands, rows, m, 2, 2, 3, false), []);   // newer upload started
  assert.deepEqual(applicable(cands, rows, m, 2, 2, 2, true), []);    // still reading
  assert.deepEqual(applicable(cands, rows, m, null, 2, 2, false), []); // image not loaded yet
  assert.deepEqual(applicable(cands, { 1: { ...rows[1], checked: false } }, m, 2, 2, 2, false), []);
});

test("changing the Crown side (team, double chance or line sign) clears an old price", () => {
  const q = { value: "0.95", format: "hk" as const, market: "handicap" as const, team: "Real Salt Lake", line: "+0.5", source: "ocr" as const, confirmed: true };
  for (const patch of [{ team: "Seattle Sounders" }, { line: "-0.5" }]) {
    const r = withSide(q, patch);
    assert.equal(r.cleared, true);
    assert.equal(r.quote.value, "");
    assert.equal(r.quote.confirmed, false);
  }
  const same = withSide(q, { team: "Real Salt Lake" });
  assert.equal(same.cleared, false);
  assert.equal(same.quote.value, "0.95");
  // first time a side is chosen for a manually typed price: kept
  const first = withSide({ value: "0.95", format: "hk", market: "double_chance", team: null, dc_kind: null }, { dc_kind: "team_or_draw", team: "Real Salt Lake" });
  assert.equal(first.cleared, false);
});

// ---- Codex finding 2 on 2897142: OCR/import price must not survive the FIRST side assignment
test("OCR or imported price is cleared when its team is assigned for the first time", () => {
  for (const source of ["ocr", "import"] as const) {
    const q = { value: "0.95", format: "hk" as const, market: "handicap" as const, line: "+0.5", team: null, source, confirmed: true };
    const r = withSide(q, { team: "Real Salt Lake" });
    assert.equal(r.cleared, true, source);
    assert.equal(r.quote.value, "", source);
    assert.equal(r.quote.confirmed, false, source);
    assert.equal(r.quote.source, "manual", source);
    assert.equal(r.quote.team, "Real Salt Lake", source);
  }
});

test("OCR price is cleared when a double-chance side is first assigned", () => {
  const q = { value: "0.88", format: "hk" as const, market: "double_chance" as const, team: null, dc_kind: null, source: "ocr" as const, confirmed: true };
  const r = withSide(q, { dc_kind: "team_or_draw", team: "Real Salt Lake" });
  assert.equal(r.cleared, true);
  assert.equal(r.quote.value, "");
});

test("manually typed price is kept on first team assignment, cleared on a later change", () => {
  const typed = { value: "0.95", format: "hk" as const, market: "handicap" as const, line: "+0.5", team: null, source: "manual" as const };
  const first = withSide(typed, { team: "Real Salt Lake" });
  assert.equal(first.cleared, false);
  assert.equal(first.quote.value, "0.95");
  const swapped = withSide(first.quote, { team: "Seattle Sounders" });
  assert.equal(swapped.cleared, true);
  assert.equal(swapped.quote.value, "");
  const resigned = withSide({ ...first.quote }, { line: "-0.5" });
  assert.equal(resigned.cleared, true);
});

test("OCR Crown price can only be applied once the Crown side is chosen", () => {
  const r = { target: "q1" as const, value: "0.95", format: "hk" as const, checked: true };
  const noSide = { q1: "handicap" as const, q2: null, u1: null, sided: { q1: false, q2: false, u1: false } };
  assert.match(rowBlocker(price, r, noSide)!, /which team/);
  assert.equal(rowBlocker(price, r, { ...noSide, sided: { q1: true, q2: false, u1: false } }), null);
});
