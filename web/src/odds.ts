// Crown quote rules shared by every odds input. Self-contained (no imports) for node tests.

export type Market = "double_chance" | "moneyline" | "handicap";
export interface Quote {
  value: string; format: "decimal" | "hk"; source?: "manual" | "ocr" | "import";
  confirmed?: boolean; market?: Market | null; line?: string | null;
  team?: string | null; dc_kind?: "team_or_draw" | "either_team" | null;
}

export const MARKET_LABEL: Record<Market, string> = {
  double_chance: "Double chance", moneyline: "Two-way moneyline", handicap: "Handicap (half-ball)",
};

/**
 * Change the market of a quote. A price belongs to the market it was quoted for, so it never
 * silently carries over to a different market: it is cleared (and any OCR confirmation dropped)
 * when the market changes from one market to another, and an OCR price is also cleared when a
 * market is chosen for it afterwards. Returns the new quote and whether a price was cleared.
 */
export function withMarket(q: Quote, market: Market | null): { quote: Quote; cleared: boolean } {
  const prev = q.market ?? null;
  if (prev === market) return { quote: q, cleared: false };
  const hadPrice = q.value.trim() !== "";
  const fromOcr = q.source === "ocr" || q.source === "import";
  const clear = hadPrice && (prev !== null || fromOcr);
  const quote: Quote = {
    ...q,
    market,
    line: market === "handicap" ? "" : null,
    dc_kind: market === "double_chance" ? q.dc_kind ?? null : null,
    ...(clear ? { value: "", source: "manual", confirmed: false } : {}),
  };
  return { quote, cleared: clear };
}

/**
 * Change WHICH side a quote is on (team, double-chance kind, or handicap line/sign). A price is
 * quoted for one exact side, so an existing price is cleared (and any OCR confirmation dropped)
 * when a previously chosen side changes. An OCR/imported price is also cleared when its side is
 * assigned for the FIRST time (it may have been read for the other team); a price the user typed
 * before choosing the side is kept (same rule as withMarket).
 */
export function withSide(q: Quote, patch: Pick<Quote, "team" | "dc_kind" | "line">): { quote: Quote; cleared: boolean } {
  const keys = Object.keys(patch) as ("team" | "dc_kind" | "line")[];
  const changed = keys.some((k) => (q[k] ?? "") !== (patch[k] ?? ""));
  const hadSide = keys.some((k) => (q[k] ?? "") !== "");
  const fromOcr = q.source === "ocr" || q.source === "import";
  const clear = changed && (hadSide || fromOcr) && q.value.trim() !== "";
  return { quote: { ...q, ...patch, ...(clear ? { value: "", source: "manual", confirmed: false } : {}) }, cleared: clear };
}
