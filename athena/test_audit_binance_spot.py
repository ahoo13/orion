"""Re-run checksum and field-mismatch controls against the verified fixture."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_binance_spot import rows, spot_btc_audit

DAY = date(2026, 4, 20)
TRADES = Path(f"BTCUSDT-aggTrades-{DAY}.zip")
CANDLES = Path(f"BTCUSDT-5m-{DAY}.zip")


class OfficialArchiveControls(unittest.TestCase):
    def test_rebuild_real_candles_and_taker_buy(self):
        result = spot_btc_audit(rows(TRADES), rows(CANDLES), DAY)
        self.assertEqual(result["aggregate_trades"], 904117)
        self.assertEqual(result["matched_bars"], 288)
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(Decimal(result["taker_buy_minus_sell_quote"]), Decimal("47634437.56036270"))
        self.assertFalse(result["book_depth_measured"])
        self.assertFalse(result["live_signal_allowed"])

    def test_one_changed_quote_value_does_not_pass(self):
        altered = list(rows(CANDLES))
        altered[0][10] = str(Decimal(altered[0][10]) + 1)
        result = spot_btc_audit(rows(TRADES), altered, DAY)
        self.assertEqual(result["matched_bars"], 287)
        self.assertEqual(result["mismatches"], [{"index": 0, "fields": ["taker_buy_quote"]}])

    def test_reject_tampered_zip_before_parsing(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / CANDLES.name
            path.write_bytes(CANDLES.read_bytes() + b"\x00")
            Path(f"{path}.CHECKSUM").write_bytes(Path(f"{CANDLES}.CHECKSUM").read_bytes())
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                next(rows(path))
