import { useEffect, useRef, useState } from "react";
import { ocrUpload, OcrCandidate, OcrResult, OddsFormat } from "./api";
import { applicable, Markets, Row, rowBlocker, Target } from "./ocrLogic";
import { MARKET_LABEL } from "./odds";

// Where a confirmed candidate may go. The market type is NEVER set from OCR.
export type OcrTarget = Target;
const ODDS_TARGETS: [OcrTarget, string][] = [
  ["jc1", "JC leg 1 odds"], ["jc2", "JC leg 2 odds"],
  ["q1", "Crown odds against leg 1"], ["q2", "Crown odds against leg 2"], ["u1", "Crown leg 1 WIN odds"],
];
const LINE_TARGETS: [OcrTarget, string][] = [["q1line", "Crown handicap line, against leg 1"], ["q2line", "Crown handicap line, against leg 2"]];

export interface OcrAssignment { target: OcrTarget; value: string; format: OddsFormat }

export default function ScreenshotImport({ markets, onApply }: { markets: Markets; onApply: (a: OcrAssignment[]) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  // Everything shown is tagged with the upload it came from; only the latest upload can be applied.
  const latest = useRef(0);
  const [latestId, setLatestId] = useState(0);
  const [shot, setShot] = useState<{ upload: number; url: string; w: number; h: number } | null>(null);
  const [res, setRes] = useState<{ upload: number; data: OcrResult } | null>(null);
  const [rows, setRows] = useState<Record<number, Row>>({});
  const [applied, setApplied] = useState("");
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => () => { if (shot) URL.revokeObjectURL(shot.url); }, [shot]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    const id = ++latest.current;
    setLatestId(id);
    // drop everything from the previous upload immediately: preview, result, ticks
    setErr(""); setRes(null); setShot(null); setRows({}); setApplied("");
    const url = URL.createObjectURL(file);
    const probe = new Image();
    probe.onload = () => {
      if (alive.current && latest.current === id) setShot({ upload: id, url, w: probe.naturalWidth, h: probe.naturalHeight });
      else URL.revokeObjectURL(url);
    };
    probe.onerror = () => { if (latest.current === id) setErr("Could not display this image."); URL.revokeObjectURL(url); };
    probe.src = url;
    setBusy(true);
    try {
      const data = await ocrUpload(file);
      if (!alive.current || latest.current !== id) return; // superseded by a newer upload
      setRes({ upload: id, data });
      setRows(Object.fromEntries(data.candidates.map((c) => [c.id, { target: "", value: c.value, format: c.format_guess ?? "", checked: false }])));
    } catch (e) {
      if (alive.current && latest.current === id) setErr((e as Error).message);
    } finally {
      if (alive.current && latest.current === id) setBusy(false);
    }
  };

  // any edit to a row un-ticks it: the tick confirms exactly what is shown
  const set = (id: number, patch: Partial<Row>) => setRows({ ...rows, [id]: { ...rows[id], ...patch, checked: patch.checked ?? false } });

  const cands: OcrCandidate[] = res?.data.candidates ?? [];
  const ready = applicable(cands, rows, markets, shot?.upload ?? null, res?.upload ?? null, latestId, busy);
  const resultMatchesImage = !!shot && !!res && shot.upload === res.upload && res.upload === latestId;

  const apply = () => {
    if (ready.length === 0) return;
    const a = ready.map((id) => ({ target: rows[id].target as OcrTarget, value: rows[id].value.trim(), format: (rows[id].format || "decimal") as OddsFormat }));
    onApply(a);
    setApplied(`Applied ${a.length} confirmed value(s). Check the fields below, then calculate.`);
    setRows(Object.fromEntries(Object.entries(rows).map(([k, r]) => [k, { ...r, checked: false }])));
  };

  const marketOf = (t: OcrTarget | "") => (t === "q1" || t === "q1line" ? markets.q1 : t === "q2" || t === "q2line" ? markets.q2 : t === "u1" ? markets.u1 : undefined);

  return (
    <section className="card ocr">
      <button className="link" onClick={() => setOpen(!open)}>{open ? "▾" : "▸"} Import odds from a screenshot (OCR, optional)</button>
      {open && (
        <>
          <p className="hint">Runs locally on this computer. OCR only <b>suggests</b> values. Choose the Crown market type in the fields below <b>first</b> (OCR never sets it), then for each value choose where it goes, compare it with the screenshot and tick it. Quarter/whole handicap lines and over/under lines cannot be used.</p>
          <input type="file" accept="image/png,image/jpeg,image/webp,image/bmp" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
          {busy && <p className="hint">Reading screenshot… (the first run can take a few seconds)</p>}
          {err && <div className="error">{err}</div>}
          {resultMatchesImage && shot && res && (
            <div className="ocr-shot">
              <img src={shot.url} alt="uploaded screenshot" />
              {res.data.candidates.map((c) => (
                <span key={c.id} className={`ocr-box ${c.supported ? "" : "bad"} ${rows[c.id]?.checked ? "ok" : ""}`}
                  style={{ left: `${(c.box[0] / shot.w) * 100}%`, top: `${(c.box[1] / shot.h) * 100}%`, width: `${((c.box[2] - c.box[0]) / shot.w) * 100}%`, height: `${((c.box[3] - c.box[1]) / shot.h) * 100}%` }}>
                  <b>{c.id}</b>
                </span>
              ))}
            </div>
          )}
          {res && res.upload === latestId && (
            <div className="table-wrap">
              <table className="bets ocr-table">
                <thead><tr><th>#</th><th>Read as</th><th>Use for</th><th>Value</th><th>Format</th><th>Matches screenshot</th></tr></thead>
                <tbody>
                  {cands.length === 0 && <tr><td colSpan={6} className="muted">No odds or lines recognised.</td></tr>}
                  {cands.map((c) => {
                    const r = rows[c.id];
                    if (!r) return null;
                    const targets = c.kind === "odds" ? ODDS_TARGETS : c.kind === "handicap" ? LINE_TARGETS : [];
                    const block = r.target ? rowBlocker(c, r, markets) : null;
                    const m = marketOf(r.target);
                    return (
                      <tr key={c.id} className={c.supported ? "" : "muted"}>
                        <td>{c.id}</td>
                        <td>{c.kind}{c.label ? ` (${c.label})` : ""} <code>{c.raw}</code><br /><small>{c.context.slice(0, 40)}</small></td>
                        <td>{c.supported ? (
                          <>
                            <select value={r.target} onChange={(e) => set(c.id, { target: e.target.value as OcrTarget })}>
                              <option value="">— not used —</option>
                              {targets.map(([t, l]) => <option key={t} value={t}>{l}</option>)}
                            </select>
                            {r.target && m !== undefined && <small><br />market: {m ? MARKET_LABEL[m] : "not selected"}</small>}
                            {block && <small className="neg"><br />{block}</small>}
                          </>) : <small>{c.reason}</small>}</td>
                        <td><input className="small" value={r.value} disabled={!c.supported} onChange={(e) => set(c.id, { value: e.target.value })} />
                          {c.kind === "handicap" && c.supported && !c.sign_known && <small><br />add + or − sign</small>}</td>
                        <td>{c.kind === "odds" && ["q1", "q2", "u1"].includes(r.target) ? (
                          <select value={r.format} onChange={(e) => set(c.id, { format: e.target.value as OddsFormat })}>
                            <option value="">— choose —</option><option value="hk">HK</option><option value="decimal">Decimal</option>
                          </select>) : <small className="muted">{c.kind === "odds" && r.target ? "decimal" : ""}</small>}</td>
                        <td><input type="checkbox" disabled={!c.supported || !r.target || block !== null || !resultMatchesImage} checked={r.checked} onChange={(e) => set(c.id, { checked: e.target.checked })} /></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {res && res.upload === latestId && !resultMatchesImage && !err && <p className="hint">Waiting for the screenshot preview…</p>}
          {res && res.upload === latestId && <button disabled={ready.length === 0} onClick={apply}>Apply {ready.length} confirmed value(s)</button>}
          {applied && <div className="okmsg">✓ {applied}</div>}
        </>
      )}
    </section>
  );
}
