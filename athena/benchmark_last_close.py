"""Compute a fixed last-close BTCUSDT benchmark from checksum-verified Binance monthly ZIPs."""
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

def read_month(stem):
    path=Path(stem+".zip")
    checksum=sha256(path.read_bytes()).hexdigest()
    if Path(stem+".zip.CHECKSUM").read_text().split() != [checksum,path.name]:
        raise ValueError("archive hash mismatch")
    with ZipFile(path) as z:
        if z.namelist() != [stem+".csv"]:
            raise ValueError("unexpected archive contents")
        with z.open(stem+".csv") as f:
            out={}
            for r in csv.reader(TextIOWrapper(f,encoding="utf-8")):
                ts=int(r[0])
                if ts in out or int(r[6])!=ts+299999999:
                    raise ValueError("invalid or duplicate candle")
                p=Decimal(r[4])
                if not p.is_finite() or p<=0:
                    raise ValueError("invalid close")
                out[ts]=p
    return checksum,out

def main():
    data={}
    hashes={}
    for month in ("2026-04","2026-05"):
        h,rows=read_month("BTCUSDT-5m-"+month)
        if data.keys() & rows.keys():
            raise ValueError("months overlap")
        hashes[month]=h
        data.update(rows)
    windows=[]
    for i in range(16):
        start=datetime(2026,4,19,tzinfo=timezone.utc)+timedelta(days=2*i)
        begin=int(start.timestamp())*1000000
        prices=[data[begin+j*300000000] for j in range(576)]
        anchor=prices[479]
        errors=[abs(p/anchor-1)*10000 for p in prices[480:]]
        windows.append(dict(start=str(start),anchor=str(anchor),end_close=str(prices[-1]),
                            path_bps=str(sum(errors)/len(errors)),end_bps=str(errors[-1])))
    diag=windows[1:]
    print(json.dumps(dict(hashes=hashes,smoke=windows[0],window_count=len(diag),
                          diag_path_bps=str(sum(Decimal(x["path_bps"]) for x in diag)/len(diag)),
                          diag_endpoint_bps=str(sum(Decimal(x["end_bps"]) for x in diag)/len(diag)),
                          windows=diag),sort_keys=True))
if __name__=="__main__":
    main()
