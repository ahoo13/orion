"""End-to-end smoke test: start the real uvicorn server, load the built UI and run the
full flow over HTTP (plan -> restage -> ledger -> CSV). Skipped if the UI is not built."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "web" / "dist" / "index.html"

try:
    import uvicorn  # noqa: F401
    HAVE = DIST.exists()
except ImportError:
    HAVE = False

from tests.test_api import REQ  # noqa: E402


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(HAVE, "uvicorn missing or web/dist not built")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = _free_port()
        env = dict(os.environ, ORION_DB=os.path.join(cls.tmp.name, "e2e.sqlite"))
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "orion.api.main:app", "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.base = f"http://127.0.0.1:{cls.port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            cls.proc.kill()
            raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)
        cls.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, r.headers.get("content-type", ""), r.read().decode("utf-8")

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def test_full_flow(self):
        status, ctype, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn('<div id="root">', html)
        js = html.split('src="')[1].split('"')[0]
        self.assertEqual(self.get(js)[0], 200)

        plan = self.post("/api/plan", REQ)
        self.assertEqual([o["net"] for o in plan["plans"]["staged"]["outcomes"]],
                         ["-37.65", "-37.65", "-37.35", "-37.35"])
        h1 = [b for b in plan["plans"]["staged"]["bets"] if "H1" in b["name"]][0]["stake"]
        re = self.post("/api/restage", dict(REQ, h1_stake=h1, leg1_result="W",
                                            actual_crown_against_leg2={"value": "1.00", "format": "hk"}))
        ww = re["outcomes"][0]
        self.assertEqual(ww["net"], "50.10")
        row = self.post("/api/ledger", {"date": "2026-11-19", "description": "e2e", "jc_total_stake": "1000.00",
                                        "jc_rebate": ww["jc_rebate"], "jc_actual_payment": "870.00",
                                        "crown_hedge_count": 2, "crown_total_stake": "2564.00",
                                        "crown_rebate": "64.10", "final_pnl": ww["net"]})
        self.assertEqual(row["final_pnl"], "50.10")
        _, ctype, csv = self.get("/api/ledger.csv")
        self.assertIn("text/csv", ctype)
        self.assertIn("e2e", csv)


if __name__ == "__main__":
    unittest.main()
