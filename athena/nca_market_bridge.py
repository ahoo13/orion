"""Read-only ATHENA research adapter: BTC/USDT Binance spot 5m, closed UTC days."""
import csv
import hashlib
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

IDENTITY = 'binance:spot:BTC/USDT:5m:ohlcv'
STEP = 300_000
COUNT = 288
REST = 'https://data-api.binance.vision/api/v3/klines'
ARCHIVE = 'https://data.binance.vision/data/spot/daily/klines/BTCUSDT/5m/'
FIELDS = ('open', 'high', 'low', 'close', 'volume_base', 'volume_quote', 'taker_buy_quote')
MAX_BYTES = 1_048_576

def window(day):
    d = date.fromisoformat(day)
    if d.isoformat() != day:
        raise ValueError('use YYYY-MM-DD')
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) * 1000

def download(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as res:
        data = res.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('response too large')
    return data

def normalize(rows, start):
    if len(rows) != COUNT:
        raise ValueError('stale or incomplete window')
    out = []
    for i, r in enumerate(rows):
        if not isinstance(r, (list, tuple)) or len(r) != 12:
            raise ValueError('unexpected kline schema')
        t = int(r[0])
        if t >= 10**14:
            if t % 1000:
                raise ValueError('invalid open timestamp precision')
            t //= 1000
        if t != start + i * STEP:
            raise ValueError('stale or non-contiguous window')
        try:
            o,h,l,c,b,q,tb = [Decimal(str(r[j])) for j in (1,2,3,4,5,7,10)]
        except InvalidOperation as err:
            raise ValueError('invalid numeric value') from err
        if not (all(x.is_finite() for x in (o,h,l,c,b,q,tb))
                and 0 < l <= min(o,c) <= max(o,c) <= h
                and b >= 0 and 0 <= tb <= q):
            raise ValueError('invalid OHLCV or taker volume')
        out.append((t,o,h,l,c,b,q,tb))
    return tuple(out)

class Bridge:
    def __init__(self, fetch=download, clock=time.time, sleep=time.sleep,
                 timeout=8, cooldown=30, attempts=2, threshold=2, cache_days=8):
        if attempts not in (1, 2, 3) or threshold < 1 or cache_days < 1 or timeout <= 0 or cooldown < 0:
            raise ValueError('invalid bridge settings')
        self.fetch, self.clock, self.sleep = fetch, clock, sleep
        self.timeout, self.cooldown = timeout, cooldown
        self.attempts, self.threshold, self.cache_days = attempts, threshold, cache_days
        self.health = {name: {'consecutive_failures': 0, 'open_until': 0}
                       for name in ('binance_rest', 'binance_archive')}
        self.cache = {}
        self.failover_days = set()
        # A disagreement is stronger than an outage; it is not an evictable cache entry.
        self.conflict_days = set()

    def _source(self, name, day, start):
        if name == 'binance_rest':
            qs = urllib.parse.urlencode(dict(symbol='BTCUSDT', interval='5m',
                                            startTime=start, endTime=start+86_400_000-1, limit=COUNT))
            return normalize(json.loads(self.fetch(REST+'?'+qs,self.timeout)),start)
        filename='BTCUSDT-5m-'+day+'.zip'
        checksum=self.fetch(ARCHIVE+filename+'.CHECKSUM',self.timeout).decode('ascii').split()
        raw=self.fetch(ARCHIVE+filename,self.timeout)
        if len(checksum)!=2 or checksum[1].lstrip('*')!=filename or hashlib.sha256(raw).hexdigest()!=checksum[0].lower():
            raise ValueError('ZIP SHA-256 verification failed')
        member=filename[:-4]+'.csv'
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.namelist()!=[member] or z.getinfo(member).file_size > MAX_BYTES:
                raise ValueError('unexpected archive member')
            data=z.read(member).decode('utf-8')
        return normalize(list(csv.reader(io.StringIO(data))),start)

    def _get(self, name, day, start):
        state=self.health[name]
        if state['open_until'] > self.clock():
            return None,'circuit_open'
        for attempt in range(self.attempts):
            try:
                bars=self._source(name,day,start)
            except urllib.error.HTTPError as err:
                code=err.code
                retry=code in (408,500,502,503,504)
                reason='http_'+str(code)
                if code in (418,429):
                    raw=err.headers.get('Retry-After', '') if err.headers else ''
                    state['open_until']=self.clock()+max(self.cooldown,int(raw) if raw.isdigit() else 60)
            except (OSError,TimeoutError):
                retry,reason=True,'network_or_timeout'
            except (ValueError,TypeError,KeyError,IndexError,OverflowError,zipfile.BadZipFile) as err:
                retry,reason=False,str(err) if type(err) is ValueError else 'invalid_response'
            else:
                state.update(consecutive_failures=0,open_until=0)
                return bars,'ok'
            if not retry or attempt+1==self.attempts:
                break
            self.sleep(min(2 ** attempt,4))
        state['consecutive_failures']+=1
        if state['consecutive_failures']>=self.threshold:
            state['open_until']=max(state['open_until'],self.clock()+self.cooldown)
        return None,reason

    def read_day(self, day, *, crosscheck=False):
        start=window(day)
        if start+86_400_000 > self.clock()*1000:
            raise ValueError('only completed UTC days are supported')
        primary, pa=self._get('binance_rest',day,start)
        recovery=(day in self.failover_days)
        should_compare=crosscheck or recovery or day in self.conflict_days
        backup, ba=self._get('binance_archive',day,start) if primary is None or should_compare else (None,'not_checked')
        check='not_checked'
        source=None
        stamp=None
        bars=None
        status='missing'
        if primary is not None and backup is not None:
            check='match' if primary == backup else 'mismatch'
        elif should_compare:
            check='unavailable'
        if check=='mismatch':
            self.conflict_days.add(day)
        elif check=='match':
            self.conflict_days.discard(day)
        if day in self.conflict_days:
            status='conflict'
        elif primary is not None and (not should_compare or check=='match'):
            bars,status,source=primary,'historical_primary','binance_rest'
            self.failover_days.discard(day)
        elif backup is not None:
            bars,status,source=backup,'historical_backup','binance_archive'
            self.failover_days.add(day)
        elif day in self.cache:
            bars,source,stamp=self.cache[day]
            status='cached'
        if status.startswith('historical'):
            stamp=self.clock()
            if day in self.cache:
                del self.cache[day]
            self.cache[day]=(bars,source,stamp)
            while len(self.cache)>self.cache_days:
                old = next(iter(self.cache))
                self.cache.pop(old)
                self.failover_days.discard(old)
        return dict(identity=IDENTITY, day_utc=day, status=status, source=source,
                    checked_at_utc=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),
                    source_fetched_at_utc=datetime.fromtimestamp(stamp,timezone.utc).isoformat() if stamp is not None else None,
                    historical_research_usable=status.startswith('historical'),
                    live_signal_allowed=False, crosscheck=check,
                    health={'binance_rest':pa,'binance_archive':ba},
                    bars=[] if not bars else [dict(open_time_ms=b[0], **{k:str(v) for k,v in zip(FIELDS,b[1:])},
                                    aggressor_quote_delta=str(2*b[7]-b[6])) for b in bars])

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('utc_day')
    p.add_argument('--verify',action='store_true',help='Require available, exactly matching data channels')
    p.add_argument('--fail-primary',action='store_true',help='Inject a primary timeout for the public-archive smoke test')
    args=p.parse_args()
    def fetch(url, timeout):
        if args.fail_primary and url.startswith(REST):
            raise TimeoutError('injected timeout')
        return download(url,timeout)
    result=Bridge(fetch=fetch).read_day(args.utc_day,crosscheck=args.verify)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result['historical_research_usable'] and
                     (not args.verify or result['crosscheck']=='match') else 1)
