"""Daily transaction ledger (SQLite, stored locally). Money stored as TEXT decimals."""
from __future__ import annotations

import csv
import io
import os
import sqlite3
from pathlib import Path

from orion.engine.money import D

from .schemas import LedgerIn

FIELDS = ["id", "date", "description", "jc_total_stake", "jc_rebate", "jc_actual_payment",
          "crown_hedge_count", "crown_total_stake", "crown_rebate", "final_pnl", "note", "created_at"]
MONEY = ["jc_total_stake", "jc_rebate", "jc_actual_payment", "crown_total_stake", "crown_rebate", "final_pnl"]


def db_path() -> Path:
    p = Path(os.environ.get("ORION_DB", Path(__file__).resolve().parents[2] / "data" / "orion.sqlite"))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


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
    return c


def add(entry: LedgerIn) -> dict:
    data = entry.model_dump()
    for k in MONEY:
        data[k] = str(D(str(data[k]).strip()))  # validate exact decimal
    with _conn() as c:
        cur = c.execute(
            f"INSERT INTO ledger ({', '.join(FIELDS[1:-1])}) VALUES ({', '.join('?' * (len(FIELDS) - 2))})",
            [data[k] for k in FIELDS[1:-1]],
        )
        rid = cur.lastrowid
    return get(rid)


def get(rid: int) -> dict:
    with _conn() as c:
        row = c.execute("SELECT * FROM ledger WHERE id = ?", (rid,)).fetchone()
    return dict(row) if row else {}


def all_rows() -> list[dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM ledger ORDER BY date DESC, id DESC")]


def delete(rid: int) -> bool:
    with _conn() as c:
        return c.execute("DELETE FROM ledger WHERE id = ?", (rid,)).rowcount > 0


def to_csv() -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS)
    w.writeheader()
    for r in all_rows():
        w.writerow(r)
    return buf.getvalue()
