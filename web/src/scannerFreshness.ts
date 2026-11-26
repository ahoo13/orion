export type Sport = "football" | "basketball";
export type Pick = "team1" | "draw" | "team2" | "over" | "under";
export interface Sel { key: string; pick: Pick; label: string; odds: string }
export interface Market { pool_status: string; code: string; kind: "1x2" | "handicap" | "total"; line: string | null; selections: Sel[]; single: boolean; parlay: boolean; updated: string }
export interface Fixture { id: string; sport: Sport; num: string; league: string; kickoff: string; home: string; away: string; status: string; markets: Market[]; single: boolean; parlay: boolean }
export interface Feed { fixtures: Fixture[]; source_updated: string | null; status: string; error: string | null; fetched_at: string | null; checked_at: string | null; source: string; count: number }
export interface Crown {
  market: "double_chance" | "handicap" | "moneyline" | "total" | null; team: string | null; line: string | null;
  dc_kind: "team_or_draw" | "either_team" | null; side: "over" | "under" | null; value: string; format: "hk" | "decimal";
  source: "manual"; confirmed: boolean; entered_at: string | null;
}
export interface Slip { fixture: Fixture; code: string; pick: Pick; crown: Crown; oddsAtPick: string }

export function isOffered(fixture: Fixture, market: Market) {
  return fixture.status === "Selling" && market.pool_status === "Selling" && (market.single || market.parlay);
}

/** A successful snapshot is authoritative for this sport, including a successful empty list. */
export function refreshPicks(slip: Slip[], sport: Sport, feed: Feed): Slip[] {
  if (feed.status !== "ok") return slip;
  return slip.flatMap((entry) => {
    if (entry.fixture.sport !== sport) return [entry];
    const fixture = feed.fixtures.find((f) => f.id === entry.fixture.id);
    const market = fixture?.markets.find((m) => m.code === entry.code);
    if (!fixture || !market || !isOffered(fixture, market)) return [];
    if (!market.selections.some((sel) => sel.pick === entry.pick)) return [];
    const old = entry.fixture.markets.find((m) => m.code === entry.code);
    if (fixture.home !== entry.fixture.home || fixture.away !== entry.fixture.away ||
        market.kind !== old?.kind || market.line !== old?.line) return [];
    return [{ ...entry, fixture }];
  });
}

/** An empty editor has no deadline. An unverifiable nonempty quote expires immediately. */
export function quoteDeadline(crown: Crown, maxAgeMinutes: number) {
  if (!crown.value.trim()) return Infinity;
  const entered = Date.parse(crown.entered_at ?? "");
  return Number.isFinite(entered) ? entered + maxAgeMinutes * 60_000 : -Infinity;
}
