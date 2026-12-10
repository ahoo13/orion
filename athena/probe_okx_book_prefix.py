"""Replay complete JSONL rows in a bounded OKX 400-level historical gzip prefix."""
from collections import Counter
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tarfile
import zlib
from hashlib import sha256


def replay_prefix(data):
    if len(data) > 262_144:
        raise ValueError("expected the first 256 KiB only")
    unpacked = zlib.decompressobj(31).decompress(data, 4_000_000)
    with tarfile.open(fileobj=io.BytesIO(unpacked), mode="r|") as archive:
        member = archive.next()
        if not member or not member.isfile() or member.offset_data >= len(unpacked):
            raise ValueError("missing or incomplete order-book tar member")
        complete = unpacked[member.offset_data : member.offset_data + member.size].split(b"\n")[:-1]
    frames = list(map(json.loads, complete))
    if not frames or frames[0]["action"] != "snapshot":
        raise ValueError("no initial snapshot")
    bids, asks = {}, {}
    prev = None
    actions = Counter()
    for row in frames:
        ts = int(row["ts"])
        action = row["action"]
        if row["instId"] != "BTC-USDT" or (prev is not None and ts < prev):
            raise ValueError("unexpected symbol or out-of-order timestamp")
        if action == "snapshot":
            bids.clear()
            asks.clear()
        elif action != "update":
            raise ValueError("unexpected archive action")
        for target, changes in ((bids, row["bids"]), (asks, row["asks"])):
            for price, qty, _order_count in changes:
                p, q = Decimal(price), Decimal(qty)
                if not p.is_finite() or not q.is_finite() or p <= 0 or q < 0:
                    raise ValueError("invalid price or size")
                if q:
                    target[p] = q
                else:
                    target.pop(p, None)
        if not bids or not asks or max(bids) >= min(asks):
            raise ValueError("empty or crossed replay book")
        actions[action] += 1
        prev = ts
    return {"records": len(frames), "actions": dict(actions), "first_ms": int(frames[0]["ts"]),
            "last_ms": prev, "last_bid": str(max(bids)), "last_ask": str(min(asks)),
            "prefix_sha256": sha256(data).hexdigest(), "native_sequence_validated": False,
            "full_day_validated": False}


if __name__ == "__main__":
    with Path(sys.argv[1]).open("rb") as prefix:
        print(json.dumps(replay_prefix(prefix.read(262_145)), sort_keys=True))
