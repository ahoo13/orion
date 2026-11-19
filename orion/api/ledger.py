"""Daily transaction ledger (SQLite, stored locally). Money stored as TEXT decimals.

entry_type:
  settled - computed server-side from CONFIRMED actual bets and results (service.settle)
  manual  - typed by the user; validated (finite, non-negative stakes)
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from orion.engine.money import D

from . import storage
from .schemas import LedgerIn

FIELDS = ["id", "date", "entry_type", "description", "jc_total_stake", "jc_rebate", "jc_actual_payment",
          "crown_hedge_count", "crown_total_stake", "crown_rebate", "final_pnl", "note", "details", "created_at"]
CSV_FIELDS = FIELDS
INSERT_FIELDS = FIELDS[1:-1]
MONEY = ["jc_total_stake", "jc_rebate", "jc_actual_payment", "crown_total_stake", "crown_rebate", "final_pnl"]
NON_NEGATIVE = ["jc_total_stake", "jc_rebate", "jc_actual_payment", "crown_total_stake", "crown_rebate"]


log = logging.getLogger("orion.ledger")


class LedgerError(ValueError):
    pass


class DuplicateConflict(LedgerError):
    """Same submission_id re-used for DIFFERENT content."""


class BackupFailed(RuntimeError):
    """A required safety backup could not be written (nothing was changed)."""


def db_path() -> Path:
    """Durable per-user location (see storage.py), not the app checkout."""
    return storage.db_path()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(db_path())
    c.row_factory = sqlite3.Row
    c.execute(
        """CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, description TEXT, jc_total_stake TEXT, jc_rebate TEXT,
            jc_actual_payment TEXT, crown_hedge_count INTEGER, crown_total_stake TEXT,
            crown_rebate TEXT, final_pnl TEXT, note TEXT,
            created_at TEXT DEFAULT (datetime('now')))"""
    )
    cols = {r[1] for r in c.execute("PRAGMA table_info(ledger)")}
    if "entry_type" not in cols:  # migrate M2.0 databases
        c.execute("ALTER TABLE ledger ADD COLUMN entry_type TEXT DEFAULT 'manual'")
    if "details" not in cols:
        c.execute("ALTER TABLE ledger ADD COLUMN details TEXT DEFAULT ''")
    if "submission_id" not in cols:  # idempotent settlement submissions (V1.0 RC2)
        c.execute("ALTER TABLE ledger ADD COLUMN submission_id TEXT")
        c.execute("ALTER TABLE ledger ADD COLUMN submission_hash TEXT")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ledger_submission ON ledger(submission_id) "
              "WHERE submission_id IS NOT NULL")
    return c


@contextmanager
def _db():
    """Commit on success and ALWAYS close (sqlite3's own context manager does not close)."""
    c = _conn()
    try:
        with c:
            yield c
    finally:
        c.close()


def _money(field: str, value) -> str:
    try:
        v = D(str(value).strip())
    except Exception as e:  # noqa: BLE001
        raise LedgerError(f"{field}: '{value}' is not a number") from e
    if not v.is_finite():
        raise LedgerError(f"{field}: must be a finite number")
    if field in NON_NEGATIVE and v < 0:
        raise LedgerError(f"{field}: must not be negative")
    return str(v)


def _content_hash(data: dict) -> str:
    keys = [k for k in INSERT_FIELDS if k not in ("submission_id", "submission_hash")]
    return hashlib.sha256(json.dumps([str(data.get(k, "")) for k in keys]).encode()).hexdigest()


def _insert(data: dict, submission_id: str | None = None) -> dict:
    """Insert one record. Returns the saved row plus:
      duplicate       True when this submission_id was already recorded (nothing new written)
      backup_warning  set when the record WAS saved but the automatic backup failed
    """
    digest = _content_hash(data)
    with _db() as c:
        if submission_id:
            row = c.execute("SELECT * FROM ledger WHERE submission_id = ?", (submission_id,)).fetchone()
            if row is not None:
                if row["submission_hash"] != digest:
                    raise DuplicateConflict("this submission was already recorded with different values")
                return dict(row, duplicate=True, backup_warning=None)
        fields = INSERT_FIELDS + ["submission_id", "submission_hash"]
        values = [data.get(k, "") for k in INSERT_FIELDS] + [submission_id, digest if submission_id else None]
        try:
            cur = c.execute(f"INSERT INTO ledger ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                            values)
        except sqlite3.IntegrityError:  # concurrent retry won the race: return the stored record
            row = c.execute("SELECT * FROM ledger WHERE submission_id = ?", (submission_id,)).fetchone()
            if row is None or row["submission_hash"] != digest:
                raise DuplicateConflict("this submission was already recorded with different values") from None
            return dict(row, duplicate=True, backup_warning=None)
        rid = cur.lastrowid
    # The record is committed. A failing automatic backup must not turn this into an error
    # (the client would retry and could write it twice) - report it instead.
    warning = None
    try:
        storage.daily_backup()
    except Exception as e:  # noqa: BLE001
        log.warning("automatic backup failed after saving record %s: %s", rid, e)
        warning = f"Record saved, but the automatic backup failed: {e}. Use 'Back up now' or check the data folder."
    return dict(get(rid), duplicate=False, backup_warning=warning)


def add(entry: LedgerIn) -> dict:
    """Manual entry."""
    data = entry.model_dump()
    for k in MONEY:
        data[k] = _money(k, data[k])
    data["entry_type"] = "manual"
    data["details"] = ""
    return _insert(data)


def add_settled(record: dict, submission_id: str | None = None) -> dict:
    """Record produced by service.settle (already canonical)."""
    data = {k: record.get(k, "") for k in INSERT_FIELDS}
    for k in MONEY:
        data[k] = _money(k, data[k])
    data["entry_type"] = "settled"
    data["details"] = json.dumps(record.get("details", {}), ensure_ascii=False)
    return _insert(data, submission_id)


def get(rid: int) -> dict:
    with _db() as c:
        row = c.execute("SELECT * FROM ledger WHERE id = ?", (rid,)).fetchone()
    return dict(row) if row else {}


def all_rows() -> list[dict]:
    with _db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM ledger ORDER BY date DESC, id DESC")]


def delete(rid: int) -> bool:
    if not get(rid):
        return False
    try:  # deletions are always recoverable: no backup -> no delete
        made = storage.create_backup("before-delete")
    except Exception as e:  # noqa: BLE001
        raise BackupFailed(f"Safety backup failed ({e}); nothing was deleted.") from e
    if made is None:
        raise BackupFailed("Safety backup failed; nothing was deleted.")
    with _db() as c:
        return c.execute("DELETE FROM ledger WHERE id = ?", (rid,)).rowcount > 0


def to_csv() -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
    w.writeheader()
    for r in all_rows():
        w.writerow(r)
    return buf.getvalue()
