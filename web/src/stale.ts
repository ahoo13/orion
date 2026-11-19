// Input fingerprints used to invalidate results when anything relevant changes.
// Self-contained (no imports) so it can be unit-tested directly with node.

export function fingerprint(value: unknown): string {
  return JSON.stringify(canonical(value));
}

function canonical(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(canonical);
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return Object.keys(o).sort().reduce<Record<string, unknown>>((acc, k) => {
      if (o[k] !== undefined) acc[k] = canonical(o[k]);
      return acc;
    }, {});
  }
  if (typeof v === "string") return v.trim();
  return v;
}

/** A result is usable only if it was computed from exactly the current inputs. */
export function isFresh(resultFingerprint: string | null, currentInputs: unknown): boolean {
  return resultFingerprint !== null && resultFingerprint === fingerprint(currentInputs);
}
