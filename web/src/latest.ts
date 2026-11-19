// Guards asynchronous requests so a late response can never publish stale data.
// Self-contained (no imports) so it can be unit-tested directly with node.

export class LatestGate {
  private gen = 0;
  private disposed = false;

  /** Start a request; returns its token. Any earlier pending request is superseded. */
  begin(): number {
    return ++this.gen;
  }

  /** Component unmounted: every pending response must be dropped. */
  dispose(): void {
    this.disposed = true;
    this.gen++;
  }

  /** Publish only the newest request, while mounted, and only if inputs are unchanged. */
  accept(token: number, requestFingerprint: string, currentFingerprint: string): boolean {
    return !this.disposed && token === this.gen && requestFingerprint === currentFingerprint;
  }
}

/**
 * Run `fetcher`, then call `publish` (or `fail`) only if the gate still accepts this request:
 * same inputs as when it was sent (read via `currentFingerprint()` AFTER the await), newest
 * request, component mounted. Returns true if the response was published.
 */
export async function runLatest<T>(
  gate: LatestGate,
  requestFingerprint: string,
  currentFingerprint: () => string,
  fetcher: () => Promise<T>,
  publish: (value: T) => void,
  fail: (error: unknown) => void,
): Promise<boolean> {
  const token = gate.begin();
  try {
    const value = await fetcher();
    if (!gate.accept(token, requestFingerprint, currentFingerprint())) return false;
    publish(value);
    return true;
  } catch (e) {
    if (gate.accept(token, requestFingerprint, currentFingerprint())) fail(e);
    return false;
  }
}
