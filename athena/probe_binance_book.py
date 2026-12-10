import json, time, sys, urllib.request
from decimal import Decimal
from datetime import datetime, timezone
from websockets.sync.client import connect

SPOT = "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=1000"
STREAM = "wss://data-stream.binance.vision/stream?streams=btcusdt@depth@100ms/btcusdt@depth5@100ms"

def now():
    return datetime.now(timezone.utc).isoformat()
def top(b, a):
    return tuple(sorted(b.items(), reverse=True)[:5]), tuple(sorted(a.items())[:5])
def levels(rows):
    return tuple((Decimal(p), Decimal(q)) for p,q in rows)
def segment(epoch):
    start = time.monotonic()
    ws=connect(STREAM, open_timeout=8, close_timeout=1)
    try:
        r=urllib.request.urlopen(SPOT, timeout=10)
        with r:
            s = json.load(r)
        sid=s["lastUpdateId"]
        b=dict(levels(s["bids"])); a=dict(levels(s["asks"]))
        last=sid; bridge=False; first=None; expected=0
        diff={}; partial={}
        while time.monotonic()-start<22:
            o=json.loads(ws.recv(timeout=8)); d=o["data"]
            if o["stream"]=="btcusdt@depth5@100ms":
                partial[d["lastUpdateId"]]=(levels(d["bids"]),levels(d["asks"]))
            elif o["stream"]=="btcusdt@depth@100ms" and d["s"]=="BTCUSDT":
                if d["u"] <= last:
                    continue
                if not d["U"]<=last+1<=d["u"]:
                    raise RuntimeError(f"gap segment {epoch}: last {last}, incoming {d['U']}-{d['u']}")
                if not bridge:
                    first=[d["U"],d["u"]]; bridge=now()
                for data,target in ((d["b"], b), (d["a"], a)):
                    for p, q in levels(data):
                        if q: target[p]=q
                        else: target.pop(p,None)
                last=d["u"]; expected+=1
                diff[last]=top(b,a)
            else: raise RuntimeError("unexpected stream payload")
            if expected>=30 and len(diff.keys() & partial.keys())>=3:
                break
        same=sorted(diff.keys() & partial.keys())
        unequal=[k for k in same if diff[k]!=partial[k]]
        return {"epoch":epoch,"snapshot_id":sid,"first_bridge":first,"valid_at":bridge,"last_id":last,
                "validated_incremental_frames":expected,"matched_same_id":len(same)-len(unequal),
                "mismatched_same_ids":unequal,"diff_without_same_id":len(diff)-len(same),
                "partial_without_same_id":len(partial)-len(same),"seconds":round(time.monotonic()-start,3)}
    finally:
        ws.close()
if __name__=="__main__":
    print(json.dumps({"started":now()}),flush=True)
    one=segment(1); print(json.dumps(one),flush=True)
    print(json.dumps({"forced_disconnect":now(),"state":"no_current_book_publication"}),flush=True)
    time.sleep(2)
    two=segment(2); print(json.dumps(two),flush=True)
    missing=(one["last_id"]+1,two["snapshot_id"])
    print(json.dumps({"historical_gap_preserved":True,"unobserved_update_range_candidate":missing,
                      "closed_gap":False,"finished":now()}),flush=True)
    sys.exit(int(not all(x["validated_incremental_frames"]>=30 and x["matched_same_id"]>=3 and
                         not x["mismatched_same_ids"] for x in (one,two))))
