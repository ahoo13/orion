"""ATHENA v0: offline research only. Python standard library."""
import math
import unittest


def book_metrics(bids, asks):
    """Quote-notional imbalance over supplied levels, not executed flow."""
    if not bids or not asks:
        raise ValueError('empty book')
    for side in (bids, asks):
        if any(not math.isfinite(p) or not math.isfinite(q) or p <= 0 or q <= 0 for p, q in side):
            raise ValueError('invalid level')
    bid, ask = max(p for p, q in bids), min(p for p, q in asks)
    if bid >= ask:
        raise ValueError('crossed book')
    b, a = sum(p*q for p,q in bids), sum(p*q for p,q in asks)
    return {'spread_bps': (ask-bid)/((ask+bid)/2)*10000,
            'imbalance': (b-a)/(b+a)}


def taker_delta(trades):
    """Quote-notional aggressor delta; True means buyer is maker (sell)."""
    if any(type(m) is not bool or not math.isfinite(p) or not math.isfinite(q) or p <= 0 or q <= 0 for p,q,m in trades):
        raise ValueError('invalid trade')
    return sum(p*q*(-1 if m else 1) for p,q,m in trades)


def next_bar_pnl(closes, signals, cost_bps=10):
    """Signal at close t; enter at close t+1; one-bar forward return.
    Independent spot long/flat intervals, full round-trip cost per trade.
    No compounding, funding, fill or short model; research baseline only.
    """
    if len(closes)!=len(signals) or len(closes)<3 or any(s not in (0,1) for s in signals) or any(not math.isfinite(p) or p<=0 for p in closes) or not math.isfinite(cost_bps) or not 0<=cost_bps<10000:
        raise ValueError('invalid input')
    return [signals[t]*(closes[t+2]/closes[t+1]-1-cost_bps/10000) for t in range(len(closes)-2)]


class Smoke(unittest.TestCase):
    def test_book_balanced(self):
        self.assertAlmostEqual(book_metrics([(99,101)],[(101,99)])['imbalance'],0)
    def test_book_positive(self):
        self.assertGreater(book_metrics([(99,3)],[(101,1)])['imbalance'],0)
    def test_book_crossed(self):
        with self.assertRaises(ValueError): book_metrics([(101,1)],[(100,1)])
    def test_book_invalid(self):
        with self.assertRaises(ValueError): book_metrics([(99,-1)],[(101,1)])
    def test_delta(self):
        self.assertEqual(taker_delta([(100,2,False),(100,1,True)]),100)
    def test_delta_invalid(self):
        with self.assertRaises(ValueError): taker_delta([(100,1,'false')])
    def test_next_bar(self):
        self.assertAlmostEqual(next_bar_pnl([100,200,220],[1,0,0])[0],.099)
    def test_flat(self):
        self.assertEqual(next_bar_pnl([100,90,80],[0,1,1]),[0])
    def test_cost(self):
        self.assertAlmostEqual(next_bar_pnl([100,100,100],[1,0,0])[0],-.001)

if __name__ == '__main__':
    unittest.main(verbosity=2)
