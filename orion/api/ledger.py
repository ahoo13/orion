"""Daily transaction ledger (SQLite, stored locally). Money stored as TEXT decimals.

entry_type:
  settled - computed server-side from CONFIRMED actual bets and results (service.settle)
  manual  - typed by the user; validated (finite, non-negative stakes)
"""
from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from orion.engine.money import D

from . import storage
from .schemas import LedgerIn

FIELDS = ["id", "date", "entry_type", "description", "jc_total_stake", "jc_rebate", "jc_actual_payment",
          "crown_hedge_count", "crown_total_stake", "crown_rebate", "final_pnl", "note", "details", "created_at"]
INSERT_FIELDS = FIELDS[1:-1]
MONEY = ["jc_total_stake", "jc_rebate", "jc_actual_payment", "crown_total_stake", "crown_rebate", "final_pnl"]
NON_NEGATIVE = ["jc_total_stake", "jc_rebate", "jc_actual_payment", "crown_total_stake", "crown_rebate"]


class LedgerError(ValueError):
    pass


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


def _insert(data: dict) -> dict:
    with _db() as c:
        cur = c.execute(
            f"INSERT INTO ledger ({', '.join(INSERT_FIELDS)}) VALUES ({', '.join('?' * len(INSERT_FIELDS))})",
            [data.get(k, "") for k in INSERT_FIELDS],
        )
        rid = cur.lastrowid
    storage.daily_backup()
    return get(rid)


def add(entry: LedgerIn) -> dict:
    """Manual entry."""
    data = entry.model_dump()
    for k in MONEY:
        data[k] = _money(k, data[k])
    data["entry_type"] = "manual"
    data["details"] = ""
    return _insert(data)


def add_settled(record: dict) -> dict:
    """Record produced by service.settle (already canonical)."""
    data = {k: record.get(k, "") for k in INSERT_FIELDS}
    for k in MONEY:
        data[k] = _money(k, data[k])
    data["entry_type"] = "settled"
    data["details"] = json.dumps(record.get("details", {}), ensure_ascii=False)
    return _insert(data)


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
    storage.create_backup("before-delete")  # deletions are always recoverable
    with _db() as c:
        return c.execute("DELETE FROM ledger WHERE id = ?", (rid,)).rowcount > 0


def to_csv() -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
    w.writeheader()
    for r in all_rows():
        w.writerow(r)
    return buf.getvalue()
