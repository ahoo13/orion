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


def ledger_row_count(path: Path) -> int | None:
    """Rows in a ledger file opened READ-ONLY; 0 if it has no ledger table; None if unreadable."""
    try:
        con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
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
    """Consistent snapshot of a (possibly in-use) SQLite file via the online backup API.
    The source is opened read-only and never modified; the copy is integrity-checked and
    moved into place atomically."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix="import-", suffix=".sqlite")
    os.close(fd)
    try:
        s = sqlite3.connect(f"file:{Path(source).as_posix()}?mode=ro", uri=True)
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


def import_m2_ledger(source: Path, dest: Path | None = None, recover_empty: bool = False) -> dict:
    """Bring an M2 ledger (inside an old checkout) into the durable data folder.

    * never modifies the source;
    * never touches a destination that already has records;
    * an existing EMPTY destination (e.g. created by a V1.0 RC1 first launch) is replaced
      only when ``recover_empty`` is set, after the empty file itself is backed up.
    """
    source = Path(source)
    dest = Path(dest) if dest else db_path()
    if not source.exists():
        return {"status": "no-source", "message": f"No M2 ledger at {source}."}
    if dest.exists() and source.resolve() == dest.resolve():
        return {"status": "same-file", "message": "Source and destination are the same file."}
    n_src = ledger_row_count(source)
    if n_src is None:
        return {"status": "source-unreadable", "message": f"Cannot read {source}; nothing changed."}
    if n_src == 0:
        return {"status": "source-empty", "message": "The M2 ledger has no records; nothing to import."}
    if not dest.exists():
        snapshot_copy(source, dest)
        return {"status": "migrated", "rows": n_src, "message": f"Imported {n_src} M2 record(s) into {dest}."}
    n_dest = ledger_row_count(dest)
    if n_dest is None:
        return {"status": "dest-unreadable", "message": f"Cannot read {dest}; nothing changed."}
    if n_dest > 0:
        return {"status": "dest-populated", "rows": n_dest,
                "message": f"{dest} already has {n_dest} record(s); it was left unchanged."}
    if not recover_empty:
        return {"status": "dest-empty-needs-recovery", "rows": n_src,
                "message": (f"An EMPTY ledger already exists at {dest}, and the M2 ledger at {source} has "
                            f"{n_src} record(s). Nothing was changed. To import them run install.ps1 "
                            "-RecoverM2Ledger (or: python -m orion.migrate --source <path> --recover-empty).")}
    keep = backup_dir() / f"orion-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-before-recovery.sqlite"
    snapshot_copy(dest, keep)
    snapshot_copy(source, dest)
    return {"status": "recovered", "rows": n_src, "backup": keep.name,
            "message": f"Imported {n_src} M2 record(s); the previous empty ledger was saved as {keep.name}."}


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
