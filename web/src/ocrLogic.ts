// OCR import rules. Self-contained (no imports) so they can be unit-tested with node.

export type Target = "jc1" | "jc2" | "q1" | "q2" | "u1" | "q1line" | "q2line";
export type MarketName = "double_chance" | "moneyline" | "handicap" | null | undefined;
export interface Candidate { kind: "odds" | "handicap" | "total"; supported: boolean }
export interface Row { target: Target | ""; value: string; format: "hk" | "decimal" | ""; checked: boolean }
export interface Markets {
  q1: MarketName; q2: MarketName; u1: MarketName;
  // whether the Crown side (team / double-chance kind) is already chosen for each field
  sided?: { q1: boolean; q2: boolean; u1: boolean };
}

const CROWN_PRICE: Target[] = ["q1", "q2", "u1"];
const FIELD: Record<string, string> = { q1: "Against leg 1", q2: "Against leg 2", u1: "Leg 1 WIN at Crown" };

/** Why this row cannot be applied yet (null = OK once ticked). Evaluated against the CURRENT markets. */
export function rowBlocker(c: Candidate, r: Row, m: Markets): string | null {
  if (!c.supported) return "not supported";
  if (!r.target) return "choose where it goes";
  if (r.target === "q1line" || r.target === "q2line") {
    const key = r.target === "q1line" ? "q1" : "q2";
    if (m[key] !== "handicap") return `first select "Handicap" as the market for "${FIELD[key]}"`;
    if (!/^[+-]\d+\.5$/.test(r.value.trim())) return "enter a signed half-ball line, e.g. +0.5";
    return null;
  }
  if (CROWN_PRICE.includes(r.target)) {
    if (!m[r.target as "q1" | "q2" | "u1"]) return `first select the market type for "${FIELD[r.target]}"`;
    // an OCR price is confirmed for one exact side: the side must be chosen before applying it
    if (m.sided && !m.sided[r.target as "q1" | "q2" | "u1"]) return `first choose which team the "${FIELD[r.target]}" Crown bet is on`;
    if (!r.format) return "choose HK or decimal";
  }
  if (!/^\d+(\.\d+)?$/.test(r.value.trim())) return "not a price";
  return null;
}

/** Rows that will be applied: ticked, unblocked, and only for the upload whose image AND result are shown. */
export function applicable(
  cands: (Candidate & { id: number })[], rows: Record<number, Row>, m: Markets,
  shotUpload: number | null, resultUpload: number | null, latestUpload: number, busy: boolean,
): number[] {
  if (busy || shotUpload === null || resultUpload === null) return [];
  if (shotUpload !== latestUpload || resultUpload !== latestUpload) return [];
  return cands.filter((c) => rows[c.id]?.checked && rowBlocker(c, rows[c.id], m) === null).map((c) => c.id);
}
