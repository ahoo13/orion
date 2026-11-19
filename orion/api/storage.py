"""Durable, user-owned local storage: data folder, saved settings and SQLite backups.

Default data folder (no admin rights needed, survives app updates and session cleanup):
  Windows: %LOCALAPPDATA%\\ORION          other OS: ~/.local/share/orion
Overrides: ORION_HOME (folder) or ORION_DB (ledger file; its folder becomes the data folder).
"""
from __future__ import annotations

import json
import os
import shutil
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


def migrate_legacy_db() -> bool:
    """Copy an M2 ledger from <checkout>/data into the durable folder once (never overwrites)."""
    target = db_path()
    if os.environ.get("ORION_DB") or os.environ.get("ORION_HOME"):
        return False
    if target.exists() or not LEGACY_DB.exists() or LEGACY_DB.resolve() == target.resolve():
        return False
    shutil.copy2(LEGACY_DB, target)
    return True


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
