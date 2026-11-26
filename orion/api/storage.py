"""Durable, user-owned local storage: data folder, saved settings and SQLite backups.

Default data folder (no admin rights needed, survives app updates and session cleanup):
  Windows: %LOCALAPPDATA%\\ORION          other OS: ~/.local/share/orion
Overrides: ORION_HOME (folder) or ORION_DB (ledger file; its folder becomes the data folder).
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

KEEP_BACKUPS = 30
LEGACY_DB = Path(__file__).resolve().parents[2] / "data" / "orion.sqlite"  # M2 location (inside checkout)


def data_dir() -> Path:
    if os.environ.get("ORION_HOME"):
        d = Path(os.environ["ORION_HOME"])
    elif os.environ.get("ORION_DB"):
        d = Path(os.environ["ORION_DB"]).parent
    elif sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        d = Path(os.environ["LOCALAPPDATA"]) / "ORION"
    else:
        d = Path.home() / ".local" / "share" / "orion"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    p = Path(os.environ["ORION_DB"]) if os.environ.get("ORION_DB") else data_dir() / "orion.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def settings_path() -> Path:
    return data_dir() / "settings.json"


def backup_dir() -> Path:
    d = data_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


BUSY_TIMEOUT = 30.0  # seconds an app write waits for a ledger maintenance transaction to finish


def ro_uri(path: Path) -> str:
    """Escaped, READ-ONLY SQLite file URI. Path.as_uri() percent-encodes '#', '?', '%' and spaces,
    so a folder such as 'a#b' can never be truncated into another file name."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def ensure_schema(con: sqlite3.Connection) -> None:
    """Current ledger schema (shared by the app and maintenance so both write the same layout)."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, description TEXT, jc_total_stake TEXT, jc_rebate TEXT,
            jc_actual_payment TEXT, crown_hedge_count INTEGER, crown_total_stake TEXT,
            crown_rebate TEXT, final_pnl TEXT, note TEXT,
            created_at TEXT DEFAULT (datetime('now')))"""
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(ledger)")}
    if "entry_type" not in cols:  # M2.0 databases
        con.execute("ALTER TABLE ledger ADD COLUMN entry_type TEXT DEFAULT 'manual'")
    if "details" not in cols:
        con.execute("ALTER TABLE ledger ADD COLUMN details TEXT DEFAULT ''")
    if "submission_id" not in cols:  # idempotent settlement submissions (V1.0 RC2)
        con.execute("ALTER TABLE ledger ADD COLUMN submission_id TEXT")
        con.execute("ALTER TABLE ledger ADD COLUMN submission_hash TEXT")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ledger_submission ON ledger(submission_id) "
                "WHERE submission_id IS NOT NULL")


def ledger_row_count(path: Path) -> int | None:
    """Rows in a ledger file opened READ-ONLY; 0 if it has no ledger table; None if unreadable."""
    if not Path(path).is_file():
        return None
    try:
        con = sqlite3.connect(ro_uri(path), uri=True)
    except sqlite3.Error:
        return None
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger'").fetchone()
        return int(con.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]) if has else 0
    except sqlite3.Error:
        return None
    finally:
        con.close()


def snapshot_copy(source: Path, dest: Path) -> None:
    """Consistent snapshot of a (possibly in-use) SQLite file via the online backup API into a
    NEW file. The source is opened read-only through an escaped URI and never modified; the copy
    is integrity-checked before it is moved into place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix="snapshot-", suffix=".sqlite")
    os.close(fd)
    try:
        s = sqlite3.connect(ro_uri(source), uri=True)
        d = sqlite3.connect(tmp)
        try:
            s.backup(d)
            if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("snapshot failed integrity check")
        finally:
            d.close()
            s.close()
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _after_empty_backup() -> None:
    """Test hook: called while the recovery transaction holds the ledger write lock."""


def import_m2_ledger(source: Path, dest: Path | None = None, recover_empty: bool = False) -> dict:
    """Bring an M2 ledger (inside an old checkout) into the durable data folder.

    * the source is only ever opened read-only (escaped URI) and never modified;
    * the destination is never replaced as a file. The check that it is empty, the backup of
      the empty ledger and the import all run inside ONE SQLite write transaction
      (BEGIN IMMEDIATE) on the destination. App writes and a concurrent recovery wait for
      that lock (busy timeout), so a settlement can neither be lost nor slip in between
      the check and the import: it commits before (-> the ledger is not empty, recovery
      refuses) or after (-> it is appended after the imported records);
    * a destination that already has records is never touched;
    * an existing EMPTY destination (e.g. created by a V1.0 RC1 first launch) is imported
      into only when ``recover_empty`` is set, after the empty ledger is backed up.
    """
    source = Path(source)
    dest = Path(dest) if dest else db_path()
    if not source.is_file():
        return {"status": "no-source", "message": f"No M2 ledger at {source}."}
    if dest.exists() and source.resolve() == dest.resolve():
        return {"status": "same-file", "message": "Source and destination are the same file."}
    n_src = ledger_row_count(source)
    if n_src is None:
        return {"status": "source-unreadable", "message": f"Cannot read {source}; nothing changed."}
    if n_src == 0:
        return {"status": "source-empty", "message": "The M2 ledger has no records; nothing to import."}
    if dest.exists() and ledger_row_count(dest) is None:
        return {"status": "dest-unreadable", "message": f"Cannot read {dest}; nothing changed."}

    existed = dest.exists()
    dest.parent.mkdir(parents=True, exist_ok=True)
    # URI mode is required so that ATTACH honours the escaped read-only source URI
    con = sqlite3.connect(dest.resolve().as_uri(), timeout=BUSY_TIMEOUT, isolation_level=None, uri=True)
    try:
        con.execute("ATTACH DATABASE ? AS m2", (ro_uri(source),))
        con.execute("BEGIN IMMEDIATE")  # exclusive for writers until COMMIT/ROLLBACK
        try:
            ensure_schema(con)
            n_dest = con.execute("SELECT COUNT(*) FROM main.ledger").fetchone()[0]
            if n_dest > 0:
                con.execute("ROLLBACK")
                return {"status": "dest-populated", "rows": n_dest,
                        "message": f"{dest} already has {n_dest} record(s); it was left unchanged."}
            keep = None
            if existed:
                if not recover_empty:
                    con.execute("ROLLBACK")
                    return {"status": "dest-empty-needs-recovery", "rows": n_src,
                            "message": (f"An EMPTY ledger already exists at {dest}, and the M2 ledger at {source} "
                                        f"has {n_src} record(s). Nothing was changed. To import them run "
                                        "install.ps1 -RecoverM2Ledger (or: python -m orion.migrate --source <path> "
                                        "--recover-empty).")}
                # back up the (verified empty) ledger while we hold the write lock
                keep = backup_dir() / f"orion-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-before-recovery.sqlite"
                snapshot_copy(dest, keep)
                _after_empty_backup()
            dcols = [r[1] for r in con.execute("PRAGMA main.table_info(ledger)")]
            scols = {r[1] for r in con.execute("PRAGMA m2.table_info(ledger)")}
            cols = [c for c in dcols if c in scols]
            names = ", ".join(f'"{c}"' for c in cols)
            con.execute(f"INSERT INTO main.ledger ({names}) SELECT {names} FROM m2.ledger ORDER BY id")
            imported = con.execute("SELECT COUNT(*) FROM main.ledger").fetchone()[0]
            if imported != n_src:
                raise sqlite3.DatabaseError(f"imported {imported} of {n_src} records")
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    if keep is not None:
        return {"status": "recovered", "rows": n_src, "backup": keep.name,
                "message": f"Imported {n_src} M2 record(s); the previous empty ledger was saved as {keep.name}."}
    return {"status": "migrated", "rows": n_src, "message": f"Imported {n_src} M2 record(s) into {dest}."}


def migrate_legacy_db() -> bool:
    """Startup fallback: import an M2 ledger from this checkout's data/ folder only when no
    durable ledger exists yet (the installer does this for the SOURCE checkout)."""
    if os.environ.get("ORION_DB") or os.environ.get("ORION_HOME"):
        return False
    if db_path().exists():
        return False
    return import_m2_ledger(LEGACY_DB)["status"] == "migrated"


# ------------------------------------------------------------------ settings

def load_settings() -> dict | None:
    p = settings_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_settings(data: dict) -> None:
    p = settings_path()
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix="settings-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)  # atomic


def load_named(name: str) -> dict | None:
    """Load another settings document from the data folder (e.g. workstation.json)."""
    p = data_dir() / f"{name}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_named(name: str, data: dict) -> None:
    p = data_dir() / f"{name}.json"
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f"{name}-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


# ------------------------------------------------------------------ backups

def create_backup(reason: str = "manual") -> Path | None:
    """Consistent copy of the ledger via SQLite's online backup API."""
    src = db_path()
    if not src.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safe = "".join(ch for ch in reason if ch.isalnum() or ch in "-_")[:20] or "backup"
    dest = backup_dir() / f"orion-{stamp}-{safe}.sqlite"
    s = sqlite3.connect(src)
    d = sqlite3.connect(dest)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    prune_backups()
    return dest


def daily_backup() -> Path | None:
    """Automatic backup: at most one per calendar day (plus explicit/pre-delete ones)."""
    today = datetime.now().strftime("%Y%m%d")
    if any(backup_dir().glob(f"orion-{today}-*-daily.sqlite")):
        return None
    return create_backup("daily")


def list_backups() -> list[dict]:
    out = []
    for p in sorted(backup_dir().glob("orion-*.sqlite"), reverse=True):
        st = p.stat()
        out.append({"name": p.name, "bytes": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return out


def prune_backups(keep: int = KEEP_BACKUPS) -> None:
    files = sorted(backup_dir().glob("orion-*.sqlite"), reverse=True)
    for p in files[keep:]:
        try:
            p.unlink()
        except OSError:
            pass


def backup_file(name: str) -> Path | None:
    """Return a backup file by bare name (no path components) or None."""
    if not name or Path(name).name != name or not name.startswith("orion-") or not name.endswith(".sqlite"):
        return None
    p = backup_dir() / name
    return p if p.is_file() else None
