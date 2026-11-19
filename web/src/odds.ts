// Crown quote rules shared by every odds input. Self-contained (no imports) for node tests.

export type Market = "double_chance" | "moneyline" | "handicap";
export interface Quote {
  value: string; format: "decimal" | "hk"; source?: "manual" | "ocr" | "import";
  confirmed?: boolean; market?: Market | null; line?: string | null;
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
    ...(clear ? { value: "", source: "manual", confirmed: false } : {}),
  };
  return { quote, cleared: clear };
}
