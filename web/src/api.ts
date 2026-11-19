// Types mirror orion/api/schemas.py. All numbers are strings (exact decimals).

export type OddsFormat = "decimal" | "hk";
// Binary markets only. Handicap: half-ball lines (x.5) only - enforced by the server.
export type CrownMarket = "double_chance" | "moneyline" | "handicap";
export interface OddsIn {
  value: string; format: OddsFormat; source?: "manual" | "ocr" | "import";
  market?: CrownMarket | null; line?: string | null;
  // mandatory hedge validation: the team the Crown bet is ON (named as on the JC ticket)
  team?: string | null; dc_kind?: "team_or_draw" | "either_team" | null;
}
export interface RebateIn {
  rate: string;
  eligibility: "all" | "loss_only" | "win_only" | "none";
  include_push: boolean;
  timing: "upfront" | "on_settlement";
}
export interface Settings {
  jc_rebate: RebateIn;
  crown_rebate: RebateIn;
  jc_rebate_confirmed: boolean;
  crown_parlay_rules_confirmed: boolean;
  jc_budget: string;
  crown_budget: string;
  jc_increment: string;
  crown_increment: string;
  prefer_crown_ending_3: boolean;
  jc_odds_rounding: "none" | "round2" | "floor2";
  jc_payout_cap: string | null;
}
export interface Leg {
  match: string; selection: string; jc_odds: string;
  odds_source?: "manual" | "ocr" | "import"; odds_confirmed?: boolean;
  // mandatory hedge validation: teams exactly as on the JC ticket + the exact JC pick
  team1?: string; team2?: string; jc_market?: "1x2" | "handicap"; jc_line?: string | null;
  jc_pick?: "team1" | "draw" | "team2" | null;
}
export interface HedgeCheckResult {
  valid: boolean; verdict: string; jc_wins_on: string[]; hedge_must_win_on: string[];
  hedge_wins_on: string[]; failures: string[];
}
export interface PlanRequest {
  legs: Leg[];
  jc_stake: string;
  crown_against_leg1: OddsIn;
  crown_against_leg2: OddsIn;
  crown_leg1_win: OddsIn | null;
  settings: Settings;
}
export interface BetView {
  name: string; book: string; kind: string; odds: string; odds_source: string;
  stake: string; conditional: boolean; condition: string; winning_payout: string;
}
export interface CrownLine { name: string; placed: boolean; stake: string; payout: string; rebate: string; result: string }
export interface OutcomeView {
  key: string; label: string; jc_payout: string; jc_rebate: string; crown: CrownLine[];
  crown_stake_total: string; crown_rebate_total: string;
  turnover: string; net_cash_cost: string; payouts: string; rebates: string; net: string; roi_pct: string;
}
export interface Summary {
  jc_gross_stake: string; jc_rebate_nominal: string; jc_actual_payment: string; jc_winning_payout: string;
  crown_total_stake: string; crown_rebate_nominal: string; crown_hedge_count: number;
  total_turnover: string; best: string; worst: string; worst_case_loss: string;
  roi_min_pct: string; roi_max_pct: string; no_loss: boolean; label: string;
}
export interface PlanView {
  name: string; bets: BetView[]; outcomes: OutcomeView[]; summary: Summary;
  warnings: string[]; notes: string[]; actual_odds_used?: string | null;
}
export interface PlanResponse {
  jc: { combined_odds: string; gross_stake: string; rebate: string; actual_payment: string; winning_payout: string };
  plans: Record<"no_hedge" | "immediate" | "staged", PlanView>;
  recommended: "no_hedge" | "immediate" | "staged";
  recommendation_note: string;
  assumptions: string[];
}
export interface LedgerRow {
  id: number; date: string; entry_type: "settled" | "manual"; description: string; jc_total_stake: string; jc_rebate: string;
  jc_actual_payment: string; crown_hedge_count: number; crown_total_stake: string;
  crown_rebate: string; final_pnl: string; note: string; details: string; created_at: string;
  duplicate?: boolean; backup_warning?: string | null;
}

/** Idempotency key for one confirmed settlement (works on plain-HTTP LAN pages too). */
export function newSubmissionId(): string {
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}
export type CrownBetKind = "against_leg1" | "against_leg2" | "parlay";
export interface CrownBetIn {
  kind: CrownBetKind; stake: string; odds: OddsIn; parlay_leg1_win_odds?: OddsIn | null; placed_after_leg1: boolean;
}
export interface SettleRequest {
  date: string; description: string; note: string; legs: Leg[]; jc_stake: string;
  crown_bets: CrownBetIn[]; leg1_result: "W" | "L"; leg2_result: "W" | "L" | "unsettled"; confirm_actual: boolean; settings: Settings;
}
export interface SettleResult {
  entry_type: "settled"; scenario: string; early_settlement: boolean; jc_total_stake: string; jc_rebate: string; jc_actual_payment: string;
  jc_payout: string; crown_hedge_count: number; crown_total_stake: string; crown_rebate: string; crown_payout: string;
  final_pnl: string; details: { warnings: string[]; crown_bets: { name: string; result: string; decimal_odds: string }[] };
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = (j as { detail?: unknown }).detail;
    throw new Error(typeof d === "string" ? d : JSON.stringify(d ?? r.statusText));
  }
  return j as T;
}

export interface OcrCandidate {
  id: number; kind: "odds" | "handicap" | "total"; value: string; raw: string; context: string;
  format_guess: OddsFormat | null; label: string | null; supported: boolean; reason: string;
  sign_known: boolean; confidence: number; box: [number, number, number, number];
}
export interface OcrResult { engine: string; candidates: OcrCandidate[]; warnings: string[] }

export async function ocrUpload(file: File): Promise<OcrResult> {
  const fd = new FormData();
  fd.append("image", file);
  const r = await fetch("/api/ocr", { method: "POST", body: fd });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : r.statusText);
  return j as OcrResult;
}

export interface SystemInfo { version: string; data_dir: string; ledger: string; settings: string; backups: string; lan_mode: boolean; warnings?: string[] }
export interface BackupInfo { name: string; bytes: number; modified: string }

export const api = {
  defaults: () => call<Settings>("GET", "/api/defaults"),
  settings: () => call<Settings>("GET", "/api/settings"),
  hedgeCheck: (leg: Leg, quote: OddsIn, mode: "against" | "same" = "against") =>
    call<HedgeCheckResult>("POST", "/api/hedge/check", { leg, quote, mode }),
  saveSettings: (s: Settings) => call<Settings>("PUT", "/api/settings", s),
  system: () => call<SystemInfo>("GET", "/api/system"),
  backups: () => call<BackupInfo[]>("GET", "/api/backups"),
  backupNow: () => call<{ name: string }>("POST", "/api/backups"),
  plan: (req: PlanRequest) => call<PlanResponse>("POST", "/api/plan", req),
  restage: (req: PlanRequest & { h1_stake: string; leg1_result: "W" | "L"; actual_crown_against_leg2: OddsIn | null }) =>
    call<PlanView>("POST", "/api/restage", req),
  ledger: () => call<LedgerRow[]>("GET", "/api/ledger"),
  settlePreview: (r: SettleRequest) => call<SettleResult>("POST", "/api/settle/preview", r),
  settle: (r: SettleRequest & { submission_id: string }) => call<LedgerRow>("POST", "/api/ledger/settle", r),
  delLedger: (id: number) => call<unknown>("DELETE", `/api/ledger/${id}`),
};

// Exact helpers for 2-dp money strings (BigInt cents) and percent <-> fraction strings.
export function cents(s: string): bigint {
  const m = /^(-)?(\d+)(?:\.(\d{1,2}))?$/.exec(s.trim());
  if (!m) throw new Error(`bad money ${s}`);
  const v = BigInt(m[2]) * 100n + BigInt((m[3] ?? "").padEnd(2, "0") || "0");
  return m[1] ? -v : v;
}
export function fromCents(c: bigint): string {
  const neg = c < 0n;
  const a = neg ? -c : c;
  return `${neg ? "-" : ""}${a / 100n}.${(a % 100n).toString().padStart(2, "0")}`;
}
export function pctToFrac(p: string): string {
  const m = /^(\d+)(?:\.(\d+))?$/.exec(p.trim());
  if (!m) throw new Error(`Rebate % must be a number, got "${p}"`);
  const digits = (m[1] + (m[2] ?? "")).replace(/^0+(?=\d)/, "");
  const scale = (m[2] ?? "").length + 2;
  const padded = digits.padStart(scale + 1, "0");
  const intPart = padded.slice(0, padded.length - scale);
  const frac = padded.slice(padded.length - scale).replace(/0+$/, "");
  return frac ? `${intPart}.${frac}` : intPart;
}
export function fracToPct(f: string): string {
  const m = /^(\d+)(?:\.(\d+))?$/.exec(f.trim());
  if (!m) return f;
  const frac = (m[2] ?? "").padEnd(2, "0");
  const intPart = (m[1] + frac.slice(0, 2)).replace(/^0+(?=\d)/, "");
  const rest = frac.slice(2).replace(/0+$/, "");
  return rest ? `${intPart}.${rest}` : intPart;
}
