"""PR #3 review fixes (RC2): M2 ledger migration/recovery, backup-failure handling,
idempotent settlement, launcher mode reporting."""
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from orion import launch
from orion.api import ledger, storage
from tests.test_v1_local_use import USER_EXAMPLE

LEDGER_DDL = ("CREATE TABLE ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, description TEXT, "
              "jc_total_stake TEXT, jc_rebate TEXT, jc_actual_payment TEXT, crown_hedge_count INTEGER, "
              "crown_total_stake TEXT, crown_rebate TEXT, final_pnl TEXT, note TEXT, created_at TEXT)")


def make_m2(path: Path, rows: int, wal: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute(LEDGER_DDL)
    for i in range(rows):
        con.execute("INSERT INTO ledger (date, description, final_pnl) VALUES ('2026-11-18', ?, '1.00')", (f"m2 #{i}",))
    con.commit()
    con.close()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._env = mock.patch.dict(os.environ, {"ORION_HOME": str(self.tmp / "home")})
        self._env.start()
        os.environ.pop("ORION_DB", None)
        os.environ.pop("ORION_LAN_TOKEN", None)

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------ 1. migration / recovery
class M2Migration(TempHome):
    def test_snapshot_into_new_folder_preserves_source(self):
        src = self.tmp / "checkout" / "data" / "orion.sqlite"
        make_m2(src, 3)
        before = digest(src)
        r = storage.import_m2_ledger(src)
        self.assertEqual((r["status"], r["rows"]), ("migrated", 3))
        self.assertEqual(storage.ledger_row_count(storage.db_path()), 3)
        self.assertEqual(digest(src), before)  # source untouched

    def test_snapshot_is_consistent_while_source_is_being_written(self):
        src = self.tmp / "checkout" / "data" / "orion.sqlite"
        make_m2(src, 2, wal=True)
        writer = sqlite3.connect(src)
        writer.execute("BEGIN")
        writer.execute("INSERT INTO ledger (date, description) VALUES ('2026-11-19', 'uncommitted')")
        try:
            r = storage.import_m2_ledger(src)
        finally:
            writer.rollback()
            writer.close()
        self.assertEqual(r["status"], "migrated")
        con = sqlite3.connect(storage.db_path())
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 2)  # committed rows only
        con.close()

    def test_populated_destination_never_overwritten(self):
        src = self.tmp / "m2.sqlite"
        make_m2(src, 5)
        make_m2(storage.db_path(), 1)
        before = digest(storage.db_path())
        r = storage.import_m2_ledger(src, recover_empty=True)  # even with recovery requested
        self.assertEqual(r["status"], "dest-populated")
        self.assertEqual(digest(storage.db_path()), before)

    def test_rc1_empty_destination_needs_explicit_recovery(self):
        src = self.tmp / "m2.sqlite"
        make_m2(src, 4)
        ledger.all_rows()  # RC1 first launch: creates an EMPTY ledger
        before = digest(storage.db_path())
        r = storage.import_m2_ledger(src)
        self.assertEqual(r["status"], "dest-empty-needs-recovery")
        self.assertIn("-RecoverM2Ledger", r["message"])
        self.assertEqual(digest(storage.db_path()), before)

        r = storage.import_m2_ledger(src, recover_empty=True)
        self.assertEqual((r["status"], r["rows"]), ("recovered", 4))
        self.assertEqual(storage.ledger_row_count(storage.db_path()), 4)
        kept = storage.backup_dir() / r["backup"]
        self.assertTrue(kept.exists())
        self.assertEqual(storage.ledger_row_count(kept), 0)  # the empty RC1 ledger was kept
        self.assertEqual(len(ledger.all_rows()), 4)           # and the app reads the recovered data

    def test_nothing_to_do_cases(self):
        self.assertEqual(storage.import_m2_ledger(self.tmp / "missing.sqlite")["status"], "no-source")
        empty = self.tmp / "empty.sqlite"
        make_m2(empty, 0)
        self.assertEqual(storage.import_m2_ledger(empty)["status"], "source-empty")
        junk = self.tmp / "junk.sqlite"
        junk.write_bytes(b"not a database at all" * 100)
        self.assertEqual(storage.import_m2_ledger(junk)["status"], "source-unreadable")
        self.assertFalse(storage.db_path().exists())

    def test_cli(self):
        from orion import migrate
        src = self.tmp / "m2.sqlite"
        make_m2(src, 2)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(migrate.main(["--source", str(src), "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "migrated")
        junk = self.tmp / "junk.sqlite"
        junk.write_bytes(b"x" * 1000)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(migrate.main(["--source", str(junk)]), 1)

    def test_installer_runs_migration_before_shortcuts(self):
        ps = (Path(__file__).resolve().parents[1] / "install.ps1").read_text(encoding="utf-8")
        self.assertLess(ps.index("orion.migrate"), ps.index("CreateShortcut"))
        self.assertIn("--recover-empty", ps)
        self.assertIn("RecoverM2Ledger", ps)


# ------------------------------------------------------------------ 2. backups + idempotency
class BackupFailures(TempHome):
    def setUp(self):
        super().setUp()
        from orion.api.main import app
        self.app = app
        self.c = TestClient(app)

    def test_record_saved_when_backup_fails_after_commit(self):
        with mock.patch.object(storage, "daily_backup", side_effect=OSError("disk full")):
            r = self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, submission_id="sub-backup-0001"))
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["final_pnl"], "710.18")
        self.assertIn("backup failed", j["backup_warning"])
        self.assertFalse(j["duplicate"])
        self.assertEqual(len(ledger.all_rows()), 1)

    def test_retry_with_same_submission_id_never_duplicates(self):
        body = dict(USER_EXAMPLE, submission_id="sub-retry-000001")
        with mock.patch.object(storage, "daily_backup", side_effect=OSError("disk full")):
            first = self.c.post("/api/ledger/settle", json=body).json()
        second = self.c.post("/api/ledger/settle", json=body).json()   # client retried
        third = self.c.post("/api/ledger/settle", json=body).json()
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["id"], third["id"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(ledger.all_rows()), 1)

    def test_same_submission_id_with_different_content_rejected(self):
        self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, submission_id="sub-conflict-01"))
        changed = dict(USER_EXAMPLE, submission_id="sub-conflict-01", jc_stake="1090")
        r = self.c.post("/api/ledger/settle", json=changed)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(ledger.all_rows()), 1)

    def test_different_submissions_are_both_recorded(self):
        self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, submission_id="sub-a-00000001"))
        self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, submission_id="sub-b-00000002"))
        self.assertEqual(len(ledger.all_rows()), 2)

    def test_bad_submission_id_rejected(self):
        r = self.c.post("/api/ledger/settle", json=dict(USER_EXAMPLE, submission_id="../../x"))
        self.assertEqual(r.status_code, 422)

    def test_app_starts_and_ledger_readable_when_startup_backup_fails(self):
        ledger.add_settled({"date": "2026-11-19", "jc_total_stake": "2", "jc_rebate": "0", "jc_actual_payment": "2",
                            "crown_total_stake": "0", "crown_rebate": "0", "final_pnl": "-2", "crown_hedge_count": 0})
        with mock.patch.object(storage, "daily_backup", side_effect=PermissionError("backups folder locked")):
            with TestClient(self.app) as c:  # runs the lifespan (startup)
                self.assertEqual(c.get("/api/ledger").status_code, 200)
                self.assertEqual(len(c.get("/api/ledger").json()), 1)
                warnings = c.get("/api/system").json()["warnings"]
        self.assertTrue(any("automatic backup failed" in w for w in warnings), warnings)

    def test_delete_blocked_when_safety_backup_fails(self):
        rid = self.c.post("/api/ledger/settle", json=USER_EXAMPLE).json()["id"]
        for failure in (mock.patch.object(storage, "create_backup", side_effect=OSError("no space")),
                        mock.patch.object(storage, "create_backup", return_value=None)):
            with failure:
                r = self.c.delete(f"/api/ledger/{rid}")
            self.assertEqual(r.status_code, 503)
            self.assertIn("nothing was deleted", r.json()["detail"])
            self.assertTrue(ledger.get(rid))
        self.assertEqual(self.c.delete(f"/api/ledger/{rid}").status_code, 200)


# ------------------------------------------------------------------ 4. launcher modes
class LauncherModes(unittest.TestCase):
    def test_messages_report_the_actual_running_mode(self):
        msg, ok = launch.already_running_message({"lan_mode": False}, want_lan=True, port=8000)
        self.assertTrue(ok)
        self.assertIn("LOCAL-ONLY", msg)
        self.assertIn("NOT active", msg)
        self.assertIn("close the existing ORION window", msg)
        self.assertIn("ORION (phone access)", msg)
        self.assertNotIn("?key=", msg)

        msg, _ = launch.already_running_message({"lan_mode": True}, want_lan=False, port=8000)
        self.assertIn("PHONE-ACCESS", msg)
        self.assertIn("To switch to local-only", msg)

        msg, _ = launch.already_running_message({"lan_mode": True}, want_lan=True, port=8000)
        self.assertIn("already running in PHONE-ACCESS", msg)
        self.assertNotIn("?key=", msg)  # the key is only ever shown by the instance that owns it

        msg, ok = launch.already_running_message(None, want_lan=False, port=8000)
        self.assertFalse(ok)
        self.assertIn("not ORION", msg)
        self.assertIn("--port 8001", msg)

    def test_phone_link_only_when_server_confirms_lan(self):
        with mock.patch.object(launch, "running_info", return_value={"lan_mode": False}):
            self.assertIn("NOT active", launch.confirm_started(8000, True, "tok", attempts=1))
        with mock.patch.object(launch, "running_info", return_value={"lan_mode": True}), \
                mock.patch.object(launch, "lan_ip", return_value="192.168.1.9"):
            line = launch.confirm_started(8000, True, "tok", attempts=1)
            self.assertIn("http://192.168.1.9:8000/?key=tok", line)
        with mock.patch.object(launch, "running_info", return_value={"lan_mode": False}):
            line = launch.confirm_started(8000, False, None, attempts=1)
            self.assertIn("local-only", line)
            self.assertNotIn("Phone (same", line)
        with mock.patch.object(launch, "running_info", return_value=None), mock.patch.object(launch.time, "sleep"):
            self.assertIn("did not respond", launch.confirm_started(8000, True, "tok", attempts=2))

    def test_main_with_busy_port_reports_and_does_not_start(self):
        for info, want_lan, code, expect in (
            ({"lan_mode": False}, True, launch.ALREADY_RUNNING, "phone access is NOT active"),
            ({"lan_mode": True}, False, launch.ALREADY_RUNNING, "PHONE-ACCESS"),
            (None, False, launch.PORT_BUSY, "not ORION"),
        ):
            with self.subTest(info=info, want_lan=want_lan):
                out = io.StringIO()
                with mock.patch.object(launch, "port_free", return_value=False), \
                        mock.patch.object(launch, "running_info", return_value=info), \
                        mock.patch.object(launch.webbrowser, "open"), \
                        mock.patch.dict(os.environ, {}, clear=False), redirect_stdout(out):
                    rc = launch.main(["--no-browser"] + (["--lan"] if want_lan else []))
                    self.assertNotIn("ORION_LAN_TOKEN", os.environ)  # never switched on by a refused start
                self.assertEqual(rc, code)
                self.assertIn(expect, out.getvalue())
                self.assertNotIn("?key=", out.getvalue())

    def test_running_info_reads_mode_from_server(self):
        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch.object(launch.urllib.request, "urlopen", return_value=Resp(b'{"lan_mode": true, "version": "x"}')):
            self.assertEqual(launch.running_info(8000)["lan_mode"], True)
        with mock.patch.object(launch.urllib.request, "urlopen", return_value=Resp(b"<html>other app</html>")):
            self.assertIsNone(launch.running_info(8000))
        with mock.patch.object(launch.urllib.request, "urlopen", side_effect=OSError("refused")):
            self.assertIsNone(launch.running_info(8000))


if __name__ == "__main__":
    unittest.main()
