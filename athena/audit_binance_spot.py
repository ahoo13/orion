"""Audit one UTC day of official Binance spot archives; no network or accounts."""
import argparse
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

FIVE_MIN_US = 300_000_000


def rows(path):
    path = Path(path)
    digest = sha256(path.read_bytes()).hexdigest()
    checksum = Path(f"{path}.CHECKSUM").read_text(encoding="ascii").split()
    if checksum != [digest, path.name]:
        raise ValueError(f"checksum mismatch: {path.name}")
    with ZipFile(path) as archive:
        names = archive.namelist()
        if names != [path.stem + ".csv"]:
            raise ValueError(f"unexpected ZIP entries: {path.name}")
        with archive.open(names[0]) as item, TextIOWrapper(item, encoding="utf-8") as csvfile:
            yield from csv.reader(csvfile)


def spot_btc_audit(trades, candles, day):
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * 1_000_000
    end = start + 288 * FIVE_MIN_US
    bars = {}
    prior_id = None
    last_ts = start
    aggregate_count = 0
    for row in trades:
        if len(row) != 8:
            raise ValueError("unexpected aggregate trade schema")
        aid, p, q, first, last, ts, maker, _ = row
        aid, first, last, ts = map(int, (aid, first, last, ts))
        p, q = Decimal(p), Decimal(q)
        if not (start <= ts < end and ts >= last_ts and first <= last
                and p.is_finite() and q.is_finite() and p > 0 and q > 0
                and maker in ("True", "False")
                and (prior_id is None or aid == prior_id + 1)):
            raise ValueError(f"unexpected aggregate trade metadata: {aid}")
        prior_id, last_ts = aid, ts
        aggregate_count += 1
        idx = (ts - start) // FIVE_MIN_US
        bar = bars.setdefault(idx, [p, p, p, p, Decimal(0), Decimal(0), Decimal(0), Decimal(0), 0])
        bar[1], bar[2], bar[3] = max(bar[1], p), min(bar[2], p), p
        bar[4] += q
        bar[5] += p * q
        bar[8] += last - first + 1
        if maker == "False":
            bar[6] += q
            bar[7] += p * q
    matches = 0
    mismatches = []
    for idx, row in enumerate(candles):
        if len(row) != 12 or int(row[0]) != start + idx * FIVE_MIN_US:
            raise ValueError("unexpected kline schema, day or interval")
        expected = [Decimal(row[i]) for i in (1, 2, 3, 4, 5, 7, 9, 10)] + [int(row[8])]
        actual = bars.get(idx)
        fields = ("open", "high", "low", "close", "base_volume", "quote_volume",
                  "taker_buy_base", "taker_buy_quote", "trade_count")
        unequal = list(fields) if actual is None else [
            field for field, a, b in zip(fields, actual, expected) if a != b
        ]
        if unequal:
            mismatches.append({"index": idx, "fields": unequal})
        else:
            matches += 1
    if matches + len(mismatches) != 288 or len(bars) != 288:
        raise ValueError("not a full UTC day")
    return {
        "day": day.isoformat(), "interval": "5m", "symbol": "BTCUSDT",
        "market": "Binance spot", "aggregate_trades": aggregate_count,
        "matched_bars": matches, "mismatches": mismatches,
        "taker_buy_minus_sell_quote": str(sum(2 * b[7] - b[5] for b in bars.values())),
        "book_depth_measured": False, "live_signal_allowed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    trades = args.directory / f"BTCUSDT-aggTrades-{args.day}.zip"
    candles = args.directory / f"BTCUSDT-5m-{args.day}.zip"
    output = spot_btc_audit(rows(trades), rows(candles), args.day)
    print(json.dumps(output, sort_keys=True))
    return int(bool(output["mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
