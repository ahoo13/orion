"""ORION FastAPI app. Serves the API under /api and the built React app at /.

Start:  python -m uvicorn orion.api.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from orion import __version__

from . import ledger, service
from .schemas import LedgerIn, PlanRequest, RestageRequest, SettingsIn, SettleRequest

app = FastAPI(title="ORION", version=__version__)
DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


@app.exception_handler(service.InputError)
async def _input_error(_, exc: service.InputError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/api/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/api/defaults")
def defaults():
    return SettingsIn().model_dump()


@app.post("/api/plan")
def plan(req: PlanRequest):
    return service.plan_all(req)


@app.post("/api/restage")
def restage(req: RestageRequest):
    return service.restage(req)


@app.post("/api/ocr")
def ocr():
    # M3: plug an orion.ocr.OddsRecogniser here. Results are returned as OddsIn with
    # source="ocr" and must be confirmed by the user before /api/plan.
    raise HTTPException(status_code=501, detail="Screenshot OCR arrives in M3. Enter odds manually.")


@app.post("/api/settle/preview")
def settle_preview(req: SettleRequest):
    """Compute an actual settlement WITHOUT saving it (nothing is recorded)."""
    return service.settle(req, require_confirmation=False)


@app.post("/api/ledger/settle")
def ledger_settle(req: SettleRequest):
    """Record an ACTUAL settled transaction; all money recomputed server-side."""
    record = service.settle(req)
    try:
        return ledger.add_settled(record)
    except ledger.LedgerError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.get("/api/ledger")
def ledger_list():
    return ledger.all_rows()


@app.post("/api/ledger")
def ledger_add(entry: LedgerIn):
    """Manual entry (marked entry_type='manual')."""
    try:
        return ledger.add(entry)
    except ledger.LedgerError as e:
        raise HTTPException(status_code=422, detail=f"invalid ledger entry: {e}") from e


@app.delete("/api/ledger/{rid}")
def ledger_delete(rid: int):
    if not ledger.delete(rid):
        raise HTTPException(status_code=404, detail="not found")
    return {"deleted": rid}


@app.get("/api/ledger.csv")
def ledger_csv():
    return Response(
        content="﻿" + ledger.to_csv(),  # BOM so Excel opens Chinese text correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=orion-ledger.csv"},
    )


def dist_file(root: Path, path: str) -> Optional[Path]:
    """Map a request path to a file INSIDE the frontend build directory.

    Returns the file, None when it does not exist (SPA fallback), and raises 404 for any
    path that resolves outside ``root`` (encoded ``..``, backslashes, absolute or drive
    paths, symlinks, NUL bytes). Only files under the build directory are ever served.
    """
    root = root.resolve()
    if "\x00" in path:
        raise HTTPException(status_code=404, detail="not found")
    try:
        target = (root / path).resolve()
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(status_code=404, detail="not found") from None
    if target != root and not target.is_relative_to(root):
        raise HTTPException(status_code=404, detail="not found")
    return target if target.is_file() else None


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = dist_file(DIST, path) if path else None
        if f is not None:
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
else:
    @app.get("/")
    def no_ui():
        return JSONResponse({"detail": "Frontend not built. Run: cd web; npm install; npm run build"})
