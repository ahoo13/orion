"""Issue #2 (V1.0 local use): durable storage, backups, LAN security, early settlement,
and the user's historical ¥710.18 example."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from tests.test_api import REQ

DC = {"format": "decimal", "market": "double_chance", "dc_kind": "team_or_draw", "team": "Team B"}
DC2 = dict(DC, team="Team D")  # against leg 2

# User-supplied historical example (NOT a live quote): JC 2-leg 1088 @ 1.80 x 3.35, rebate 13%;
# Crown against leg 1: 1513 @ decimal 2.07, rebate 2.5%; leg 1 lost, leg 2 not needed.
USER_EXAMPLE = {
    "date": "2026-11-19", "description": "user historical example",
    "legs": [{"match": "Leg 1", "selection": "JC pick", "jc_odds": "1.80",
              "team1": "Team A", "team2": "Team B", "jc_pick": "team1"},
             {"match": "Leg 2", "selection": "JC pick", "jc_odds": "3.35",
              "team1": "Team C", "team2": "Team D", "jc_pick": "team1"}],
    "jc_stake": "1088",
    "crown_bets": [{"kind": "against_leg1", "stake": "1513", "odds": dict(DC, value="2.07")}],
    "leg1_result": "L", "leg2_result": "unsettled", "confirm_actual": True,
}


class Isolated(unittest.TestCase):
    """Every test class gets its own ORION_HOME (never the real user folder)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = mock.patch.dict(os.environ, {"ORION_HOME": cls.tmp}, clear=False)
        cls._env.start()
        os.environ.pop("ORION_DB", None)
        os.environ.pop("ORION_LAN_TOKEN", None)
        from orion.api.main import app
        cls.app = app
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)


# ------------------------------------------------------------------ durable storage
class DurableStorage(Isolated):
    def test_ledger_and_settings_live_in_data_folder(self):
        sysinfo = self.c.get("/api/system").json()
        self.assertEqual(Path(sysinfo["data_dir"]), Path(self.tmp))
        self.assertEqual(Path(sysinfo["ledger"]), Path(self.tmp) / "orion.sqlite")
        self.assertFalse(sysinfo["lan_mode"])

    def test_default_folder_is_user_appdata_not_checkout(self):
        from orion.api import storage
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp}, clear=False):
            os.environ.pop("ORION_HOME", None)
            try:
                with mock.patch.object(storage.sys, "platform", "win32"):
                    self.assertEqual(storage.data_dir(), Path(self.tmp) / "ORION")
            finally:
                os.environ["ORION_HOME"] = self.tmp
        repo = Path(__file__).resolve().parents[1]
        self.assertNotIn(str(repo), str(storage.data_dir()))

    def test_settings_saved_and_reloaded(self):
        st = self.c.get("/api/settings").json()
        self.assertEqual(st["crown_budget"], "5000")  # defaults before anything is saved
        st.update(crown_budget="4000", jc_budget="2500")
        st["crown_rebate"]["rate"] = "0.02"
        self.assertEqual(self.c.put("/api/settings", json=st).status_code, 200)
        again = TestClient(self.app).get("/api/settings").json()  # fresh client = "after restart"
        self.assertEqual((again["crown_budget"], again["jc_budget"], again["crown_rebate"]["rate"]),
                         ("4000", "2500", "0.02"))
        self.assertTrue((Path(self.tmp) / "settings.json").exists())

    def test_invalid_settings_not_saved(self):
        before = self.c.get("/api/settings").json()
        for bad in ({"crown_budget": "-1"}, {"jc_payout_cap": "0"}, {"jc_increment": "NaN"},
                    {"crown_rebate": {"rate": "1.5"}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.c.put("/api/settings", json=dict(before, **bad)).status_code, 422)
        self.assertEqual(self.c.get("/api/settings").json(), before)

    def test_corrupt_settings_file_falls_back_to_defaults(self):
        (Path(self.tmp) / "settings.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.c.get("/api/settings").json()["jc_budget"], "3000")
        (Path(self.tmp) / "settings.json").unlink()


class Backups(Isolated):
    def _record(self):
        r = self.c.post("/api/ledger/settle", json=USER_EXAMPLE)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_automatic_daily_and_manual_backup_and_download(self):
        self._record()
        names = [b["name"] for b in self.c.get("/api/backups").json()]
        self.assertTrue(any(n.endswith("-daily.sqlite") for n in names), names)
        made = self.c.post("/api/backups").json()["name"]
        r = self.c.get(f"/api/backups/{made}")
        self.assertEqual(r.status_code, 200)
        p = Path(self.tmp) / "dl.sqlite"
        p.write_bytes(r.content)
        with sqlite3.connect(p) as con:  # a real, readable ledger copy
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 1)

    def test_delete_is_preceded_by_backup(self):
        rid = self._record()["id"]
        self.assertEqual(self.c.delete(f"/api/ledger/{rid}").status_code, 200)
        self.assertTrue(any(b["name"].endswith("-before-delete.sqlite") for b in self.c.get("/api/backups").json()))

    def test_backup_names_cannot_escape_folder(self):
        for name in ("..%2Forion.sqlite", "..%5C..%5Csettings.json", "orion.sqlite", "x.sqlite"):
            with self.subTest(name=name):
                r = self.c.get(f"/api/backups/{name}")
                self.assertFalse(r.content.startswith(b"SQLite format 3"))
                self.assertNotIn(b"crown_budget", r.content)
                self.assertTrue(r.status_code == 404 or b'<div id="root">' in r.content, r.status_code)
        from orion.api import storage
        for name in ("../orion.sqlite", "..\\settings.json", "orion.sqlite", "orion-x.sqlite/../../a"):
            self.assertIsNone(storage.backup_file(name))

    def test_csv_export(self):
        self._record()
        r = self.c.get("/api/ledger.csv")
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("710.18", r.text)

    def test_legacy_m2_ledger_migrated_once(self):
        from orion.api import storage
        legacy = Path(self.tmp) / "legacy" / "orion.sqlite"
        legacy.parent.mkdir()
        con = sqlite3.connect(legacy)  # a real M2 ledger with one record (empty sources are not imported)
        con.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY, date TEXT, final_pnl TEXT)")
        con.execute("INSERT INTO ledger (date, final_pnl) VALUES ('2026-11-18', '1.00')")
        con.commit()
        con.close()
        home = Path(self.tmp) / "fresh-home"
        with mock.patch.object(storage, "LEGACY_DB", legacy), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(home)}, clear=False), \
                mock.patch.object(storage.sys, "platform", "win32"):
            os.environ.pop("ORION_HOME", None)
            try:
                self.assertTrue(storage.migrate_legacy_db())
                self.assertTrue((home / "ORION" / "orion.sqlite").exists())
                self.assertFalse(storage.migrate_legacy_db())  # never overwrites
            finally:
                os.environ["ORION_HOME"] = self.tmp


# ------------------------------------------------------------------ LAN security
class LanSecurity(Isolated):
    """Requests from a phone's IP, driven through httpx's ASGI transport (real client address)."""

    def run_remote(self, steps):
        import asyncio
        import httpx

        async def go():
            transport = httpx.ASGITransport(app=self.app, client=("192.168.1.50", 50123))
            async with httpx.AsyncClient(transport=transport, base_url="http://192.168.1.10:8000",
                                         follow_redirects=False) as phone:
                return [await step(phone) for step in steps]
        return asyncio.run(go())

    def test_local_only_mode_refuses_remote_clients(self):
        os.environ.pop("ORION_LAN_TOKEN", None)
        (r,) = self.run_remote([lambda p: p.get("/api/ledger")])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get("/api/health").status_code, 200)  # loopback still fine

    def test_lan_mode_requires_access_key(self):
        with mock.patch.dict(os.environ, {"ORION_LAN_TOKEN": "s3cret-token"}):
            no_key, wrong, ok, after, settle = self.run_remote([
                lambda p: p.get("/api/ledger"),
                lambda p: p.get("/?key=wrong"),
                lambda p: p.get("/?key=s3cret-token"),
                lambda p: p.get("/api/ledger"),            # same phone, cookie now set
                lambda p: p.post("/api/settle/preview", json=USER_EXAMPLE),
            ])
            self.assertEqual(no_key.status_code, 401)
            self.assertEqual(wrong.status_code, 401)
            self.assertEqual(ok.status_code, 303)
            self.assertNotIn("key=", ok.headers["location"])  # key removed from the URL
            self.assertIn("httponly", ok.headers["set-cookie"].lower())
            self.assertEqual(after.status_code, 200)
            self.assertEqual(settle.status_code, 200)
            (other,) = self.run_remote([lambda p: p.post("/api/ledger/settle", json=USER_EXAMPLE)])
            self.assertEqual(other.status_code, 401)  # a different device without the key


# ------------------------------------------------------------------ early settlement + user example
class EarlySettlement(Isolated):
    def test_user_example_710_18(self):
        r = self.c.post("/api/settle/preview", json=USER_EXAMPLE)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertTrue(j["early_settlement"])
        self.assertEqual(j["scenario"], "L|-")
        self.assertEqual(j["jc_total_stake"], "1088.00")
        self.assertEqual(j["jc_rebate"], "141.44")
        self.assertEqual(j["jc_actual_payment"], "946.56")
        self.assertEqual(j["jc_payout"], "0.00")
        self.assertEqual(j["crown_payout"], "3131.91")
        self.assertEqual(D(j["details"]["exact"]["crown_rebate"]), D("37.825"))  # before currency rounding
        self.assertEqual(j["crown_rebate"], "37.83")
        self.assertEqual(j["crown_hedge_count"], 1)
        self.assertEqual(D(j["details"]["exact"]["net"]), D("710.175"))
        self.assertEqual(j["final_pnl"], "710.18")
        self.assertEqual(j["details"]["leg_results"]["leg2"], "not required (leg 1 lost; leg 2 unsettled)")

    def test_user_example_recorded_as_settled(self):
        row = self.c.post("/api/ledger/settle", json=USER_EXAMPLE).json()
        self.assertEqual((row["entry_type"], row["final_pnl"], row["jc_rebate"], row["crown_rebate"]),
                         ("settled", "710.18", "141.44", "37.83"))

    def test_same_example_via_restage_leg1_lost(self):
        body = dict(REQ, legs=USER_EXAMPLE["legs"], jc_stake="1088", h1_stake="1513", leg1_result="L",
                    crown_against_leg1=dict(DC, value="2.07"))
        j = self.c.post("/api/restage", json=body).json()
        self.assertEqual([o["net"] for o in j["outcomes"]], ["710.18", "710.18"])

    def test_leg1_win_cannot_be_finalised_early(self):
        body = dict(USER_EXAMPLE, leg1_result="W")
        r = self.c.post("/api/ledger/settle", json=body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("awaiting leg 2", r.json()["detail"])

    def test_leg2_dependent_bet_blocks_early_settlement(self):
        bets = USER_EXAMPLE["crown_bets"] + [{"kind": "against_leg2", "stake": "500", "odds": dict(DC2, value="1.90")}]
        r = self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, crown_bets=bets))
        self.assertEqual(r.status_code, 422)
        self.assertIn("depends on leg 2", r.json()["detail"])

    def test_no_second_hedge_after_leg1_loss(self):
        bets = USER_EXAMPLE["crown_bets"] + [{"kind": "against_leg2", "stake": "500", "odds": dict(DC2, value="1.90"),
                                              "placed_after_leg1": True}]
        r = self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, crown_bets=bets))
        self.assertEqual(r.status_code, 422)

    def test_early_equals_both_full_settlements(self):
        early = self.c.post("/api/settle/preview", json=USER_EXAMPLE).json()
        for r2 in ("W", "L"):
            full = self.c.post("/api/settle/preview", json=dict(USER_EXAMPLE, leg2_result=r2)).json()
            self.assertFalse(full["early_settlement"])
            for k in ("final_pnl", "jc_rebate", "crown_rebate", "crown_payout", "jc_payout"):
                self.assertEqual(full[k], early[k])

    def test_rebates_counted_once(self):
        j = self.c.post("/api/settle/preview", json=USER_EXAMPLE).json()
        net = -D(j["jc_total_stake"]) - D(j["crown_total_stake"]) + D(j["crown_payout"]) + D(j["jc_payout"]) \
            + D(j["details"]["exact"]["crown_rebate"]) + D(j["jc_rebate"])
        self.assertEqual(net, D(j["details"]["exact"]["net"]))

    def test_unconfirmed_early_settlement_rejected(self):
        r = self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, confirm_actual=False))
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
