"""One-off policy-frozen Dec 15 research capture. Run without credentials."""
import concurrent.futures as cf
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import re
import subprocess
import sys
import time
from urllib.parse import urljoin, urlsplit

BLS = "https://www.bls.gov/news.release/ppi.htm"
NY = "https://www.newyorkfed.org/survey/empire/empiresurvey_overview.html"
T = datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc).timestamp()
END = T + 135
MARK = b"\nATHENA_HTTP_STATUS_9644\n"


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def flat(s):
    return " ".join(unescape(s).split())


def bls_ppi(body, period="November", release_month="December", release_day=15):
    s = flat(re.sub(r"<[^>]*>", " ", body.decode("utf-8", "replace")))
    m = re.search(r"PRODUCER PRICE INDEXES\s*[-–—]\s*(\w+) 2026\b", s, re.I)
    if not m or m.group(1).casefold() != period.casefold():
        raise ValueError("wrong actual PPI heading")
    embargo = rf"8:30 a\.m\.\s*\(ET\)\s+\w+,\s+{release_month}\s+{release_day},\s+2026"
    if not re.search(embargo, s[max(0, m.start() - 1500):m.start()], re.I):
        raise ValueError("wrong actual PPI release header")
    headline = s[m.end():m.end()+550]
    k = re.search(r"Producer Price Index for final demand\s+(rose|increased|fell|decreased|declined|was unchanged|was flat)(?:\s+(\d+(?:\.\d+)?)\s+percent)?", headline, re.I)
    if not k or (not k.group(2) and k.group(1).lower() not in ("was unchanged", "was flat")):
        raise ValueError("no final-demand first headline value")
    return ("-" if k.group(1).lower() in ("fell", "declined", "decreased") else "") + (k.group(2) or "0")


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs).get("href") or "")


def ny_pdf_url(body, month="12"):
    parser = Links()
    parser.feed(body.decode("utf-8", "replace"))
    links = set()
    for href in parser.links:
        url = urljoin(NY, href)
        x = urlsplit(url)
        if x.scheme == "https" and x.netloc == "www.newyorkfed.org" and re.fullmatch(
            rf"/medialibrary/media/survey/empire/empire2026/2026_{month}_empire-state-manufacturing-survey\.pdf",
            x.path, re.I,
        ):
            links.add(url)
    if len(links) != 1:
        raise ValueError("target period PDF not uniquely linked")
    return links.pop()


def ny_value(pdf, period="December"):
    proc = subprocess.run(["pdftotext", "-f", "1", "-l", "1", "-", "-"], input=pdf, capture_output=True, timeout=3, check=True)
    s = flat(proc.stdout.decode("utf-8", "replace"))
    if not re.search(rf"\b{period} 2026\b", s[:220], re.I) or not re.search(r"Empire State Manufacturing Survey", s[:400], re.I):
        raise ValueError("wrong actual Empire PDF title")
    k = re.search(r"general business conditions index.{0,135}?\b(?:to|at|at a reading of)\s+([−-]?\d+(?:\.\d+)?)", s[0:4500], re.I)
    if not k:
        raise ValueError("no verified Empire headline value")
    return k.group(1).replace("−", "-")


def fetch(url, tape):
    begin, mono = time.time(), time.monotonic()
    if begin >= END:
        raise ValueError("request past hard stop")
    seconds = min(8, END-begin)
    p = subprocess.run(["curl", "--proto", "=https", "-sS", "--max-time", str(seconds),
         "--max-filesize", "3000000", "--write-out", "\\nATHENA_HTTP_STATUS_9644\\n%{http_code}", url],
        capture_output=True, timeout=seconds+1)
    body, delim, code = p.stdout.rpartition(MARK)
    done = time.time()
    code = int(code) if delim and code.isdigit() else 0
    row = dict(url=url, start_utc=stamp(begin), body_done_utc=stamp(done),
               elapsed_s=round(time.monotonic()-mono, 3),status=code,
               sha256=sha256(body).hexdigest() if body else None,complete=p.returncode==0)
    tape.append(row)
    if code == 429:
        raise PermissionError("429; stop this source")
    if not row["complete"] or code != 200 or not body or done < begin or done > END:
        raise ValueError("invalid, partial, late or unsuccessful HTTP response")
    return body


def sample(source, offset):
    row = dict(source=source, period='2026-11' if source=='BLS' else '2026-12',
               offset_s=offset, http=[], accepted=False)
    start = time.time()
    try:
        top = fetch(BLS if source=="BLS" else NY,row["http"])
        if source=="BLS":
            value = bls_ppi(top)
        else:
            value = ny_value(fetch(ny_pdf_url(top),row["http"]))
        now=time.time()
        if offset < 0 or start < T or now < start or now > END:
            raise ValueError("not a verified in-window post-embargo read")
        row.update(accepted=True,value=value,verified_utc=stamp(now),observed_delay_s=round(now-T,3))
    except Exception as exc:
        row.update(reason=str(exc), stop_source=isinstance(exc,PermissionError))
    return row


def capture(source):
    for offset in (-15,0,15,30,60,120):
        at=T+offset
        now=time.time()
        if now>at+2:
            print(json.dumps(dict(source=source, offset_s=offset, skipped="missed poll target")), flush=True)
            continue
        time.sleep(max(0,at-now))
        row=sample(source,offset)
        print(json.dumps(row),flush=True)
        if row["accepted"] or row.get("stop_source"):
            break


if __name__ == "__main__":
    if sys.argv[1:] != ["--capture"] or not T-600 <= time.time() < END:
        raise SystemExit("run --capture only for the frozen release window")
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        for result in pool.map(capture,("BLS","NYFED")):
            pass
