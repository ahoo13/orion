import { useEffect, useRef, useState } from "react";
import { isOffered, quoteDeadline, refreshPicks } from "./scannerFreshness";
import type { Sport, Sel, Market, Fixture, Feed, Crown, Slip } from "./scannerFreshness";
import { fingerprint } from "./stale";
import { fracToPct, pctToFrac } from "./api";

// ---------------------------------------------------------------- types (mirror orion/api/workstation.py)
interface Rebate { rate: string; eligibility: string; include_push: boolean; timing: string }
interface WsSettings {
  jc_single_football: Rebate; jc_parlay_football: Rebate; jc_single_basketball: Rebate; jc_parlay_basketball: Rebate;
  crown_single: Rebate; jc_rebates_confirmed: boolean; jc_stake: string; jc_budget: string; crown_budget: string;
  jc_increment: string; crown_increment: string; prefer_crown_ending_3: boolean; jc_payout_cap: string | null;
  min_legs: number; max_legs: number; include_singles: boolean; crown_quote_max_age_min: number; exact_top: number; auto_refresh_sec: number;
}
interface PlanOutcome { outcome: string; turnover: string; payouts: string; rebates: string; net: string; bets: { bet: string; stake: string; payout: string; rebate: string; result: string }[] }
interface Plan {
  id: string; type: "single" | "parlay"; sport: Sport; n_legs: number; category: string; label: string; flags: string[];
  legs: { num: string; league: string; kickoff: string; match: string; market: string; pick: string; jc_odds: string; jc_updated: string; crown: string; crown_odds: string; crown_quote_time: string | null }[];
  jc: { stake: string; odds: string; rebate: string; cash_cost: string; payout_if_win: string };
  hedges: { name: string; crown: string; odds: string; stake: string; when: string; quote_time: string | null }[];
  outcomes: PlanOutcome[]; worst: string; best: string; total_capital: string; roi_worst_pct: string; warnings: string[]; computed_at: string;
}
interface LegStatus { fixture_id: string; pick: string; status: string; reasons: string[]; stale: boolean }
interface RankResult { computed_at: string; legs: LegStatus[]; guaranteed: Plan[]; conditional: Plan[]; candidates: number; exactly_solved: number; truncated: boolean; errors: string[]; assumptions: string[] }

async function j<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
  const x = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof x.detail === "string" ? x.detail : JSON.stringify(x.detail ?? r.statusText));
  return x as T;
}

const EMPTY_CROWN: Crown = { market: null, team: null, line: null, dc_kind: null, side: null, value: "", format: "hk", source: "manual", confirmed: false, entered_at: null };
const signCls = (v: string) => (v.startsWith("-") ? "neg" : v === "0.00" ? "" : "pos");
const ago = (iso: string | null) => (iso ? `${Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000))}s ago` : "never");

function selOf(s: Slip) {
  const m = s.fixture.markets.find((x) => x.code === s.code)!;
  return { m, sel: m.selections.find((x) => x.pick === s.pick)! };
}
function legPayload(s: Slip, feedStatus: string) {
  const { m, sel } = selOf(s);
  return {
    fixture_id: s.fixture.id, sport: s.fixture.sport, num: s.fixture.num, league: s.fixture.league, kickoff: s.fixture.kickoff,
    home: s.fixture.home, away: s.fixture.away, market_code: m.code, market_kind: m.kind, line: m.line, pick: s.pick,
    jc_odds: sel.odds, jc_updated: m.updated, jc_status: feedStatus, single: m.single, parlay: m.parlay, crown: s.crown,
  };
}

// ---------------------------------------------------------------- Crown quote editor (manual entry; Crown is never scraped)
function CrownEditor({ slip, onChange, status }: { slip: Slip; onChange: (c: Crown) => void; status?: LegStatus }) {
  const c = slip.crown, f = slip.fixture, { m } = selOf(slip);
  const markets: [Crown["market"], string][] = f.sport === "football"
    ? [["double_chance", "Double chance"], ["handicap", "Handicap (half-ball)"], ["moneyline", "Win only (draw loses)"]]
    : m.kind === "total" ? [["total", "Total points"]] : [["moneyline", "Moneyline (incl. OT)"], ["handicap", "Spread"]];
  // a price belongs to one exact market + side: changing either clears it (as in odds.ts)
  const edit = (patch: Partial<Crown>, sideChange = false) => {
    const clear = sideChange && c.value.trim() !== "";
    onChange({ ...c, ...patch, ...(clear ? { value: "", entered_at: null } : {}) });
  };
  return (
    <div className="crown-editor">
      <select value={c.market ?? ""} onChange={(e) => edit({ market: (e.target.value || null) as Crown["market"], team: null, line: null, dc_kind: null, side: null }, true)}>
        <option value="">— Crown market —</option>
        {markets.map(([k, l]) => <option key={k!} value={k!}>{l}</option>)}
      </select>
      {(c.market === "handicap" || c.market === "moneyline") && (
        <select value={c.team ?? ""} onChange={(e) => edit({ team: e.target.value || null }, true)}>
          <option value="">— Crown bet on —</option><option value={f.home}>{f.home}</option><option value={f.away}>{f.away}</option>
        </select>)}
      {c.market === "double_chance" && (
        <select value={c.dc_kind === "either_team" ? "either" : c.team ? `tod:${c.team}` : ""}
          onChange={(e) => { const v = e.target.value; edit(v === "either" ? { dc_kind: "either_team", team: null } : v ? { dc_kind: "team_or_draw", team: v.slice(4) } : { dc_kind: null, team: null }, true); }}>
          <option value="">— which —</option><option value={`tod:${f.home}`}>{f.home} or draw</option>
          <option value={`tod:${f.away}`}>{f.away} or draw</option><option value="either">Either team (no draw)</option>
        </select>)}
      {c.market === "total" && (
        <select value={c.side ?? ""} onChange={(e) => edit({ side: (e.target.value || null) as Crown["side"] }, true)}>
          <option value="">— over/under —</option><option value="over">Over</option><option value="under">Under</option>
        </select>)}
      {(c.market === "handicap" || c.market === "total") && (
        <input className="w-line" placeholder={c.market === "total" ? "197.5" : "+0.5"} value={c.line ?? ""} onChange={(e) => edit({ line: e.target.value }, true)} />)}
      <input className="w-price" placeholder="price" inputMode="decimal" value={c.value}
        onChange={(e) => edit({ value: e.target.value, entered_at: new Date().toISOString() })} />
      <select value={c.format} onChange={(e) => edit({ format: e.target.value as Crown["format"] }, true)}>
        <option value="hk">HK</option><option value="decimal">Dec</option>
      </select>
      {status && (status.status === "ok"
        ? <span className="hedge ok">✓ valid hedge{status.stale ? " · stale" : ""}</span>
        : <span className={`hedge ${status.status === "needs_crown" ? "" : "bad"}`}>{status.status === "needs_crown" ? "enter Crown quote" : status.reasons[0]}</span>)}
      {c.entered_at && <small className="muted"> quote {ago(c.entered_at)}</small>}
    </div>
  );
}

// ---------------------------------------------------------------- plan card + detail
function PlanCard({ p, rank, open, onToggle }: { p: Plan; rank: number; open: boolean; onToggle: () => void }) {
  return (
    <div className={`plan-card ${p.category}`}>
      <button className="plan-head" onClick={onToggle}>
        <span className="rank">#{rank}</span>
        <span className="ptype">{p.type === "parlay" ? `${p.n_legs}-leg parlay` : "single"} · {p.sport}</span>
        <span className="plegs">{p.legs.map((l) => `${l.num} ${l.pick}`).join("  ×  ")}</span>
        <b className={signCls(p.worst)}>worst ¥{p.worst}</b>
        <span className="muted">best ¥{p.best} · ROI {p.roi_worst_pct}% · capital ¥{p.total_capital}</span>
      </button>
      {p.flags.length > 0 && <div className="warn">⚠ {p.flags.join(" · ")}</div>}
      {open && (
        <div className="plan-detail">
          <div className={`badge ${p.category === "guaranteed" ? "ok" : "bad"}`}>{p.label}</div>
          <div className="table-wrap"><table className="bets">
            <thead><tr><th>#</th><th>Fixture</th><th>Kickoff (BJT)</th><th>JC pick</th><th>JC odds</th><th>Crown hedge</th><th>Crown odds</th><th>Quote time</th></tr></thead>
            <tbody>{p.legs.map((l, i) => <tr key={i}><td>{l.num}</td><td>{l.league} {l.match}</td><td>{l.kickoff}</td><td>{l.market} · {l.pick}</td><td>{l.jc_odds}<br /><small className="muted">{l.jc_updated}</small></td><td>{l.crown}</td><td>{l.crown_odds}</td><td><small>{l.crown_quote_time ?? "—"}</small></td></tr>)}</tbody>
          </table></div>
          <div className="stats">
            <div className="stat"><span>JC stake / odds</span><b>¥{p.jc.stake} @ {p.jc.odds}</b></div>
            <div className="stat"><span>JC rebate / cash cost</span><b>¥{p.jc.rebate} / ¥{p.jc.cash_cost}</b></div>
            <div className="stat"><span>JC payout if all win</span><b>¥{p.jc.payout_if_win}</b></div>
            {p.hedges.map((h) => <div key={h.name} className="stat"><span>{h.name}: {h.crown} @ {h.odds}</span><b>¥{h.stake}</b><small>{h.when}</small></div>)}
          </div>
          <div className="table-wrap"><table className="bets">
            <thead><tr><th>Outcome</th><th>Turnover</th><th>Payouts</th><th>Rebates</th><th>Net P/L</th><th>Bets</th></tr></thead>
            <tbody>{p.outcomes.map((o) => <tr key={o.outcome}><td>{o.outcome}</td><td>{o.turnover}</td><td>{o.payouts}</td><td>{o.rebates}</td><td className={signCls(o.net)}><b>{o.net}</b></td>
              <td><small>{o.bets.map((b) => `${b.bet}: ${b.stake} → ${b.payout} (${b.result}, rebate ${b.rebate})`).join(" · ")}</small></td></tr>)}</tbody>
          </table></div>
          {p.warnings.map((w) => <div key={w} className="warn">⚠ {w}</div>)}
          <small className="muted">computed {p.computed_at}</small>
        </div>)}
    </div>
  );
}

// ---------------------------------------------------------------- settings
function RebateRow({ label, r, set }: { label: string; r: Rebate; set: (r: Rebate) => void }) {
  const [pct, setPct] = useState(fracToPct(r.rate));
  useEffect(() => setPct(fracToPct(r.rate)), [r.rate]);
  return (
    <label className="field"><span>{label}</span>
      <div className="odds-row">
        <input value={pct} inputMode="decimal" onChange={(e) => { setPct(e.target.value); try { set({ ...r, rate: pctToFrac(e.target.value) }); } catch { /* invalid -> keep last */ } }} />
        <select value={r.eligibility} onChange={(e) => set({ ...r, eligibility: e.target.value })}>
          <option value="all">win+loss</option><option value="loss_only">loss only</option><option value="win_only">win only</option><option value="none">none</option>
        </select>
      </div></label>
  );
}

function SettingsBox({ st, set }: { st: WsSettings; set: (s: WsSettings) => void }) {
  const [msg, setMsg] = useState("");
  const upd = (p: Partial<WsSettings>) => set({ ...st, ...p });
  return (
    <div className="grid ws-settings">
      <RebateRow label="JC single · football %" r={st.jc_single_football} set={(r) => upd({ jc_single_football: r })} />
      <RebateRow label="JC parlay · football %" r={st.jc_parlay_football} set={(r) => upd({ jc_parlay_football: r })} />
      <RebateRow label="JC single · basketball %" r={st.jc_single_basketball} set={(r) => upd({ jc_single_basketball: r })} />
      <RebateRow label="JC parlay · basketball %" r={st.jc_parlay_basketball} set={(r) => upd({ jc_parlay_basketball: r })} />
      <RebateRow label="Crown rebate %" r={st.crown_single} set={(r) => upd({ crown_single: r })} />
      <label className="field"><span>JC stake ¥</span><input value={st.jc_stake} onChange={(e) => upd({ jc_stake: e.target.value })} /></label>
      <label className="field"><span>JC / Crown budget ¥</span><div className="odds-row"><input value={st.jc_budget} onChange={(e) => upd({ jc_budget: e.target.value })} /><input value={st.crown_budget} onChange={(e) => upd({ crown_budget: e.target.value })} /></div></label>
      <label className="field"><span>Parlay legs (min–max)</span><div className="odds-row">
        <input type="number" min={2} max={8} value={st.min_legs} onChange={(e) => upd({ min_legs: Number(e.target.value) })} />
        <input type="number" min={2} max={8} value={st.max_legs} onChange={(e) => upd({ max_legs: Number(e.target.value) })} /></div></label>
      <label className="field"><span>Crown quote max age (min)</span><input type="number" min={1} value={st.crown_quote_max_age_min} onChange={(e) => upd({ crown_quote_max_age_min: Number(e.target.value) })} /></label>
      <label className="check"><input type="checkbox" checked={st.include_singles} onChange={(e) => upd({ include_singles: e.target.checked })} /> Include JC single-bet hedges</label>
      <label className="check"><input type="checkbox" checked={st.jc_rebates_confirmed} onChange={(e) => upd({ jc_rebates_confirmed: e.target.checked })} /> JC rebate terms confirmed</label>
      <div className="save-defaults"><button className="secondary" onClick={async () => { try { await j("PUT", "/api/workstation/settings", st); setMsg("Saved as default."); } catch (e) { setMsg((e as Error).message); } }}>Save as my defaults</button>{msg && <span className="muted">{msg}</span>}</div>
    </div>
  );
}

// ---------------------------------------------------------------- main view
export default function Scanner() {
  const [sport, setSport] = useState<Sport>("football");
  const [feeds, setFeeds] = useState<Partial<Record<Sport, Feed>>>({});
  const [feedErrors, setFeedErrors] = useState<Partial<Record<Sport, string>>>({});
  const [pending, setPending] = useState<Partial<Record<Sport, boolean>>>({});
  const feedSeq = useRef({ football: 0, basketball: 0 });
  const loading = pending[sport];
  const [slip, setSlip] = useState<Slip[]>([]);
  const [st, setSt] = useState<WsSettings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [result, setResult] = useState<{ fp: string; data: RankResult } | null>(null);
  const [rankErr, setRankErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [filt, setFilt] = useState({ type: "all", legs: "all", minWorst: "" });
  const seq = useRef(0);

  useEffect(() => { j<WsSettings>("GET", "/api/workstation/settings").then(setSt).catch((e) => setRankErr(String(e))); }, []);

  const load = async (s: Sport, refresh: boolean) => {
    const id = ++feedSeq.current[s];
    setPending((x) => ({ ...x, [s]: true }));
    try {
      const feed = await j<Feed>("GET", `/api/jc/${s}?refresh=${refresh}`);
      if (feedSeq.current[s] !== id) return;
      setFeedErrors((x) => ({ ...x, [s]: "" }));
      setFeeds((x) => ({ ...x, [s]: feed }));
      setSlip((cur) => refreshPicks(cur, s, feed));
    } catch (e) {
      if (feedSeq.current[s] !== id) return;
      const error = (e as Error).message;
      setFeedErrors((x) => ({ ...x, [s]: error }));
      setFeeds((x) => x[s] ? { ...x, [s]: { ...x[s], status: "stale", error } } : x);
    } finally {
      if (feedSeq.current[s] === id) setPending((x) => ({ ...x, [s]: false }));
    }
  };
  useEffect(() => { load("football", false); load("basketball", false); }, []);
  useEffect(() => {  // automatic refresh of BOTH sports (selected legs may be in either)
    const sec = st?.auto_refresh_sec ?? 0;
    if (!sec) return;
    const t = setInterval(() => { load("football", true); load("basketball", true); }, sec * 1000);
    return () => clearInterval(t);
  }, [st?.auto_refresh_sec]);

  const togglePick = (f: Fixture, m: Market, sel: Sel) => {
    setSlip((cur) => {
      const i = cur.findIndex((s) => s.fixture.id === f.id);
      if (i >= 0 && cur[i].code === m.code && cur[i].pick === sel.pick) return cur.filter((_, k) => k !== i);
      const item: Slip = { fixture: f, code: m.code, pick: sel.pick, crown: { ...EMPTY_CROWN }, oddsAtPick: sel.odds };
      return i >= 0 ? cur.map((s, k) => (k === i ? item : s)) : [...cur, item];
    });
  };

  // Wake at the earliest quote deadline, also rechecking on resume from a background tab.
  const [, tick] = useState(0);
  const now = Date.now();
  const maxAge = st?.crown_quote_max_age_min ?? 0;
  const deadlines = slip.map((s) => quoteDeadline(s.crown, maxAge));
  const nextExpiry = Math.min(...deadlines.filter((d) => d > now));
  useEffect(() => {
    const wake = () => tick((n) => n + 1);
    const timer = Number.isFinite(nextExpiry) ? window.setTimeout(wake, Math.max(0, nextExpiry - Date.now())) : undefined;
    window.addEventListener("focus", wake);
    document.addEventListener("visibilitychange", wake);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("focus", wake);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [nextExpiry]);

  const blocked = slip.map((s, i) => {
    if (feeds[s.fixture.sport]?.status !== "ok") return "竞彩数据待刷新，该选项暂停计算";
    if (deadlines[i] <= now) return "皇冠报价已过期，请重新核对并输入赔率";
    return "";
  });
  const req = st ? {
    legs: slip.filter((_, i) => !blocked[i]).map((s) => legPayload(s, "ok")),
    settings: st,
  } : null;
  const reqFp = req ? fingerprint(req) : "";

  // AUTOMATIC recalculation on any change of picks, odds, quotes or settings; old results are hidden immediately
  useEffect(() => {
    if (!req) return;
    setRankErr("");
    const id = ++seq.current;
    setBusy(true);
    const t = setTimeout(() => {
      j<RankResult>("POST", "/api/workstation/rank", req)
        .then((d) => { if (seq.current === id) setResult({ fp: fingerprint(req), data: d }); })
        .catch((e) => { if (seq.current === id) setRankErr((e as Error).message); })
        .finally(() => { if (seq.current === id) setBusy(false); });
    }, 350);
    return () => clearTimeout(t);
  }, [reqFp]);

  const fresh = result && result.fp === reqFp ? result.data : null;
  const statusOf = (id: string) => fresh?.legs.find((l) => l.fixture_id === id);
  const feed = feeds[sport];
  const keep = (p: Plan) => (filt.type === "all" || p.type === filt.type) && (filt.legs === "all" || String(p.n_legs) === filt.legs)
    && (!filt.minWorst || Number(p.worst) >= Number(filt.minWorst));

  return (
    <main className="scanner">
      <section className="card">
        <div className="row-between">
          <div className="tabs compact">
            {(["football", "basketball"] as Sport[]).map((s) => <button key={s} className={sport === s ? "active" : ""} onClick={() => setSport(s)}>{s === "football" ? "竞彩足球 Football" : "竞彩篮球 Basketball / NBA"} <small>{feeds[s]?.count ?? "…"}</small></button>)}
          </div>
          <div className="row-wrap">
            <button className="secondary" disabled={loading} onClick={() => load(sport, true)}>{loading ? "Refreshing…" : "Refresh now"}</button>
            {st && <select value={st.auto_refresh_sec} onChange={(e) => setSt({ ...st, auto_refresh_sec: Number(e.target.value) })}>
              <option value={0}>Auto-refresh off</option><option value={30}>every 30 s</option><option value={60}>every 60 s</option><option value={120}>every 2 min</option><option value={300}>every 5 min</option>
            </select>}
          </div>
        </div>
        {feed && <p className={`hint feed-${feed.status}`}>Source: {feed.source} · status <b>{feed.status.toUpperCase()}</b> · JC last update {feed.source_updated ?? "—"} · fetched {ago(feed.fetched_at)}{feed.error ? ` · error: ${feed.error}` : ""}</p>}
        {feedErrors[sport] && <div className="error">{feedErrors[sport]}</div>}
        <div className="table-wrap">
          <table className="bets fixtures">
            <thead><tr><th>No.</th><th>League</th><th>Kickoff (BJT)</th><th>Home vs Away</th><th>Ticket</th>{sport === "football" ? <><th>胜平负 1X2</th><th>让球 Handicap</th></> : <><th>胜负 Winner</th><th>让分 Spread</th><th>大小分 Total</th></>}</tr></thead>
            <tbody>
              {feed?.fixtures.map((f) => {
                const codes = sport === "football" ? ["HAD", "HHAD"] : ["MNL", "HDC", "HILO"];
                return (
                  <tr key={f.id} className={slip.some((s) => s.fixture.id === f.id) ? "picked" : ""}>
                    <td>{f.num}</td><td>{f.league}</td><td>{f.kickoff.slice(5, 16)}</td><td>{f.home} <span className="muted">vs</span> {f.away}</td>
                    <td>{f.single && <em className="tag actual">单关</em>} {f.parlay && <em className="tag placed">串关</em>}</td>
                    {codes.map((code) => {
                      const m = f.markets.find((x) => x.code === code);
                      if (!m) return <td key={code} className="muted">not offered</td>;
                      return (
                        <td key={code}><div className="odds-cells">
                          {m.line && <span className="line-tag">{m.line}</span>}
                          {m.selections.map((sel) => {
                            const on = slip.some((s) => s.fixture.id === f.id && s.code === code && s.pick === sel.pick);
                            return <button key={sel.key} disabled={feed?.status !== "ok" || !isOffered(f, m)} className={`odd ${on ? "on" : ""}`} title={`${sel.label} · updated ${m.updated}`} onClick={() => togglePick(f, m, sel)}>{sel.label} <b>{sel.odds}</b></button>;
                          })}
                          <small className="muted">{m.single ? "单" : ""}{m.parlay ? "串" : ""}</small>
                        </div></td>);
                    })}
                  </tr>);
              })}
              {feed && feed.fixtures.length === 0 && <tr><td colSpan={8} className="muted">No fixtures from the source{feed.error ? " (source error)" : ""}.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="row-between"><h3>Selected JC picks + Crown hedges ({slip.length})</h3>{slip.length > 0 && <button className="link" onClick={() => setSlip([])}>Clear</button>}</div>
        {slip.length === 0 && <p className="hint">Click JC odds above to add picks. Then enter the complementary Crown quote for each pick (manual — Crown is never scraped).</p>}
        {slip.map((s, i) => {
          const { m, sel } = selOf(s);
          return (
            <div key={s.fixture.id} className="slip-row">
              <div><b>{s.fixture.num}</b> {s.fixture.home} vs {s.fixture.away} <span className="muted">{s.fixture.kickoff.slice(5, 16)}</span><br />
                <span>{m.code}{m.line ? ` ${m.line}` : ""} · {sel.label} @ <b>{sel.odds}</b></span>
                {sel.odds !== s.oddsAtPick && <em className="tag projected">JC odds changed from {s.oddsAtPick}</em>}
                {!m.parlay && <em className="tag projected">no parlay</em>}{m.single && <em className="tag actual">single OK</em>}
              </div>
              {blocked[i] && <span className="warn">{blocked[i]}</span>}
              <CrownEditor slip={s} status={statusOf(s.fixture.id)} onChange={(c) => setSlip(slip.map((x, k) => (k === i ? { ...x, crown: c } : x)))} />
              <button className="link" onClick={() => setSlip(slip.filter((_, k) => k !== i))}>✕</button>
            </div>);
        })}
      </section>

      <section className="card">
        <button className="link" onClick={() => setShowSettings(!showSettings)}>{showSettings ? "▾" : "▸"} Rebates, stake, budgets & legs</button>
        {st && !showSettings && <p className="hint">JC single/parlay ⚽ {fracToPct(st.jc_single_football.rate)}% / {fracToPct(st.jc_parlay_football.rate)}% · 🏀 {fracToPct(st.jc_single_basketball.rate)}% / {fracToPct(st.jc_parlay_basketball.rate)}% · Crown {fracToPct(st.crown_single.rate)}% · JC stake ¥{st.jc_stake} · legs {st.min_legs}–{st.max_legs}{st.jc_rebates_confirmed ? "" : " · JC terms UNCONFIRMED"}</p>}
        {st && showSettings && <SettingsBox st={st} set={setSt} />}
      </section>

      <section className="card plans">
        <div className="row-between">
          <h3>Ranked hedge plans {busy && <small className="muted">recalculating…</small>}</h3>
          <div className="row-wrap">
            <select value={filt.type} onChange={(e) => setFilt({ ...filt, type: e.target.value })}><option value="all">All types</option><option value="parlay">Parlays</option><option value="single">Singles</option></select>
            <select value={filt.legs} onChange={(e) => setFilt({ ...filt, legs: e.target.value })}><option value="all">Any legs</option>{[1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={String(n)}>{n} leg{n > 1 ? "s" : ""}</option>)}</select>
            <input className="w-line" placeholder="min worst ¥" value={filt.minWorst} onChange={(e) => setFilt({ ...filt, minWorst: e.target.value })} />
          </div>
        </div>
        {rankErr && <div className="error">{rankErr}</div>}
        {!fresh && !rankErr && <p className="hint">{slip.length ? "Calculating with the latest odds and settings…" : "Select picks to see plans."}</p>}
        {fresh && (
          <>
            <p className="hint">{fresh.candidates} candidate plan(s) · {fresh.exactly_solved} solved exactly · computed {fresh.computed_at}{fresh.truncated ? " · candidate list truncated" : ""}</p>
            {fresh.errors.map((e) => <div key={e} className="warn">⚠ {e}</div>)}
            <h4>Guaranteed (no loss in any modelled outcome)</h4>
            {fresh.guaranteed.filter(keep).length === 0 && <p className="muted">None with the current quotes.</p>}
            {fresh.guaranteed.filter(keep).map((p, i) => <PlanCard key={p.id} p={p} rank={i + 1} open={open === p.id} onToggle={() => setOpen(open === p.id ? null : p.id)} />)}
            <h4>Conditional / loss possible</h4>
            {fresh.conditional.filter(keep).length === 0 && <p className="muted">None.</p>}
            {fresh.conditional.filter(keep).map((p, i) => <PlanCard key={p.id} p={p} rank={i + 1} open={open === p.id} onToggle={() => setOpen(open === p.id ? null : p.id)} />)}
            <ul className="assumptions">{fresh.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          </>)}
      </section>
    </main>
  );
}
