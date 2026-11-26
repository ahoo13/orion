import { useEffect, useMemo, useRef, useState } from "react";
import {
  api, cents, newSubmissionId, fracToPct, fromCents, pctToFrac,
  CrownBetIn, CrownBetKind, CrownMarket, LedgerRow, OddsFormat, OddsIn, OutcomeView, PlanRequest, PlanResponse,
  PlanView, SettleRequest, SettleResult, Settings, SystemInfo, BackupInfo, Leg, HedgeCheckResult,
} from "./api";
import { fingerprint, isFresh } from "./stale";
import { LatestGate, runLatest } from "./latest";
import ScreenshotImport, { OcrAssignment } from "./ScreenshotImport";
import Scanner from "./Scanner";
import { withMarket, withSide } from "./odds";

type PlanKey = "no_hedge" | "immediate" | "staged";
const PLAN_TABS: { key: PlanKey; label: string }[] = [
  { key: "no_hedge", label: "No hedge" },
  { key: "immediate", label: "Immediate" },
  { key: "staged", label: "Staged" },
];

const today = () => {
  const d = new Date(); // local date, not UTC
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
// TEST odds only - not market data.
const EXAMPLE = {
  legs: [
    { match: "Example A v B", selection: "A win", jc_odds: "1.80", team1: "Example A", team2: "Example B", jc_market: "1x2", jc_pick: "team1" },
    { match: "Example C v D", selection: "C win", jc_odds: "1.90", team1: "Example C", team2: "Example D", jc_market: "1x2", jc_pick: "team1" },
  ] as Leg[],
  stake: "1000",
  q1: { value: "0.95", format: "hk", market: "double_chance", dc_kind: "team_or_draw", team: "Example B" } as OddsIn,
  q2: { value: "0.90", format: "hk", market: "double_chance", dc_kind: "team_or_draw", team: "Example D" } as OddsIn,
};
const EMPTY_ODDS: OddsIn = { value: "", format: "hk", market: null, line: null };
// the exact Crown side is known (double chance kind, or the team for handicap / win-only)
const hasSide = (q: OddsIn) => (q.market === "double_chance" ? !!q.dc_kind && (q.dc_kind === "either_team" || !!q.team) : !!q.team);
const signClass = (v: string) => (v.startsWith("-") ? "neg" : v === "0.00" ? "" : "pos");

// ---------------------------------------------------------------- inputs
function Field(p: { label: string; value: string; onChange: (v: string) => void; placeholder?: string; mode?: "decimal" | "text"; hint?: string }) {
  return (
    <label className="field">
      <span>{p.label}</span>
      <input value={p.value} placeholder={p.placeholder} inputMode={p.mode === "text" ? "text" : "decimal"}
        onChange={(e) => p.onChange(e.target.value)} />
      {p.hint && <small>{p.hint}</small>}
    </label>
  );
}

// Live result of the mandatory hedge-market validation for one Crown quote.
function HedgeVerdict({ leg, quote, mode }: { leg: Leg; quote: OddsIn; mode: "against" | "same" }) {
  const [res, setRes] = useState<HedgeCheckResult | null>(null);
  const [err, setErr] = useState("");
  const seq = useRef(0);
  const ready = !!(leg.team1?.trim() && leg.team2?.trim() && leg.jc_pick && quote.market);
  const key = fingerprint({ leg: { ...leg, jc_odds: "" }, quote: { ...quote, value: "", format: "" }, mode });
  useEffect(() => {
    setRes(null); setErr("");
    if (!ready) return;
    const id = ++seq.current;
    const t = setTimeout(() => {
      api.hedgeCheck(leg, quote, mode)
        .then((r) => { if (seq.current === id) setRes(r); })
        .catch((e) => { if (seq.current === id) setErr((e as Error).message); });
    }, 250);
    return () => clearTimeout(t);
  }, [key]);
  if (!ready) return <small className="muted">Hedge check: enter both teams and the JC pick for this leg, then choose the Crown market and side.</small>;
  if (err) return <div className="hedge bad">✗ {err}</div>;
  if (!res) return <small className="muted">Checking hedge…</small>;
  return res.valid
    ? <div className="hedge ok">✓ {mode === "same" ? "Matches the JC pick" : "VALID HEDGE"} — Crown bet wins on: {res.hedge_wins_on.join(", ")}</div>
    : <div className="hedge bad">✗ NO VALID HEDGE — no stake will be calculated.<ul>{res.failures.slice(0, 4).map((f) => <li key={f}>{f}</li>)}</ul>
        {res.failures.length > 4 && <small>+{res.failures.length - 4} more outcome(s)</small>}</div>;
}

function OddsField(p: { label: string; odds: OddsIn; onChange: (o: OddsIn) => void; hint?: string; tag?: string; marketOptions?: CrownMarket[]; leg?: Leg; mode?: "against" | "same" }) {
  const markets = p.marketOptions ?? ["double_chance", "moneyline", "handicap"];
  const o = p.odds;
  const [cleared, setCleared] = useState(false);
  const t1 = p.leg?.team1?.trim() || "", t2 = p.leg?.team2?.trim() || "";
  const side = (patch: { team?: string | null; dc_kind?: "team_or_draw" | "either_team" | null; line?: string | null }) => {
    const r = withSide(o, patch as never);  // a price is quoted for one exact side
    setCleared(r.cleared);
    p.onChange(r.quote as OddsIn);
  };
  const dcValue = o.dc_kind === "either_team" ? "either" : o.dc_kind === "team_or_draw" && o.team ? `tod:${o.team}` : "";
  useEffect(() => { if (o.value.trim()) setCleared(false); }, [o.value]);
  return (
    <label className="field">
      <span>{p.label} {p.tag && <em className={`tag ${p.tag}`}>{p.tag}</em>}{o.source === "ocr" && <em className="tag actual">from screenshot ✓</em>}</span>
      <select value={o.market ?? ""} onChange={(e) => {
        // a price never carries over to a different market (see odds.ts)
        const r = withMarket(o, (e.target.value || null) as CrownMarket | null);
        setCleared(r.cleared);
        p.onChange(r.quote as OddsIn);
      }}>
        <option value="">— Crown market type —</option>
        {markets.includes("double_chance") && <option value="double_chance">Double chance (e.g. X2)</option>}
        {markets.includes("moneyline") && <option value="moneyline">Win only (a draw loses)</option>}
        {markets.includes("handicap") && <option value="handicap">Handicap, half-ball line only (±0.5, ±1.5…)</option>}
      </select>
      {p.leg && (o.market === "handicap" || o.market === "moneyline") && (
        <select value={o.team ?? ""} onChange={(e) => side({ team: e.target.value || null })}>
          <option value="">— Crown bet is ON which team? —</option>
          {t1 && <option value={t1}>{t1}</option>}
          {t2 && <option value={t2}>{t2}</option>}
        </select>
      )}
      {p.leg && o.market === "double_chance" && (
        <select value={dcValue} onChange={(e) => {
          const v = e.target.value;
          side(v === "either" ? { dc_kind: "either_team", team: null } : v ? { dc_kind: "team_or_draw", team: v.slice(4) } : { dc_kind: null, team: null });
        }}>
          <option value="">— which double chance? —</option>
          {t1 && <option value={`tod:${t1}`}>{t1} or draw</option>}
          {t2 && <option value={`tod:${t2}`}>{t2} or draw</option>}
          <option value="either">Either team wins (no draw)</option>
        </select>
      )}
      <div className="odds-row">
        {o.market === "handicap" && (
          <input className="line" value={o.line ?? ""} placeholder={o.team ? `line for ${o.team}, e.g. +0.5` : "line +0.5"} inputMode="decimal"
            onChange={(e) => side({ line: e.target.value })} />
        )}
        <input value={o.value} inputMode="decimal" placeholder={o.format === "hk" ? "odds e.g. 0.95" : "odds e.g. 1.95"}
          onChange={(e) => p.onChange({ ...o, value: e.target.value })} />
        <select value={o.format} onChange={(e) => p.onChange({ ...o, format: e.target.value as OddsFormat })}>
          <option value="hk">HK</option>
          <option value="decimal">Decimal</option>
        </select>
      </div>
      {cleared && <small className="neg">Price cleared because the market or side changed — enter the price quoted for it.</small>}
      {p.leg && <HedgeVerdict leg={p.leg} quote={o} mode={p.mode ?? "against"} />}
      {p.hint && <small>{p.hint}</small>}
    </label>
  );
}

function Stat(p: { label: string; value: string; cls?: string }) {
  return <div className="stat"><span>{p.label}</span><b className={p.cls}>{p.value}</b></div>;
}

// ---------------------------------------------------------------- plan views (SIMULATION)
function OutcomeCard({ o }: { o: OutcomeView }) {
  return (
    <div className={`outcome ${o.net.startsWith("-") ? "loss" : "win"}`}>
      <div className="outcome-head"><span className="okey">{o.key}</span><span>{o.label}</span></div>
      <div className="net"><span>Net P/L</span><b className={signClass(o.net)}>¥{o.net}</b><small>ROI {o.roi_pct}%</small></div>
      <table className="mini">
        <tbody>
          <tr><td>JC payout</td><td>{o.jc_payout}</td></tr>
          <tr><td>JC rebate</td><td>{o.jc_rebate}</td></tr>
          {o.crown.map((c) => (
            <tr key={c.name} className={c.placed ? "" : "muted"}>
              <td>{c.name.replace("Crown ", "")}<br /><small>{c.placed ? `stake ${c.stake} · ${c.result}` : "not placed"}</small></td>
              <td>pay {c.payout}<br /><small>rebate {c.rebate}</small></td>
            </tr>
          ))}
          <tr><td>Crown stake / rebate</td><td>{o.crown_stake_total} / {o.crown_rebate_total}</td></tr>
          <tr className="sep"><td>Gross turnover</td><td>{o.turnover}</td></tr>
          <tr><td>Net cash cost</td><td>{o.net_cash_cost}</td></tr>
          <tr><td>Total payouts</td><td>{o.payouts}</td></tr>
          <tr><td>Total rebates</td><td>{o.rebates}</td></tr>
        </tbody>
      </table>
    </div>
  );
}

function PlanPanel({ plan }: { plan: PlanView }) {
  const s = plan.summary;
  return (
    <div className="plan">
      <div className={`badge ${s.no_loss ? "ok" : "bad"}`}>{s.label}</div>
      <div className="stats">
        <Stat label="Best case" value={`¥${s.best}`} cls={signClass(s.best)} />
        <Stat label="Worst case" value={`¥${s.worst}`} cls={signClass(s.worst)} />
        <Stat label="Worst-case loss" value={`¥${s.worst_case_loss}`} />
        <Stat label="ROI range" value={`${s.roi_min_pct}% … ${s.roi_max_pct}%`} />
        <Stat label="Total turnover" value={`¥${s.total_turnover}`} />
        <Stat label="Crown stake / rebate" value={`¥${s.crown_total_stake} / ${s.crown_rebate_nominal}`} />
      </div>
      <h4>Bets</h4>
      <div className="table-wrap">
        <table className="bets">
          <thead><tr><th>Book</th><th>Bet</th><th>Odds</th><th>Stake</th><th>Win payout</th><th>When</th></tr></thead>
          <tbody>
            {plan.bets.map((b) => (
              <tr key={b.name}>
                <td>{b.book}</td><td>{b.name}</td>
                <td>{b.odds} {b.odds_source !== "current" && <em className={`tag ${b.odds_source}`}>{b.odds_source}</em>}</td>
                <td><b>{b.stake}</b></td><td>{b.winning_payout}</td><td>{b.condition}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h4>Outcomes</h4>
      <div className="outcomes">{plan.outcomes.map((o) => <OutcomeCard key={o.key} o={o} />)}</div>
      {[...plan.warnings, ...plan.notes].map((w) => <div key={w} className="warn">⚠ {w}</div>)}
    </div>
  );
}

// ---------------------------------------------------------------- settings
function SettingsPanel({ st, set }: { st: Settings; set: (s: Settings) => void }) {
  const [jcPct, setJcPct] = useState(fracToPct(st.jc_rebate.rate));
  const [crPct, setCrPct] = useState(fracToPct(st.crown_rebate.rate));
  const upd = (patch: Partial<Settings>) => set({ ...st, ...patch });
  const pct = (v: string, which: "jc_rebate" | "crown_rebate") => {
    which === "jc_rebate" ? setJcPct(v) : setCrPct(v);
    try { upd({ [which]: { ...st[which], rate: pctToFrac(v) } } as Partial<Settings>); }
    catch { upd({ [which]: { ...st[which], rate: v } } as Partial<Settings>); } // server rejects invalid
  };
  return (
    <div className="grid">
      <fieldset>
        <legend>JC</legend>
        <Field label="Rebate %" value={jcPct} onChange={(v) => pct(v, "jc_rebate")} />
        <label className="field"><span>Rebate eligibility</span>
          <select value={st.jc_rebate.eligibility} onChange={(e) => upd({ jc_rebate: { ...st.jc_rebate, eligibility: e.target.value as Settings["jc_rebate"]["eligibility"] } })}>
            <option value="all">Win and loss</option><option value="loss_only">Losing tickets only</option>
            <option value="win_only">Winning tickets only</option><option value="none">No rebate</option>
          </select></label>
        <label className="field"><span>Rebate timing</span>
          <select value={st.jc_rebate.timing} onChange={(e) => upd({ jc_rebate: { ...st.jc_rebate, timing: e.target.value as "upfront" | "on_settlement" } })}>
            <option value="upfront">Upfront (reduces payment)</option><option value="on_settlement">On settlement</option>
          </select></label>
        <label className="check"><input type="checkbox" checked={st.jc_rebate_confirmed} onChange={(e) => upd({ jc_rebate_confirmed: e.target.checked })} /> JC rebate terms confirmed</label>
        <Field label="Budget ¥" value={st.jc_budget} onChange={(v) => upd({ jc_budget: v })} />
        <Field label="Stake increment ¥" value={st.jc_increment} onChange={(v) => upd({ jc_increment: v })} />
        <label className="field"><span>Combined-odds rounding</span>
          <select value={st.jc_odds_rounding} onChange={(e) => upd({ jc_odds_rounding: e.target.value as Settings["jc_odds_rounding"] })}>
            <option value="none">None (exact)</option><option value="round2">Round to 0.01</option><option value="floor2">Truncate to 0.01</option>
          </select></label>
        <Field label="Payout cap ¥ (blank = none)" value={st.jc_payout_cap ?? ""} onChange={(v) => upd({ jc_payout_cap: v.trim() ? v : null })} />
      </fieldset>
      <fieldset>
        <legend>Crown</legend>
        <Field label="Rebate %" value={crPct} onChange={(v) => pct(v, "crown_rebate")} />
        <label className="field"><span>Rebate eligibility</span>
          <select value={st.crown_rebate.eligibility} onChange={(e) => upd({ crown_rebate: { ...st.crown_rebate, eligibility: e.target.value as Settings["crown_rebate"]["eligibility"] } })}>
            <option value="all">Win and loss</option><option value="loss_only">Losing bets only</option>
            <option value="win_only">Winning bets only</option><option value="none">No rebate</option>
          </select></label>
        <label className="check"><input type="checkbox" checked={st.crown_rebate.include_push} onChange={(e) => upd({ crown_rebate: { ...st.crown_rebate, include_push: e.target.checked } })} /> Pushed (refunded) stake earns rebate</label>
        <Field label="Budget ¥" value={st.crown_budget} onChange={(v) => upd({ crown_budget: v })} />
        <Field label="Stake increment ¥" value={st.crown_increment} onChange={(v) => upd({ crown_increment: v })} />
        <label className="check"><input type="checkbox" checked={st.prefer_crown_ending_3} onChange={(e) => upd({ prefer_crown_ending_3: e.target.checked })} /> Prefer stakes ending in 3 (only when it costs no profit)</label>
        <label className="check"><input type="checkbox" checked={st.crown_parlay_rules_confirmed} onChange={(e) => upd({ crown_parlay_rules_confirmed: e.target.checked })} /> Crown parlay rebate/settlement rules confirmed (enables parlay hedge)</label>
      </fieldset>
      <SaveDefaults st={st} />
    </div>
  );
}

function SaveDefaults({ st }: { st: Settings }) {
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { setMsg(""); }, [fingerprint(st)]);
  return (
    <div className="save-defaults">
      <button className="secondary" onClick={async () => {
        setErr(""); setMsg("");
        try { await api.saveSettings(st); setMsg("Saved. These settings load automatically next time."); }
        catch (e) { setErr((e as Error).message); }
      }}>Save as my default settings</button>
      {msg && <span className="okmsg inline">✓ {msg}</span>}
      {err && <div className="error">{err}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- staged follow-up (SIMULATION at actual odds)
export interface ActualH2 { stake: string; odds: OddsIn }

function Restage({ req, staged, onActual }: { req: PlanRequest; staged: PlanView; onActual: (a: ActualH2 | null) => void }) {
  const h1 = staged.bets.find((b) => b.name.includes("H1"))?.stake ?? "0";
  const [h1Stake, setH1] = useState(h1);
  const [result, setResult] = useState<"W" | "L">("W");
  const [actual, setActual] = useState<OddsIn>({ ...EMPTY_ODDS, format: req.crown_against_leg2.format, market: req.crown_against_leg2.market,
    team: req.crown_against_leg2.team, dc_kind: req.crown_against_leg2.dc_kind, line: req.crown_against_leg2.line });
  const [out, setOut] = useState<{ fp: string; plan: PlanView } | null>(null);
  const [err, setErr] = useState("");
  const inputs = { req, h1Stake, result, actual: result === "W" ? actual : null };
  const fresh = out !== null && isFresh(out.fp, inputs);
  // Latest inputs, read AFTER the request resolves; the gate drops superseded/unmounted responses.
  const currentFp = useRef(fingerprint(inputs));
  currentFp.current = fingerprint(inputs);
  const gate = useRef(new LatestGate());
  useEffect(() => {
    gate.current = new LatestGate(); // fresh gate per mount (StrictMode remounts in dev)
    return () => gate.current.dispose();
  }, []);
  useEffect(() => { setH1(h1); }, [staged]);
  useEffect(() => { if (!fresh) onActual(null); }, [fresh]);
  const run = async () => {
    setErr(""); setOut(null); onActual(null);
    const sent = { ...inputs };            // snapshot of exactly what is being sent
    const sentFp = fingerprint(sent);
    await runLatest(gate.current, sentFp, () => currentFp.current,
      () => api.restage({ ...sent.req, h1_stake: sent.h1Stake, leg1_result: sent.result, actual_crown_against_leg2: sent.actual }),
      (plan) => {
        setOut({ fp: sentFp, plan });
        const h2 = plan.bets.find((b) => b.name.includes("H2"));
        onActual(sent.result === "W" && h2 && sent.actual ? { stake: h2.stake, odds: sent.actual } : null);
      },
      (e) => setErr((e as Error).message));
  };
  return (
    <section className="card">
      <h3>After leg 1 settles</h3>
      <p className="hint">The staged plan sizes hedge 2 on <em className="tag projected">projected</em> odds. Once leg 1 is settled, enter what happened and the <em className="tag actual">actual</em> Crown odds available now — projected odds are never reused.</p>
      <div className="grid three">
        <label className="field"><span>Leg 1 result</span>
          <select value={result} onChange={(e) => setResult(e.target.value as "W" | "L")}>
            <option value="W">Leg 1 WON (JC ticket alive)</option><option value="L">Leg 1 LOST (JC ticket dead)</option>
          </select></label>
        <Field label="Crown H1 stake actually placed ¥" value={h1Stake} onChange={setH1} />
        {result === "W" && <OddsField label="ACTUAL Crown odds against leg 2" tag="actual" odds={actual} onChange={setActual} leg={req.legs[1]} hint="Required. Enter the odds available now." />}
      </div>
      <button onClick={run}>Recalculate</button>
      {err && <div className="error">{err}</div>}
      {out && !fresh && <div className="warn">⚠ Inputs changed — this recalculation is out of date. Press Recalculate.</div>}
      {out && fresh && (<><h3>{out.plan.name}</h3>{out.plan.actual_odds_used && <p className="hint">Hedge 2 uses actual decimal odds {out.plan.actual_odds_used}.</p>}<PlanPanel plan={out.plan} /></>)}
    </section>
  );
}

// ---------------------------------------------------------------- ACTUAL settlement recording
const KIND_LABEL: Record<CrownBetKind, string> = {
  against_leg1: "Single against leg 1", against_leg2: "Single against leg 2", parlay: "Parlay: leg 1 win + against leg 2",
};

function prefillBets(plan: PlanView, req: PlanRequest, actualH2: ActualH2 | null): CrownBetIn[] {
  const out: CrownBetIn[] = [];
  for (const b of plan.bets) {
    if (b.book !== "CROWN" || b.stake === "0.00") continue;
    if (b.name.includes("H1")) out.push({ kind: "against_leg1", stake: b.stake, odds: { ...req.crown_against_leg1 }, placed_after_leg1: false });
    else if (b.name.includes("H3")) out.push({ kind: "parlay", stake: b.stake, odds: { ...req.crown_against_leg2 }, parlay_leg1_win_odds: req.crown_leg1_win ? { ...req.crown_leg1_win } : { ...EMPTY_ODDS }, placed_after_leg1: false });
    else if (b.conditional) {
      // staged H2: NEVER prefill projected odds. Use the fresh actual-odds recalculation, else blank.
      out.push(actualH2
        ? { kind: "against_leg2", stake: actualH2.stake, odds: { ...actualH2.odds }, placed_after_leg1: true }
        : { kind: "against_leg2", stake: "", odds: { ...EMPTY_ODDS, market: req.crown_against_leg2.market, format: req.crown_against_leg2.format }, placed_after_leg1: true });
    } else out.push({ kind: "against_leg2", stake: b.stake, odds: { ...req.crown_against_leg2 }, placed_after_leg1: false });
  }
  return out;
}

function RecordActual({ req, plans, actualH2, onSaved }: { req: PlanRequest; plans: PlanResponse["plans"]; actualH2: ActualH2 | null; onSaved: () => void }) {
  const [source, setSource] = useState<PlanKey>("staged");
  const [bets, setBets] = useState<CrownBetIn[]>(() => prefillBets(plans.staged, req, actualH2));
  const [r1, setR1] = useState<"" | "W" | "L">("");
  const [r2, setR2] = useState<"" | "W" | "L" | "unsettled">("");
  const [removedNote, setRemovedNote] = useState("");
  // Leg 1 lost: the JC ticket is already lost. A staged second hedge cannot exist, and leg 2 may
  // be left unsettled (early settlement) - its result is never invented.
  const chooseR1 = (v: "" | "W" | "L") => {
    setR1(v);
    if (v !== "L" && r2 === "unsettled") setR2("");
    if (v === "L") {
      const staged = bets.filter((b) => b.placed_after_leg1);
      if (staged.length) {
        setBets(bets.filter((b) => !b.placed_after_leg1));
        setRemovedNote(`Removed ${staged.length} second hedge(s) marked "placed after leg 1" — no second hedge is placed when leg 1 loses.`);
      }
    } else setRemovedNote("");
  };
  const [date, setDate] = useState(today());
  const [desc, setDesc] = useState(`${req.legs.map((l) => l.match || "?").join(" + ")}`);
  const [confirm, setConfirm] = useState(false);
  const [preview, setPreview] = useState<{ fp: string; res: SettleResult; submissionId: string } | null>(null);
  const [err, setErr] = useState("");
  const [saved, setSaved] = useState("");
  const [saving, setSaving] = useState(false);
  const [backupWarning, setBackupWarning] = useState("");

  const body = (confirmed: boolean): SettleRequest => ({
    date, description: desc, note: "", legs: req.legs, jc_stake: req.jc_stake, crown_bets: bets,
    leg1_result: r1 as "W" | "L", leg2_result: r2 as "W" | "L" | "unsettled", confirm_actual: confirmed, settings: req.settings,
  });
  const formFp = fingerprint(body(false));
  const fresh = preview !== null && preview.fp === formFp;
  useEffect(() => { setConfirm(false); setSaved(""); }, [formFp]); // any edit revokes confirmation

  const load = (k: PlanKey) => { setSource(k); setBets(prefillBets(plans[k], req, actualH2)); setPreview(null); };
  const setBet = (i: number, patch: Partial<CrownBetIn>) => setBets(bets.map((b, j) => (j === i ? { ...b, ...patch } : b)));

  const doPreview = async () => {
    setErr(""); setPreview(null);
    if (!r1 || !r2) { setErr(r1 === "L" ? "Select leg 2's result, or 'Not settled yet' (leg 1 already lost)." : "Select the final result of both legs."); return; }
    // one idempotency key per confirmed preview: retrying a failed/unclear save can never record twice
    try { setPreview({ fp: formFp, res: await api.settlePreview(body(false)), submissionId: newSubmissionId() }); }
    catch (e) { setErr((e as Error).message); }
  };
  const save = async () => {
    if (!preview || saving) return;
    setErr(""); setSaving(true);
    try {
      const row = await api.settle({ ...body(true), submission_id: preview.submissionId });
      setSaved(row.duplicate ? "Already recorded earlier — no duplicate was written." : "Recorded as an ACTUAL settled transaction.");
      setBackupWarning(row.backup_warning ?? "");
      setPreview(null); onSaved();
    } catch (e) { setErr(`${(e as Error).message} — you can retry safely; it will not be recorded twice.`); }
    finally { setSaving(false); }
  };

  return (
    <section className="card actual">
      <h3>Record actual settled transaction</h3>
      <p className="hint">Plans above are <b>simulations</b>. The ledger only accepts bets you <b>actually placed</b>, at the odds you <b>actually got</b>, with <b>final</b> results. Figures are recomputed on the server.</p>
      <div className="row-wrap">
        <span className="muted">Prefill bets from:</span>
        {PLAN_TABS.map((t) => <button key={t.key} className={`chip ${source === t.key ? "active" : ""}`} onClick={() => load(t.key)}>{t.label}</button>)}
      </div>
      <p className="hint">JC ticket: ¥{req.jc_stake} @ {req.legs[0].jc_odds} × {req.legs[1].jc_odds}</p>
      {bets.map((b, i) => (
        <fieldset key={i} className="betrow">
          <legend>Crown bet {i + 1}</legend>
          <div className="grid three">
            <label className="field"><span>Bet</span>
              <select value={b.kind} onChange={(e) => setBet(i, { kind: e.target.value as CrownBetKind, parlay_leg1_win_odds: e.target.value === "parlay" ? b.parlay_leg1_win_odds ?? { ...EMPTY_ODDS } : null })}>
                {(Object.keys(KIND_LABEL) as CrownBetKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
              </select></label>
            <Field label="Stake actually placed ¥" value={b.stake} onChange={(v) => setBet(i, { stake: v })} />
            <OddsField label={b.kind === "parlay" ? "Actual odds against leg 2" : "Actual odds obtained"} tag="actual" odds={b.odds} onChange={(o) => setBet(i, { odds: o })}
              leg={b.kind === "against_leg1" ? req.legs[0] : req.legs[1]} />
            {b.kind === "parlay" && <OddsField label="Actual leg 1 WIN odds" tag="actual" odds={b.parlay_leg1_win_odds ?? EMPTY_ODDS} onChange={(o) => setBet(i, { parlay_leg1_win_odds: o })} leg={req.legs[0]} mode="same" />}
          </div>
          <div className="row-wrap">
            <label className="check"><input type="checkbox" checked={b.placed_after_leg1} onChange={(e) => setBet(i, { placed_after_leg1: e.target.checked })} /> Placed after leg 1 settled</label>
            <button className="link" onClick={() => setBets(bets.filter((_, j) => j !== i))}>Remove</button>
          </div>
        </fieldset>
      ))}
      <button className="link" onClick={() => setBets([...bets, { kind: "against_leg1", stake: "", odds: { ...EMPTY_ODDS }, placed_after_leg1: false }])}>+ Add Crown bet</button>
      <div className="grid three" style={{ marginTop: 12 }}>
        <label className="field"><span>Leg 1 FINAL result</span>
          <select value={r1} onChange={(e) => chooseR1(e.target.value as "" | "W" | "L")}><option value="">— select —</option><option value="W">JC leg 1 won</option><option value="L">JC leg 1 lost</option></select></label>
        <label className="field"><span>Leg 2 result</span>
          <select value={r2} onChange={(e) => setR2(e.target.value as "" | "W" | "L" | "unsettled")}>
            <option value="">— select —</option>
            {r1 === "L" && <option value="unsettled">Not settled yet — not needed (leg 1 lost)</option>}
            <option value="W">JC leg 2 won</option><option value="L">JC leg 2 lost</option>
          </select>
          {r1 === "W" && <small>Leg 1 won: the ticket is live until leg 2 settles.</small>}
        </label>
        <Field label="Date" mode="text" value={date} onChange={setDate} />
      </div>
      {removedNote && <div className="warn">ⓘ {removedNote}</div>}
      <Field label="Description" mode="text" value={desc} onChange={setDesc} />
      <button onClick={doPreview}>Calculate actual result</button>
      {err && <div className="error">{err}</div>}
      {preview && !fresh && <div className="warn">⚠ Inputs changed — calculate the actual result again before recording.</div>}
      {preview && fresh && (
        <div className="preview">
          <div className="stats">
            <Stat label="Outcome" value={preview.res.early_settlement ? "Leg 1 lost — final (leg 2 not needed)" : preview.res.scenario} />
            <Stat label="JC payout / rebate" value={`${preview.res.jc_payout} / ${preview.res.jc_rebate}`} />
            <Stat label="Crown stake / payout" value={`${preview.res.crown_total_stake} / ${preview.res.crown_payout}`} />
            <Stat label="Crown rebate" value={preview.res.crown_rebate} />
            <Stat label="Final P/L" value={`¥${preview.res.final_pnl}`} cls={signClass(preview.res.final_pnl)} />
          </div>
          {preview.res.details.warnings.map((w) => <div key={w} className="warn">⚠ {w}</div>)}
          <label className="check confirm"><input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
            I confirm these bets were actually placed at these stakes and odds, and the results shown are final.</label>
          <button className="primary" disabled={!confirm || saving} onClick={save}>{saving ? "Recording…" : "Record actual transaction"}</button>
        </div>
      )}
      {saved && <div className="okmsg">✓ {saved}</div>}
      {backupWarning && <div className="warn">⚠ {backupWarning}</div>}
    </section>
  );
}

// ---------------------------------------------------------------- ledger
function Ledger({ rows, reload }: { rows: LedgerRow[]; reload: () => void }) {
  const total = useMemo(() => { try { return fromCents(rows.reduce((a, r) => a + cents(r.final_pnl), 0n)); } catch { return "—"; } }, [rows]);
  return (
    <section className="card">
      <div className="row-between">
        <h3>Daily ledger</h3>
        <a className="button secondary" href="/api/ledger.csv">Export CSV</a>
      </div>
      <p className="hint">Stored locally in SQLite on this computer. <b>settled</b> = confirmed actual bets, computed by the server; <b>manual</b> = typed in. Total P/L: <b className={signClass(total)}>¥{total}</b></p>
      <div className="table-wrap">
        <table className="bets">
          <thead><tr><th>Date</th><th>Type</th><th>Description</th><th>JC stake</th><th>JC rebate</th><th>JC paid</th><th>Crown #</th><th>Crown stake</th><th>Crown rebate</th><th>P/L</th><th></th></tr></thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={11} className="muted">No records yet. Record a settled transaction from the calculator.</td></tr>}
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.date}</td><td><em className={`tag ${r.entry_type === "settled" ? "actual" : "placed"}`}>{r.entry_type}</em></td>
                <td>{r.description}</td><td>{r.jc_total_stake}</td><td>{r.jc_rebate}</td><td>{r.jc_actual_payment}</td>
                <td>{r.crown_hedge_count}</td><td>{r.crown_total_stake}</td><td>{r.crown_rebate}</td>
                <td className={signClass(r.final_pnl)}><b>{r.final_pnl}</b></td>
                <td><button className="link" onClick={async () => { if (confirm("Delete this record?")) { try { await api.delLedger(r.id); } catch (e) { alert((e as Error).message); } reload(); } }}>✕</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Backups rowsCount={rows.length} />
    </section>
  );
}

function Backups({ rowsCount }: { rowsCount: number }) {
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [list, setList] = useState<BackupInfo[]>([]);
  const [msg, setMsg] = useState("");
  const load = () => { api.system().then(setSys).catch(() => {}); api.backups().then(setList).catch(() => {}); };
  useEffect(load, [rowsCount]);
  return (
    <div className="backups">
      <h4>Storage & backups</h4>
      {sys && <p className="hint">Data folder: <code>{sys.data_dir}</code> — ledger, settings and backups are kept here permanently (not in the app folder). {sys.lan_mode ? "Phone access is ON (access key required)." : "Local-only mode."}</p>}
      {sys?.warnings?.map((w) => <div key={w} className="warn">⚠ {w}</div>)}
      <div className="row-wrap">
        <button className="secondary" onClick={async () => { try { const r = await api.backupNow(); setMsg(`Backup created: ${r.name}`); load(); } catch (e) { setMsg((e as Error).message); } }}>Back up now</button>
        <span className="muted">Automatic: daily on first use, and before every deletion. Last 30 kept.</span>
      </div>
      {msg && <div className="okmsg">{msg}</div>}
      <ul className="backup-list">
        {list.slice(0, 8).map((b) => <li key={b.name}><a href={`/api/backups/${encodeURIComponent(b.name)}`}>{b.name}</a> <span className="muted">{b.modified} · {(b.bytes / 1024).toFixed(0)} KB</span></li>)}
        {list.length === 0 && <li className="muted">No backups yet.</li>}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- app
export default function App() {
  const [view, setView] = useState<"scanner" | "calc" | "ledger">("scanner");  // scanner is the landing view
  const [settings, setSettings] = useState<Settings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [legs, setLegs] = useState<Leg[]>([
    { match: "", selection: "", jc_odds: "" },
    { match: "", selection: "", jc_odds: "" },
  ]);
  const [stake, setStake] = useState("1000");
  const [q1, setQ1] = useState<OddsIn>({ ...EMPTY_ODDS });
  const [q2, setQ2] = useState<OddsIn>({ ...EMPTY_ODDS });
  const [u1, setU1] = useState<OddsIn>({ ...EMPTY_ODDS });
  const [res, setRes] = useState<{ fp: string; req: PlanRequest; data: PlanResponse } | null>(null);
  const [actualH2, setActualH2] = useState<ActualH2 | null>(null);
  const [tab, setTab] = useState<PlanKey>("staged");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<LedgerRow[]>([]);

  const reload = () => api.ledger().then(setRows).catch(() => {});
  useEffect(() => { api.settings().then(setSettings).catch((e) => setErr(String(e))); reload(); }, []);

  const currentReq = (): PlanRequest | null => settings && ({
    legs, jc_stake: stake, crown_against_leg1: q1, crown_against_leg2: q2,
    crown_leg1_win: u1.value.trim() ? u1 : null, settings,
  });
  const cur = currentReq();
  const fresh = res !== null && cur !== null && isFresh(res.fp, cur);

  const patchLeg = (i: number, patch: Partial<Leg>) => setLegs(legs.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const setLeg = (i: number, k: "match" | "selection" | "jc_odds", v: string) =>
    setLegs(legs.map((l, j) => (j === i ? { ...l, [k]: v } : l)));

  const calc = async (preset?: PlanRequest) => {
    const req = preset ?? currentReq();
    if (!req) return;
    setErr(""); setBusy(true); setActualH2(null);
    try {
      const data = await api.plan(req);
      setRes({ fp: fingerprint(req), req, data }); setTab(data.recommended);
    } catch (e) { setErr((e as Error).message); setRes(null); }
    finally { setBusy(false); }
  };

  // Only values the user assigned AND ticked arrive here; they are sent as source "ocr", confirmed.
  const applyOcr = (items: OcrAssignment[]) => {
    const nl = legs.map((l) => ({ ...l }));
    let a1 = { ...q1 }, a2 = { ...q2 }, w1 = { ...u1 };
    const ocr = { source: "ocr" as const, confirmed: true };
    for (const it of items) {
      if (it.target === "jc1" || it.target === "jc2") {
        const i = it.target === "jc1" ? 0 : 1;
        nl[i] = { ...nl[i], jc_odds: it.value, odds_source: "ocr", odds_confirmed: true };
      // defence in depth (ScreenshotImport already blocks these): a Crown price needs the market the
      // user selected; a handicap line is only accepted into a field whose market IS "handicap".
      } else if (it.target === "q1" && a1.market) a1 = { ...a1, value: it.value, format: it.format, ...ocr };
      else if (it.target === "q2" && a2.market) a2 = { ...a2, value: it.value, format: it.format, ...ocr };
      else if (it.target === "u1" && w1.market) w1 = { ...w1, value: it.value, format: it.format, ...ocr };
      else if (it.target === "q1line" && a1.market === "handicap") a1 = { ...a1, line: it.value };
      else if (it.target === "q2line" && a2.market === "handicap") a2 = { ...a2, line: it.value };
    }
    setLegs(nl); setQ1(a1); setQ2(a2); setU1(w1);
  };

  const loadExample = () => {
    setLegs(EXAMPLE.legs); setStake(EXAMPLE.stake); setQ1(EXAMPLE.q1); setQ2(EXAMPLE.q2); setU1({ ...EMPTY_ODDS });
  };
  useEffect(() => {
    if (settings && new URLSearchParams(location.search).has("example") && !res) {
      loadExample();
      calc({ legs: EXAMPLE.legs, jc_stake: EXAMPLE.stake, crown_against_leg1: EXAMPLE.q1, crown_against_leg2: EXAMPLE.q2, crown_leg1_win: null, settings });
    }
  }, [settings]);

  return (
    <div className="app">
      <header>
        <h1>ORION <small>hedge calculator</small></h1>
        <nav>
          <button className={view === "scanner" ? "active" : ""} onClick={() => setView("scanner")}>Scanner & plans</button>
          <button className={view === "calc" ? "active" : ""} onClick={() => setView("calc")}>2-leg calculator</button>
          <button className={view === "ledger" ? "active" : ""} onClick={() => setView("ledger")}>Ledger ({rows.length})</button>
        </nav>
      </header>

      {view === "scanner" ? <Scanner /> : view === "ledger" ? <Ledger rows={rows} reload={reload} /> : (
        <main>
          <ScreenshotImport markets={{ q1: q1.market, q2: q2.market, u1: u1.market, sided: { q1: hasSide(q1), q2: hasSide(q2), u1: hasSide(u1) } }} onApply={applyOcr} />
          <section className="card">
            <div className="row-between">
              <h3>JC two-leg accumulator</h3>
              <button className="link" onClick={loadExample}>Load example (test odds)</button>
            </div>
            <div className="grid legs">
              {legs.map((l, i) => (
                <fieldset key={i}>
                  <legend>Leg {i + 1}</legend>
                  <Field label="Match" mode="text" value={l.match} onChange={(v) => setLeg(i, "match", v)} placeholder="Home v Away" />
                  <Field label="Selection" mode="text" value={l.selection} onChange={(v) => setLeg(i, "selection", v)} placeholder="e.g. Home win" />
                  <Field label="JC decimal odds" value={l.jc_odds} onChange={(v) => setLeg(i, "jc_odds", v)} placeholder="e.g. 1.80" />
                  <div className="grid two">
                    <Field label="Team 1 (as on JC ticket)" mode="text" value={l.team1 ?? ""} onChange={(v) => patchLeg(i, { team1: v })} placeholder="first-listed team" />
                    <Field label="Team 2 (as on JC ticket)" mode="text" value={l.team2 ?? ""} onChange={(v) => patchLeg(i, { team2: v })} placeholder="second-listed team" />
                  </div>
                  <div className="grid two">
                    <label className="field"><span>JC market</span>
                      <select value={l.jc_market ?? "1x2"} onChange={(e) => patchLeg(i, { jc_market: e.target.value as "1x2" | "handicap", jc_line: e.target.value === "handicap" ? l.jc_line ?? "" : null })}>
                        <option value="1x2">胜平负 (1X2)</option><option value="handicap">让球胜平负 (JC handicap)</option>
                      </select></label>
                    {l.jc_market === "handicap" && <Field label="JC line for Team 1 (e.g. -1)" value={l.jc_line ?? ""} onChange={(v) => patchLeg(i, { jc_line: v })} />}
                  </div>
                  <label className="field"><span>Exact JC pick</span>
                    <select value={l.jc_pick ?? ""} onChange={(e) => patchLeg(i, { jc_pick: (e.target.value || null) as Leg["jc_pick"] })}>
                      <option value="">— select —</option>
                      <option value="team1">{(l.team1 || "Team 1") + " win"}</option>
                      <option value="draw">Draw</option>
                      <option value="team2">{(l.team2 || "Team 2") + " win"}</option>
                    </select></label>
                </fieldset>
              ))}
            </div>
            <Field label="JC stake ¥" value={stake} onChange={setStake} hint={settings ? `Multiple of ¥${settings.jc_increment}` : undefined} />
          </section>

          <section className="card">
            <h3>Crown hedge odds</h3>
            <p className="hint">Each Crown bet must win <b>exactly</b> on the outcomes where the JC pick loses (including the <b>draw</b>) and lose exactly where it wins — no push, no half results. Choose the market, the <b>team the Crown bet is on</b> and the line <b>with its sign as quoted for that team</b>; ORION never guesses the side from team names, favourites or "home/away". If the check shows NO VALID HEDGE, no stake is calculated.</p>
            <div className="grid three">
              <OddsField label="Against leg 1" odds={q1} onChange={setQ1} leg={legs[0]} />
              <OddsField label="Against leg 2 (now)" odds={q2} onChange={setQ2} leg={legs[1]} hint="Used as PROJECTED odds for the staged plan." />
              <OddsField label="Leg 1 WIN at Crown (optional)" odds={u1} onChange={setU1} leg={u1.market ? legs[0] : undefined} mode="same"
                hint={settings?.crown_parlay_rules_confirmed ? "Enables a Crown 2-leg parlay hedge." : "Parlay hedge disabled until Crown parlay rules are confirmed in settings."} />
            </div>
          </section>

          <section className="card">
            <button className="link" onClick={() => setShowSettings(!showSettings)}>{showSettings ? "▾" : "▸"} Rebates, budgets & rules</button>
            {settings && !showSettings && (
              <p className="hint">JC rebate {fracToPct(settings.jc_rebate.rate)}% · Crown rebate {fracToPct(settings.crown_rebate.rate)}% · Budgets JC ¥{settings.jc_budget} / Crown ¥{settings.crown_budget}</p>
            )}
            {settings && showSettings && <SettingsPanel st={settings} set={setSettings} />}
          </section>

          <button className="primary" disabled={busy || !settings} onClick={() => calc()}>{busy ? "Calculating…" : "Calculate hedge plans"}</button>
          {err && <div className="error">{err}</div>}

          {res && !fresh && (
            <div className="stale card">⚠ Inputs changed since the last calculation. Previous results were cleared — press <b>Calculate hedge plans</b> again.</div>
          )}

          {res && fresh && (
            <>
              <section className="card">
                <div className="simbanner">SIMULATION — current/projected odds. Not a record of actual bets.</div>
                <h3>JC ticket</h3>
                <div className="stats">
                  <Stat label="Combined odds" value={res.data.jc.combined_odds} />
                  <Stat label="Gross stake" value={`¥${res.data.jc.gross_stake}`} />
                  <Stat label="Rebate" value={`¥${res.data.jc.rebate}`} />
                  <Stat label="Actual payment" value={`¥${res.data.jc.actual_payment}`} />
                  <Stat label="Winning payout" value={`¥${res.data.jc.winning_payout}`} />
                </div>
              </section>
              <section className="card">
                <div className="tabs">
                  {PLAN_TABS.map((t) => (
                    <button key={t.key} className={tab === t.key ? "active" : ""} onClick={() => setTab(t.key)}>
                      {t.label}<small className={signClass(res.data.plans[t.key].summary.worst)}>worst ¥{res.data.plans[t.key].summary.worst}</small>
                      {res.data.recommended === t.key && <em className="tag rec">best</em>}
                    </button>
                  ))}
                </div>
                {res.data.recommended === tab && <p className="hint">Recommended: {res.data.recommendation_note}</p>}
                <h3>{res.data.plans[tab].name}</h3>
                <PlanPanel plan={res.data.plans[tab]} />
              </section>
              {tab === "staged" && <Restage req={res.req} staged={res.data.plans.staged} onActual={setActualH2} />}
              <RecordActual key={res.fp + (actualH2 ? fingerprint(actualH2) : "")} req={res.req} plans={res.data.plans} actualH2={actualH2} onSaved={reload} />
              <section className="card">
                <h4>Assumptions</h4>
                <ul className="assumptions">{res.data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
              </section>
            </>
          )}
        </main>
      )}
      <footer>Analysis only · no bets are placed · no guaranteed or risk-free profit · OCR values must be confirmed by you</footer>
    </div>
  );
}
