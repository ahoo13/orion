"""Short, read-only experiment: one Binance connection survives another's outage."""
from datetime import datetime, timezone
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic, sleep
import json
from urllib.request import urlopen
from websockets.sync.client import connect
from probe_binance_book import SPOT, STREAM, levels, top


def update(last, first, end):
    if not 0 < first <= end:
        raise ValueError("bad sequence")
    if end <= last:
        return last
    if first > last + 1:
        raise ValueError(f"uncovered sequence after {last}: {first}–{end}")
    return end


def capture(name, out, stop):
    try:
        with connect(STREAM, open_timeout=20, close_timeout=1) as ws:
            with urlopen(SPOT, timeout=10) as response:
                snap = json.load(response)
            bid, ask = dict(levels(snap["bids"])), dict(levels(snap["asks"]))
            last = snap["lastUpdateId"]
            out.put((name, "snapshot", monotonic(), last))
            while not stop.is_set():
                o = json.loads(ws.recv(timeout=4))
                d = o["data"]
                if o["stream"] == "btcusdt@depth5@100ms":
                    out.put((name, "partial", monotonic(), d["lastUpdateId"], (levels(d["bids"]), levels(d["asks"]))))
                    continue
                if o["stream"] != "btcusdt@depth@100ms" or d["s"] != "BTCUSDT":
                    raise ValueError("unexpected stream")
                prev = last
                last = update(last, d["U"], d["u"])
                if prev == last:
                    continue
                for changes, target in ((d["b"], bid), (d["a"], ask)):
                    for p, q in levels(changes):
                        if q:
                            target[p] = q
                        else:
                            target.pop(p, None)
                out.put((name, "diff", monotonic(), last, top(bid, ask), d["U"]))
        out.put((name, "closed", monotonic()))
    except Exception as exc:
        out.put((name, "error", monotonic(), type(exc).__name__, str(exc)))


def main():
    queue = Queue()
    stops = {n: Event() for n in ("A", "B", "A2")}
    threads = {}

    def start(n):
        threads[n] = Thread(target=capture, args=(n, queue, stops[n]), daemon=True)
        threads[n].start()

    start_at = datetime.now(timezone.utc).isoformat()
    t0 = monotonic()
    diff = {n: {} for n in stops}
    control = {}
    snapshots = {}
    before = restored = shut = down_at = None
    b_rows = []
    start("A")
    sleep(0.5)
    start("B")
    try:
        while monotonic() - t0 < 70:
            if shut is not None and monotonic() >= shut + 10 and "A2" not in threads:
                start("A2")
            try:
                n, action, t, *row = queue.get(timeout=1)
            except Empty:
                continue
            if action == "error":
                raise RuntimeError(f"{n} {row}")
            if action == "snapshot":
                snapshots[n] = row[0]
            if action == "closed" and n == "A":
                shut = t
            if action == "diff":
                k, book, first = row
                diff[n][k] = (t, book)
                if n == "B":
                    b_rows.append((k, first, t))
            if action == "partial" and n == "B":
                k, book = row
                control[k] = book
            pre = diff["B"].keys() & diff["A"].keys()
            aligned = diff["B"].keys() & diff["A2"].keys()
            if len(pre) >= 10 and not stops["A"].is_set():
                down_at = monotonic()
                before = max(pre)
                stops["A"].set()
            if len(aligned) >= 10:
                restored = min(aligned)
                break
        if not all(v is not None for v in (before, shut, restored)):
            raise RuntimeError("insufficient overlap")
        span = [(k, first, t) for k, first, t in b_rows if before < k <= restored]
        current = before
        for k, first, t in span:
            current = update(current, first, k)
        assert current == restored and span
        comparisons = [k for k, u, t in span if k in control and shut <= t < diff["A2"][restored][0]]
        assert len(comparisons) >= 10
        assert all(diff["B"][k][1] == control[k] for k in comparisons)
        assert all(diff["B"][k][1] == diff["A"][k][1] for k in pre)
        assert all(diff["B"][k][1] == diff["A2"][k][1] for k in aligned)
        skipped = None
        for i in range(1, len(span) - 1):
            if span[i+1][1] > span[i-1][0] + 1:
                try:
                    update(span[i-1][0], span[i+1][1], span[i+1][0])
                except ValueError:
                    skipped = span[i][0]
                    break
        assert skipped is not None
        print(json.dumps({"started_utc":start_at,"finished_utc":datetime.now(timezone.utc).isoformat(),
             "snapshot_ids":snapshots,"anchor":before,"restored_common_id":restored,
             "actual_closed_to_first_common_seconds":round(diff["A2"][restored][0]-shut,3),
             "disconnect_requested_offset_s":round(down_at-t0,3),
             "B_bridge_frames":len(span),"B_during_window_frames":sum(shut<=t<diff["A2"][restored][0] for _,_,t in span),
             "same_id_A_B_before":len(pre),"same_id_B_partial_during":len(comparisons),
             "same_id_A2_B_after":len(aligned),"negative_control_removed_frame_u":skipped,
             "old_gap_repaired":False,"host_redundancy_proven":False,
             "live_signal_allowed":False},sort_keys=True))
    finally:
        for signal in stops.values():
            signal.set()


if __name__ == "__main__":
    main()
