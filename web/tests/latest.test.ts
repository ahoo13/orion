// Run: node --experimental-strip-types --test web/tests/latest.test.ts
// Deterministic tests for stale asynchronous restage responses (Codex finding 3 on 8f4d540).
import { test } from "node:test";
import assert from "node:assert/strict";
import { LatestGate, runLatest } from "../src/latest.ts";
import { fingerprint } from "../src/stale.ts";

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

type Inputs = { h1Stake: string; result: "W" | "L"; actual: { value: string; format: string; market: string } | null };
const base: Inputs = { h1Stake: "854.00", result: "W", actual: { value: "1.00", format: "hk", market: "double_chance" } };
const RESPONSE = { h2: { stake: "1710.00", odds: "1.00" } };

async function scenario(edit: (i: Inputs) => Inputs) {
  const gate = new LatestGate();
  let current = base;
  const published: unknown[] = [];
  const d = deferred<typeof RESPONSE>();
  const run = runLatest(gate, fingerprint(base), () => fingerprint(current), () => d.promise,
    (v) => published.push(v), () => published.push("error"));
  current = edit(current);          // user edits while the request is pending
  d.resolve(RESPONSE);
  return { ok: await run, published };
}

test("unchanged inputs: response is published", async () => {
  const r = await scenario((i) => i);
  assert.equal(r.ok, true);
  assert.deepEqual(r.published, [RESPONSE]);
});

test("editing ACTUAL odds while pending discards the response", async () => {
  const r = await scenario((i) => ({ ...i, actual: { ...i.actual!, value: "1.05" } }));
  assert.equal(r.ok, false);
  assert.deepEqual(r.published, []);
});

test("editing odds format or market while pending discards the response", async () => {
  assert.equal((await scenario((i) => ({ ...i, actual: { ...i.actual!, format: "decimal" } }))).ok, false);
  assert.equal((await scenario((i) => ({ ...i, actual: { ...i.actual!, market: "moneyline" } }))).ok, false);
});

test("editing H1 stake while pending discards the response", async () => {
  const r = await scenario((i) => ({ ...i, h1Stake: "853" }));
  assert.equal(r.ok, false);
  assert.deepEqual(r.published, []);
});

test("changing leg 1 result while pending discards the response", async () => {
  const r = await scenario((i) => ({ ...i, result: "L", actual: null }));
  assert.equal(r.ok, false);
  assert.deepEqual(r.published, []);
});

test("superseded request: only the newest response is published, regardless of arrival order", async () => {
  const gate = new LatestGate();
  const fp = fingerprint(base);
  const published: string[] = [];
  const first = deferred<string>();
  const second = deferred<string>();
  const r1 = runLatest(gate, fp, () => fp, () => first.promise, (v) => published.push(v), () => {});
  const r2 = runLatest(gate, fp, () => fp, () => second.promise, (v) => published.push(v), () => {});
  second.resolve("new");
  first.resolve("old");             // arrives late
  assert.deepEqual([await r1, await r2], [false, true]);
  assert.deepEqual(published, ["new"]);
});

test("unmounted component: pending response is dropped", async () => {
  const gate = new LatestGate();
  const fp = fingerprint(base);
  const published: string[] = [];
  const d = deferred<string>();
  const run = runLatest(gate, fp, () => fp, () => d.promise, (v) => published.push(v), () => published.push("err"));
  gate.dispose();
  d.resolve("late");
  assert.equal(await run, false);
  assert.deepEqual(published, []);
});

test("stale error is not shown either", async () => {
  const gate = new LatestGate();
  let current = fingerprint(base);
  const shown: unknown[] = [];
  const d = deferred<string>();
  const run = runLatest(gate, current, () => current, () => d.promise, () => {}, (e) => shown.push(e));
  current = fingerprint({ ...base, h1Stake: "1" });
  d.reject(new Error("422"));
  await run;
  assert.deepEqual(shown, []);
});
