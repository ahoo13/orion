import { useEffect, useState } from "react";
import { ocrUpload, OcrCandidate, OcrResult, OddsFormat } from "./api";

// Where a confirmed candidate may go. Market type is NEVER inferred from OCR.
export type OcrTarget = "jc1" | "jc2" | "q1" | "q2" | "u1" | "q1line" | "q2line";
const ODDS_TARGETS: [OcrTarget, string][] = [
  ["jc1", "JC leg 1 odds"], ["jc2", "JC leg 2 odds"],
  ["q1", "Crown odds against leg 1"], ["q2", "Crown odds against leg 2"], ["u1", "Crown leg 1 WIN odds"],
];
const LINE_TARGETS: [OcrTarget, string][] = [["q1line", "Crown handicap line, against leg 1"], ["q2line", "Crown handicap line, against leg 2"]];

export interface OcrAssignment { target: OcrTarget; value: string; format: OddsFormat }

interface Row { target: OcrTarget | ""; value: string; format: OddsFormat | ""; checked: boolean }

export default function ScreenshotImport({ onApply }: { onApply: (a: OcrAssignment[]) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [img, setImg] = useState<{ url: string; w: number; h: number } | null>(null);
  const [res, setRes] = useState<OcrResult | null>(null);
  const [rows, setRows] = useState<Record<number, Row>>({});
  const [applied, setApplied] = useState("");
  useEffect(() => () => { if (img) URL.revokeObjectURL(img.url); }, [img]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setErr(""); setRes(null); setRows({}); setApplied("");
    const url = URL.createObjectURL(file);
    const probe = new Image();
    probe.onload = () => setImg({ url, w: probe.naturalWidth, h: probe.naturalHeight });
    probe.src = url;
    setBusy(true);
    try {
      const r = await ocrUpload(file);
      setRes(r);
      setRows(Object.fromEntries(r.candidates.map((c) => [c.id, { target: "", value: c.value, format: c.format_guess ?? "", checked: false }])));
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  };

  const set = (id: number, patch: Partial<Row>) => setRows({ ...rows, [id]: { ...rows[id], ...patch, checked: patch.checked ?? false } });

  const ready = (c: OcrCandidate, r: Row) => {
    if (!r.target || !r.checked || !c.supported) return false;
    const crownOdds = ["q1", "q2", "u1"].includes(r.target);
    if (crownOdds && !r.format) return false;
    if (r.target.endsWith("line") && !/^[+-]\d+(\.5)$/.test(r.value.trim())) return false; // sign + half-ball only
    return true;
  };
  const toApply = res ? res.candidates.filter((c) => rows[c.id] && ready(c, rows[c.id])) : [];

  const apply = () => {
    const a = toApply.map((c) => ({ target: rows[c.id].target as OcrTarget, value: rows[c.id].value.trim(), format: (rows[c.id].format || "decimal") as OddsFormat }));
    onApply(a);
    setApplied(`Applied ${a.length} confirmed value(s). Check the fields below, then calculate.`);
    setRows(Object.fromEntries(Object.entries(rows).map(([k, r]) => [k, { ...r, checked: false }])));
  };

  return (
    <section className="card ocr">
      <button className="link" onClick={() => setOpen(!open)}>{open ? "▾" : "▸"} Import odds from a screenshot (OCR, optional)</button>
      {open && (
        <>
          <p className="hint">Runs locally on this computer. OCR only <b>suggests</b> values: for each one you use, choose where it goes, compare it with the screenshot and tick it. Quarter/whole handicap lines and over/under lines cannot be used. The Crown market type is never set from OCR — you choose it.</p>
          <input type="file" accept="image/png,image/jpeg,image/webp,image/bmp" onChange={(e) => upload(e.target.files?.[0])} />
          {busy && <p className="hint">Reading screenshot… (the first run can take a few seconds)</p>}
          {err && <div className="error">{err}</div>}
          {img && res && (
            <div className="ocr-shot">
              <img src={img.url} alt="uploaded screenshot" />
              {res.candidates.map((c) => (
                <span key={c.id} className={`ocr-box ${c.supported ? "" : "bad"} ${rows[c.id]?.checked ? "ok" : ""}`}
                  style={{ left: `${(c.box[0] / img.w) * 100}%`, top: `${(c.box[1] / img.h) * 100}%`, width: `${((c.box[2] - c.box[0]) / img.w) * 100}%`, height: `${((c.box[3] - c.box[1]) / img.h) * 100}%` }}>
                  <b>{c.id}</b>
                </span>
              ))}
            </div>
          )}
          {res && (
            <div className="table-wrap">
              <table className="bets ocr-table">
                <thead><tr><th>#</th><th>Read as</th><th>Use for</th><th>Value</th><th>Format</th><th>Matches screenshot</th></tr></thead>
                <tbody>
                  {res.candidates.length === 0 && <tr><td colSpan={6} className="muted">No odds or lines recognised.</td></tr>}
                  {res.candidates.map((c) => {
                    const r = rows[c.id];
                    if (!r) return null;
                    const targets = c.kind === "odds" ? ODDS_TARGETS : c.kind === "handicap" ? LINE_TARGETS : [];
                    return (
                      <tr key={c.id} className={c.supported ? "" : "muted"}>
                        <td>{c.id}</td>
                        <td>{c.kind}{c.label ? ` (${c.label})` : ""} <code>{c.raw}</code><br /><small>{c.context.slice(0, 40)}</small></td>
                        <td>{c.supported ? (
                          <select value={r.target} onChange={(e) => set(c.id, { target: e.target.value as OcrTarget })}>
                            <option value="">— not used —</option>
                            {targets.map(([t, l]) => <option key={t} value={t}>{l}</option>)}
                          </select>) : <small>{c.reason}</small>}</td>
                        <td><input className="small" value={r.value} disabled={!c.supported} onChange={(e) => set(c.id, { value: e.target.value })} />
                          {c.kind === "handicap" && c.supported && !c.sign_known && <small><br />add + or − sign</small>}</td>
                        <td>{c.kind === "odds" && ["q1", "q2", "u1"].includes(r.target) ? (
                          <select value={r.format} onChange={(e) => set(c.id, { format: e.target.value as OddsFormat })}>
                            <option value="">— choose —</option><option value="hk">HK</option><option value="decimal">Decimal</option>
                          </select>) : <small className="muted">{c.kind === "odds" && r.target ? "decimal" : ""}</small>}</td>
                        <td><input type="checkbox" disabled={!c.supported || !r.target} checked={r.checked} onChange={(e) => set(c.id, { checked: e.target.checked })} /></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {res && <button disabled={toApply.length === 0} onClick={apply}>Apply {toApply.length} confirmed value(s)</button>}
          {applied && <div className="okmsg">✓ {applied}</div>}
        </>
      )}
    </section>
  );
}
