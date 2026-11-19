"""ORION FastAPI app. Serves the API under /api and the built React app at /.

Start:  python -m uvicorn orion.api.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from orion import __version__

from . import ledger, service
from .schemas import LedgerIn, PlanRequest, RestageRequest, SettingsIn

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


@app.get("/api/ledger")
def ledger_list():
    return ledger.all_rows()


@app.post("/api/ledger")
def ledger_add(entry: LedgerIn):
    try:
        return ledger.add(entry)
    except Exception as e:  # invalid decimal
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


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
else:
    @app.get("/")
    def no_ui():
        return JSONResponse({"detail": "Frontend not built. Run: cd web; npm install; npm run build"})
