import { useEffect, useMemo, useState } from "react";
import {
  api, cents, fracToPct, fromCents, pctToFrac,
  LedgerRow, OddsFormat, OddsIn, OutcomeView, PlanRequest, PlanResponse, PlanView, Settings,
} from "./api";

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
    { match: "Example A v B", selection: "A win", jc_odds: "1.80" },
    { match: "Example C v D", selection: "C win", jc_odds: "1.90" },
  ],
  stake: "1000", q1: "0.95", q2: "0.90", u1: "0.90",
};
const signClass = (v: string) => (v.startsWith("-") ? "neg" : v === "0.00" ? "" : "pos");

// ---------------------------------------------------------------- small inputs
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

function OddsField(p: { label: string; odds: OddsIn; onChange: (o: OddsIn) => void; hint?: string; tag?: string }) {
  return (
    <label className="field">
      <span>{p.label} {p.tag && <em className={`tag ${p.tag}`}>{p.tag}</em>}</span>
      <div className="odds-row">
        <input value={p.odds.value} inputMode="decimal" placeholder={p.odds.format === "hk" ? "e.g. 0.95" : "e.g. 1.95"}
          onChange={(e) => p.onChange({ ...p.odds, value: e.target.value })} />
        <select value={p.odds.format} onChange={(e) => p.onChange({ ...p.odds, format: e.target.value as OddsFormat })}>
          <option value="hk">HK</option>
          <option value="decimal">Decimal</option>
        </select>
      </div>
      {p.hint && <small>{p.hint}</small>}
    </label>
  );
}

function Stat(p: { label: string; value: string; cls?: string }) {
  return <div className="stat"><span>{p.label}</span><b className={p.cls}>{p.value}</b></div>;
}

// ---------------------------------------------------------------- plan views
function OutcomeCard({ o }: { o: OutcomeView }) {
  return (
    <div className={`outcome ${o.net.startsWith("-") ? "loss" : "win"}`}>
      <div className="outcome-head">
        <span className="okey">{o.key}</span>
        <span>{o.label}</span>
      </div>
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
          <tr className="sep"><td>Gross turnover</td><td>{o.turnover}</td></tr>
          <tr><td>Net cash cost</td><td>{o.net_cash_cost}</td></tr>
          <tr><td>Total payouts</td><td>{o.payouts}</td></tr>
          <tr><td>Total rebates</td><td>{o.rebates}</td></tr>
        </tbody>
      </table>
    </div>
  );
}

function PlanPanel({ plan, onSave }: { plan: PlanView; onSave: (o: OutcomeView, plan: PlanView) => void }) {
  const [saveKey, setSaveKey] = useState(plan.outcomes[0]?.key ?? "");
  useEffect(() => setSaveKey(plan.outcomes[0]?.key ?? ""), [plan]);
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
      <div className="save-row">
        <select value={saveKey} onChange={(e) => setSaveKey(e.target.value)}>
          {plan.outcomes.map((o) => <option key={o.key} value={o.key}>{o.key} {o.label}</option>)}
        </select>
        <button className="secondary" onClick={() => { const o = plan.outcomes.find((x) => x.key === saveKey); if (o) onSave(o, plan); }}>
          Save actual result to ledger
        </button>
      </div>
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
    try { upd({ [which]: { ...st[which], rate: pctToFrac(v) } } as Partial<Settings>); } catch { /* keep last valid */ }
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
      </fieldset>
    </div>
  );
}

// ---------------------------------------------------------------- staged follow-up
function Restage({ req, staged, onSave }: { req: PlanRequest; staged: PlanView; onSave: (o: OutcomeView, p: PlanView) => void }) {
  const h1 = staged.bets.find((b) => b.name.includes("H1"))?.stake ?? "0";
  const [h1Stake, setH1] = useState(h1);
  const [result, setResult] = useState<"W" | "L">("W");
  const [actual, setActual] = useState<OddsIn>({ value: "", format: req.crown_against_leg2.format });
  const [out, setOut] = useState<PlanView | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setH1(h1); setOut(null); }, [staged]);
  const run = async () => {
    setErr(""); setOut(null);
    try {
      setOut(await api.restage({ ...req, h1_stake: h1Stake, leg1_result: result, actual_crown_against_leg2: result === "W" ? actual : null }));
    } catch (e) { setErr((e as Error).message); }
  };
  return (
    <section className="card">
      <h3>After leg 1 settles</h3>
      <p className="hint">The staged plan above sizes hedge 2 on <em className="tag projected">projected</em> odds. Once leg 1 is settled, enter what actually happened and the <em className="tag actual">actual</em> current Crown odds — projected odds are never reused.</p>
      <div className="grid three">
        <label className="field"><span>Leg 1 result</span>
          <select value={result} onChange={(e) => setResult(e.target.value as "W" | "L")}>
            <option value="W">Leg 1 WON (JC ticket alive)</option><option value="L">Leg 1 LOST (JC ticket dead)</option>
          </select></label>
        <Field label="Crown H1 stake actually placed ¥" value={h1Stake} onChange={setH1} />
        {result === "W" && <OddsField label="ACTUAL Crown odds against leg 2" tag="actual" odds={actual} onChange={setActual} hint="Required. Enter the odds available now." />}
      </div>
      <button onClick={run}>Recalculate</button>
      {err && <div className="error">{err}</div>}
      {out && (<><h3>{out.name}</h3>{out.actual_odds_used && <p className="hint">Hedge 2 uses actual decimal odds {out.actual_odds_used}.</p>}<PlanPanel plan={out} onSave={onSave} /></>)}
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
      <p className="hint">Records are stored locally in SQLite on this computer. Total P/L: <b className={signClass(total)}>¥{total}</b></p>
      <div className="table-wrap">
        <table className="bets">
          <thead><tr><th>Date</th><th>Description</th><th>JC stake</th><th>JC rebate</th><th>JC paid</th><th>Crown #</th><th>Crown stake</th><th>Crown rebate</th><th>P/L</th><th></th></tr></thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={10} className="muted">No records yet. Save a result from a plan.</td></tr>}
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.date}</td><td>{r.description}</td><td>{r.jc_total_stake}</td><td>{r.jc_rebate}</td><td>{r.jc_actual_payment}</td>
                <td>{r.crown_hedge_count}</td><td>{r.crown_total_stake}</td><td>{r.crown_rebate}</td>
                <td className={signClass(r.final_pnl)}><b>{r.final_pnl}</b></td>
                <td><button className="link" onClick={async () => { if (confirm("Delete this record?")) { await api.delLedger(r.id); reload(); } }}>✕</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- app
export default function App() {
  const [view, setView] = useState<"calc" | "ledger">("calc");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [legs, setLegs] = useState([
    { match: "", selection: "", jc_odds: "" },
    { match: "", selection: "", jc_odds: "" },
  ]);
  const [stake, setStake] = useState("1000");
  const [q1, setQ1] = useState<OddsIn>({ value: "", format: "hk" });
  const [q2, setQ2] = useState<OddsIn>({ value: "", format: "hk" });
  const [u1, setU1] = useState<OddsIn>({ value: "", format: "hk" });
  const [res, setRes] = useState<PlanResponse | null>(null);
  const [lastReq, setLastReq] = useState<PlanRequest | null>(null);
  const [tab, setTab] = useState<PlanKey>("staged");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<LedgerRow[]>([]);
  const [toast, setToast] = useState("");

  const reload = () => api.ledger().then(setRows).catch(() => {});
  useEffect(() => { api.defaults().then(setSettings).catch((e) => setErr(String(e))); reload(); }, []);

  const setLeg = (i: number, k: "match" | "selection" | "jc_odds", v: string) =>
    setLegs(legs.map((l, j) => (j === i ? { ...l, [k]: v } : l)));

  const loadExample = () => {
    setLegs(EXAMPLE.legs); setStake(EXAMPLE.stake);
    setQ1({ value: EXAMPLE.q1, format: "hk" }); setQ2({ value: EXAMPLE.q2, format: "hk" }); setU1({ value: EXAMPLE.u1, format: "hk" });
  };
  useEffect(() => {
    if (settings && new URLSearchParams(location.search).has("example") && !res) {
      loadExample();
      calc({ legs: EXAMPLE.legs, jc_stake: EXAMPLE.stake, crown_against_leg1: { value: EXAMPLE.q1, format: "hk" },
        crown_against_leg2: { value: EXAMPLE.q2, format: "hk" }, crown_leg1_win: { value: EXAMPLE.u1, format: "hk" }, settings });
    }
  }, [settings]);

  const calc = async (preset?: PlanRequest) => {
    if (!settings) return;
    setErr(""); setBusy(true);
    const req: PlanRequest = preset ?? {
      legs, jc_stake: stake, crown_against_leg1: q1, crown_against_leg2: q2,
      crown_leg1_win: u1.value.trim() ? u1 : null, settings,
    };
    try {
      const r = await api.plan(req);
      setRes(r); setLastReq(req); setTab(r.recommended);
    } catch (e) { setErr((e as Error).message); setRes(null); }
    finally { setBusy(false); }
  };

  const saveToLedger = async (o: OutcomeView, plan: PlanView) => {
    const placed = o.crown.filter((c) => c.placed);
    const desc = `${legs.map((l) => l.match || "?").join(" + ")} · ${plan.name} · ${o.key}`;
    try {
      await api.addLedger({
        date: today(), description: desc,
        jc_total_stake: plan.summary.jc_gross_stake, jc_rebate: o.jc_rebate, jc_actual_payment: plan.summary.jc_actual_payment,
        crown_hedge_count: placed.length,
        crown_total_stake: fromCents(placed.reduce((a, c) => a + cents(c.stake), 0n)),
        crown_rebate: fromCents(o.crown.reduce((a, c) => a + cents(c.rebate), 0n)),
        final_pnl: o.net, note: "",
      });
      setToast(`Saved ${o.key} (¥${o.net}) to ledger`); setTimeout(() => setToast(""), 3000);
      reload();
    } catch (e) { setErr((e as Error).message); }
  };

  return (
    <div className="app">
      <header>
        <h1>ORION <small>hedge calculator</small></h1>
        <nav>
          <button className={view === "calc" ? "active" : ""} onClick={() => setView("calc")}>Calculator</button>
          <button className={view === "ledger" ? "active" : ""} onClick={() => setView("ledger")}>Ledger ({rows.length})</button>
        </nav>
      </header>
      {toast && <div className="toast">{toast}</div>}

      {view === "ledger" ? <Ledger rows={rows} reload={reload} /> : (
        <main>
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
                </fieldset>
              ))}
            </div>
            <Field label="JC stake ¥" value={stake} onChange={setStake} />
          </section>

          <section className="card">
            <h3>Crown hedge odds</h3>
            <p className="hint">Enter odds for the Crown bet that wins exactly when the JC leg loses (e.g. double chance or handicap against the JC pick).</p>
            <div className="grid three">
              <OddsField label="Against leg 1" odds={q1} onChange={setQ1} />
              <OddsField label="Against leg 2 (now)" odds={q2} onChange={setQ2} hint="Used as PROJECTED odds for the staged plan." />
              <OddsField label="Leg 1 WIN at Crown (optional)" odds={u1} onChange={setU1} hint="Enables a Crown 2-leg parlay hedge (leg 1 win × leg 2 against)." />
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

          {res && lastReq && (
            <>
              <section className="card">
                <h3>JC ticket</h3>
                <div className="stats">
                  <Stat label="Combined odds" value={res.jc.combined_odds} />
                  <Stat label="Gross stake" value={`¥${res.jc.gross_stake}`} />
                  <Stat label="Rebate" value={`¥${res.jc.rebate}`} />
                  <Stat label="Actual payment" value={`¥${res.jc.actual_payment}`} />
                  <Stat label="Winning payout" value={`¥${res.jc.winning_payout}`} />
                </div>
              </section>
              <section className="card">
                <div className="tabs">
                  {PLAN_TABS.map((t) => (
                    <button key={t.key} className={tab === t.key ? "active" : ""} onClick={() => setTab(t.key)}>
                      {t.label}<small className={signClass(res.plans[t.key].summary.worst)}>worst ¥{res.plans[t.key].summary.worst}</small>
                      {res.recommended === t.key && <em className="tag rec">best</em>}
                    </button>
                  ))}
                </div>
                {res.recommended === tab && <p className="hint">Recommended: {res.recommendation_note}</p>}
                <h3>{res.plans[tab].name}</h3>
                <PlanPanel plan={res.plans[tab]} onSave={saveToLedger} />
              </section>
              {tab === "staged" && <Restage req={lastReq} staged={res.plans.staged} onSave={saveToLedger} />}
              <section className="card">
                <h4>Assumptions</h4>
                <ul className="assumptions">{res.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
              </section>
            </>
          )}
        </main>
      )}
      <footer>Analysis only · manual odds · no bets are placed · OCR input arrives in M3</footer>
    </div>
  );
}
