"""Import an M2 ledger into the durable ORION data folder.

    python -m orion.migrate --source <checkout>/data/orion.sqlite [--recover-empty]

Safe by design: the source is only read; a destination with records is never changed; an
existing EMPTY destination is replaced only with --recover-empty (after it is backed up).
"""
from __future__ import annotations

import argparse
import json
import sys

OK = {"no-source", "source-empty", "migrated", "recovered", "dest-populated", "same-file",
      "dest-empty-needs-recovery"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orion.migrate")
    ap.add_argument("--source", required=True, help="path to the M2 data/orion.sqlite")
    ap.add_argument("--recover-empty", action="store_true",
                    help="replace an existing EMPTY ledger (e.g. created by V1.0 RC1) after backing it up")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    from orion.api import storage
    try:
        r = storage.import_m2_ledger(args.source, recover_empty=args.recover_empty)
    except Exception as e:  # noqa: BLE001
        r = {"status": "error", "message": f"Import failed, nothing changed: {e}"}
    print(json.dumps(r, ensure_ascii=False) if args.json else f"[{r['status']}] {r['message']}")
    return 0 if r["status"] in OK else 1


if __name__ == "__main__":
    sys.exit(main())
