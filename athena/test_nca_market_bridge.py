import hashlib, io, json, unittest, urllib.error, zipfile
from nca_market_bridge import Bridge, COUNT, REST, STEP, window

DAY='2026-04-20'
START=window(DAY)
NOW=START/1000+86401
FILE='BTCUSDT-5m-'+DAY

def rows(start=START, buy='24'):
    return [[start+i*STEP,'10','12','9','11','5',0,'50',1,'2',buy,'0'] for i in range(COUNT)]

class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.timestamp=NOW
        self.errors={}
        self.hits=[]
        self.delays=[]
        self.primary=rows()
        self.backup=rows()
        self.hash_bad=False
        self.bridge=Bridge(fetch=self.fetch, clock=lambda:self.timestamp,sleep=self.delays.append)

    def fetch(self,url,timeout):
        key='rest' if url.startswith(REST) else 'archive'
        self.hits.append(key)
        if key in self.errors:
            raise self.errors[key]
        if key=='rest':
            return json.dumps(self.primary).encode()
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as z:
            z.writestr(FILE+'.csv','\n'.join(','.join(map(str,row)) for row in self.backup))
        raw=stream.getvalue()
        if url.endswith('.CHECKSUM'):
            return ((('0'*64) if self.hash_bad else hashlib.sha256(raw).hexdigest())+'  '+FILE+'.zip').encode()
        return raw

    def read(self,verify=False):
        return self.bridge.read_day(DAY,crosscheck=verify)

    def test_exact_crosscheck(self):
        x=self.read(True)
        self.assertEqual((x['status'],x['crosscheck'],len(x['bars'])),('historical_primary','match',288))
        self.assertFalse(x['live_signal_allowed'])
        self.assertEqual(x['bars'][0]['aggressor_quote_delta'],'-2')

    def test_timeout_failover_and_backoff(self):
        self.errors['rest']=TimeoutError()
        x=self.read()
        self.assertEqual((x['status'],x['source']),('historical_backup','binance_archive'))
        self.assertEqual(self.delays,[1])

    def test_rate_limit_circuit_and_recover(self):
        self.errors['rest']=urllib.error.HTTPError(REST,429,'limit',{'Retry-After':'100'},None)
        self.assertEqual(self.read()['status'],'historical_backup')
        self.assertEqual(self.read()['health']['binance_rest'],'circuit_open')
        self.assertEqual(self.hits.count('rest'),1)
        self.timestamp+=101
        del self.errors['rest']
        x=self.read()
        self.assertEqual((x['status'],x['crosscheck']),('historical_primary','match'))

    def test_stale(self):
        self.primary=rows(START-STEP)
        self.assertEqual(self.read()['status'],'historical_backup')

    def test_anomaly(self):
        self.primary=rows(buy='51')
        self.assertEqual(self.read()['status'],'historical_backup')

    def test_conflict_suspends(self):
        self.read()
        self.backup=rows(buy='23')
        x=self.read(True)
        self.assertEqual((x['status'],x['bars']),('conflict',[]))
        self.assertFalse(x['historical_research_usable'])

    def test_conflict_is_not_cleared_by_unchecked_primary(self):
        self.read()
        self.backup=rows(buy='23')
        self.assertEqual(self.read(True)['status'],'conflict')
        self.errors['archive']=TimeoutError()
        x=self.read()
        self.assertEqual((x['status'],x['bars']),('conflict',[]))
        self.assertFalse(x['historical_research_usable'])

    def test_conflict_survives_primary_loss_then_requires_exact_match(self):
        self.backup=rows(buy='23')
        self.assertEqual(self.read(True)['status'],'conflict')
        self.errors['rest']=TimeoutError()
        x=self.read()
        self.assertEqual((x['status'],x['bars'],x['historical_research_usable']),('conflict',[],False))
        del self.errors['rest']
        self.assertEqual(self.read()['status'],'conflict')
        self.backup=rows()
        x=self.read()
        self.assertEqual((x['status'],x['crosscheck'],len(x['bars'])),('historical_primary','match',288))

    def test_conflict_survives_cache_capacity_pressure(self):
        self.bridge.cache_days=1
        self.read()
        self.backup=rows(buy='23')
        self.assertEqual(self.read(True)['status'],'conflict')
        other='2026-04-19'
        self.primary=rows(window(other))
        self.assertEqual(self.bridge.read_day(other)['status'],'historical_primary')
        self.assertNotIn(DAY,self.bridge.cache)
        self.primary=rows()
        self.errors['archive']=TimeoutError()
        x=self.read()
        self.assertEqual((x['status'],x['source'],x['bars']),('conflict',None,[]))

    def test_checksum_and_all_missing(self):
        self.hash_bad=True
        self.errors['rest']=TimeoutError()
        x=self.read()
        self.assertEqual((x['status'],x['bars']),('missing',[]))
        self.assertEqual(x['health']['binance_archive'],'ZIP SHA-256 verification failed')

    def test_all_disconnected_after_last_good(self):
        first=self.read()
        self.timestamp+=5
        self.errors.update(rest=TimeoutError(),archive=TimeoutError())
        x=self.read()
        self.assertEqual(x['status'],'cached')
        self.assertEqual(x['source_fetched_at_utc'],first['source_fetched_at_utc'])
        self.assertFalse(x['historical_research_usable'])

    def test_no_recovery_until_consistent(self):
        self.errors['rest']=TimeoutError()
        self.read()
        del self.errors['rest']
        self.errors['archive']=TimeoutError()
        self.assertEqual(self.read()['status'],'cached')

    def test_unclosed_day(self):
        with self.assertRaises(ValueError): self.bridge.read_day('2026-04-21')

if __name__=='__main__':
    unittest.main()
