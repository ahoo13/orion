"""China Sports Lottery (竞彩, "JC") public fixtures/odds adapter.

Source: the public calculator API used by www.sporttery.cn (no account, no key, no paid feed):
  football   https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry?poolCode=hhad,had&channel=c
  basketball https://webapi.sporttery.cn/gateway/jc/basketball/getMatchCalculatorV1.qry?poolCode=hdc,hilo,mnl&channel=c

Fields used per match: matchId, matchNumStr, leagueAbbName, matchDate+matchTime (Beijing time),
homeTeamAbbName/awayTeamAbbName, matchStatus, and per pool the odds object (had/hhad, mnl/hdc/hilo:
h/d/a or h/l, goalLine, updateDate+updateTime) plus poolList[].bettingSingle / bettingAllup
(single / parlay eligibility). Lines (goalLine) apply to the HOME team for HHAD/HDC; HILO is the
total-points line (h = over/大, l = under/小).

Refresh: fetched on demand, at most once per MIN_INTERVAL seconds per sport (cached in memory).
Failure modes: network error/timeout, non-200, success=false, schema change. On failure the last
good snapshot is returned marked stale with the error; with no snapshot an empty list is returned
with the error. Odds and timestamps are only ever taken from the source - never invented.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

URLS = {
    "football": "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry?poolCode=hhad,had&channel=c",
    "basketball": "https://webapi.sporttery.cn/gateway/jc/basketball/getMatchCalculatorV1.qry?poolCode=hdc,hilo,mnl&channel=c",
}
MIN_INTERVAL = 20.0
TIMEOUT = 15.0
STALE_AFTER = 300.0  # seconds since last successful fetch

# market code -> (kind, picks: (source key, normalized pick, label))
MARKETS = {
    "football": {
        "HAD": ("1x2", [("h", "team1", "主胜"), ("d", "draw", "平"), ("a", "team2", "客胜")]),
        "HHAD": ("handicap", [("h", "team1", "让胜"), ("d", "draw", "让平"), ("a", "team2", "让负")]),
    },
    "basketball": {
        "MNL": ("1x2", [("h", "team1", "主胜"), ("a", "team2", "客胜")]),
        "HDC": ("handicap", [("h", "team1", "让分主胜"), ("a", "team2", "让分客胜")]),
        "HILO": ("total", [("h", "over", "大分"), ("l", "under", "小分")]),
    },
}


def _odds(v) -> Optional[str]:
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    return str(d.quantize(Decimal("0.01"))) if d.is_finite() and d > 1 else None


def _required_list(obj, key: str) -> list:
    if not isinstance(obj, dict) or not isinstance(obj.get(key), list):
        raise ValueError(f"invalid JC response: {key} must be a list")
    return obj[key]


def parse(sport: str, payload: dict) -> dict:
    """Normalise one API response. Raises ValueError on an unexpected schema."""
    if not payload.get("success") or "value" not in payload:
        raise ValueError(f"source reported failure: {payload.get('errorCode')} {payload.get('errorMessage')}")
    value = payload["value"]
    fixtures = []
    for day in _required_list(value, "matchInfoList"):
        for m in _required_list(day, "subMatchList"):
            pools = {p.get("poolCode", "").upper(): p for p in m.get("poolList", [])}
            markets = []
            for code, (kind, picks) in MARKETS[sport].items():
                o = m.get(code.lower()) or {}
                pool = pools.get(code)
                if not o or pool is None:
                    continue
                sels = []
                for key, pick, label in picks:
                    price = _odds(o.get(key))
                    if price:
                        sels.append({"key": key, "pick": pick, "label": label, "odds": price})
                if not sels:
                    continue
                line = (o.get("goalLine") or "").strip() or None
                markets.append({
                    "code": code, "kind": kind, "line": line, "selections": sels,
                    "single": pool.get("bettingSingle") == 1, "parlay": pool.get("bettingAllup") == 1,
                    "updated": f"{o.get('updateDate', '')} {o.get('updateTime', '')}".strip(),
                    "pool_status": pool.get("poolStatus") or m.get("matchStatus"),
                })
            fixtures.append({
                "id": f"{sport[:2].upper()}-{m['matchId']}", "sport": sport, "match_id": m["matchId"],
                "num": m.get("matchNumStr", ""), "league": m.get("leagueAbbName", ""),
                "kickoff": f"{m.get('matchDate', '')} {m.get('matchTime', '')}".strip(),  # Beijing time
                "home": m.get("homeTeamAbbName", ""), "away": m.get("awayTeamAbbName", ""),
                "status": m.get("matchStatus", ""), "markets": markets,
                "single": any(x["single"] for x in markets), "parlay": any(x["parlay"] for x in markets),
            })
    fixtures.sort(key=lambda f: (f["kickoff"], f["num"]))
    return {"fixtures": fixtures, "source_updated": value.get("lastUpdateTime"),
            "count": len(fixtures)}


def _http_get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ORION local analysis)",
                                               "Referer": "https://www.sporttery.cn/"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if r.status != 200:
            raise ValueError(f"HTTP {r.status}")
        return json.loads(r.read().decode("utf-8"))


class JcFeed:
    def __init__(self, fetch: Callable[[str], dict] = _http_get, clock: Callable[[], float] = time.time):
        self._fetch, self._clock = fetch, clock
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def get(self, sport: str, refresh: bool = False) -> dict:
        if sport not in URLS:
            raise ValueError("sport must be football or basketball")
        with self._lock:
            now = self._clock()
            c = self._cache.get(sport)
            due = c is None or (refresh and now - c["attempted"] >= MIN_INTERVAL) or now - c["attempted"] >= 60
            if due:
                try:
                    data = parse(sport, self._fetch(URLS[sport]))
                    c = {"data": data, "ok_at": now, "attempted": now, "error": None}
                except Exception as e:  # noqa: BLE001 - any source failure keeps the last good data
                    c = dict(c or {"data": {"fixtures": [], "source_updated": None, "count": 0}, "ok_at": None},
                             attempted=now, error=f"{type(e).__name__}: {e}")
                self._cache[sport] = c
            age = None if c["ok_at"] is None else now - c["ok_at"]
            status = "ok" if c["error"] is None and age is not None and age < STALE_AFTER else (
                "unavailable" if c["ok_at"] is None else "stale")
            return dict(c["data"], sport=sport, source="sporttery.cn public calculator API", url=URLS[sport],
                        status=status, error=c["error"],
                        fetched_at=_iso(c["ok_at"]), checked_at=_iso(c["attempted"]),
                        age_seconds=None if age is None else round(age))


def _iso(ts: Optional[float]) -> Optional[str]:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


FEED = JcFeed()
