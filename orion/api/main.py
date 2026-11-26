"""ORION FastAPI app. Serves the API under /api and the built React app at /.

Start:  python -m uvicorn orion.api.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path, PureWindowsPath
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from orion import __version__

from . import ledger, service, storage, workstation
from .schemas import HedgeCheckRequest, LedgerIn, PlanRequest, RestageRequest, SettingsIn, SettleRequest

STARTUP_WARNINGS: list[str] = []
log = logging.getLogger("orion")


@asynccontextmanager
async def _lifespan(_app):
    """Start even if the automatic backup (or the optional M2 import) fails: the ledger stays
    readable and the problem is shown in the app instead of preventing it from opening."""
    STARTUP_WARNINGS.clear()
    for step, fn in (("M2 ledger import", storage.migrate_legacy_db), ("automatic backup", storage.daily_backup)):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            log.warning("%s failed at startup: %s", step, e)
            STARTUP_WARNINGS.append(f"{step} failed at startup: {e}")
    yield


app = FastAPI(title="ORION", version=__version__, lifespan=_lifespan)
DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}  # "testclient" = Starlette's in-process client
LAN_COOKIE = "orion_key"


@app.middleware("http")
async def lan_guard(request: Request, call_next):
    """Local-only by default. In LAN mode (ORION_LAN_TOKEN set by the launcher) every
    non-loopback client must present the access key once (link shown on the PC), which is
    then kept in an HttpOnly cookie. Without LAN mode, non-loopback clients are refused."""
    host = request.client.host if request.client else ""
    if host in LOOPBACK:
        return await call_next(request)
    token = os.environ.get("ORION_LAN_TOKEN", "")
    if not token:
        return PlainTextResponse("ORION is in local-only mode. Start it with ORION-LAN to allow phones.", 403)
    key = request.query_params.get("key", "")
    if key and hmac.compare_digest(key, token):
        resp = RedirectResponse(url=request.url.path, status_code=303)
        resp.set_cookie(LAN_COOKIE, token, httponly=True, samesite="strict", max_age=30 * 24 * 3600)
        return resp
    if hmac.compare_digest(request.cookies.get(LAN_COOKIE, ""), token):
        return await call_next(request)
    return PlainTextResponse("ORION: access key required. Open the phone link shown in the ORION window on the PC.", 401)


@app.exception_handler(service.InputError)
async def _input_error(_, exc: service.InputError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/api/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/api/defaults")
def defaults():
    return SettingsIn().model_dump()


@app.get("/api/settings")
def get_settings():
    """Saved settings (durable data folder) or the defaults."""
    saved = storage.load_settings()
    if saved is not None:
        try:
            return SettingsIn(**saved).model_dump()
        except Exception:  # noqa: BLE001  corrupt/old file -> defaults
            pass
    return SettingsIn().model_dump()


@app.put("/api/settings")
def put_settings(st: SettingsIn):
    service.validate_settings(st)  # same validation as calculations (422 on bad values)
    storage.save_settings(st.model_dump())
    return st.model_dump()


@app.get("/api/system")
def system():
    return {"version": __version__, "data_dir": str(storage.data_dir()), "ledger": str(storage.db_path()),
            "settings": str(storage.settings_path()), "backups": str(storage.backup_dir()),
            "lan_mode": bool(os.environ.get("ORION_LAN_TOKEN")), "warnings": list(STARTUP_WARNINGS)}


@app.get("/api/backups")
def backups_list():
    return storage.list_backups()


@app.post("/api/backups")
def backups_create():
    p = storage.create_backup("manual")
    if p is None:
        raise HTTPException(status_code=404, detail="no ledger yet")
    return {"name": p.name}


@app.get("/api/backups/{name}")
def backups_download(name: str):
    p = storage.backup_file(name)
    if p is None:
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(p, media_type="application/octet-stream", filename=p.name)


@app.post("/api/plan")
def plan(req: PlanRequest):
    return service.plan_all(req)


# ---------------------------------------------------------------- JC scanner + hedge workstation
@app.get("/api/jc/{sport}")
def jc_fixtures(sport: str, refresh: bool = False):
    """Live JC fixtures/odds from the public sporttery.cn API (cached, never fabricated)."""
    from orion.sources.jc import FEED
    if sport not in ("football", "basketball"):
        raise HTTPException(status_code=404, detail="sport must be football or basketball")
    return FEED.get(sport, refresh=refresh)


@app.get("/api/workstation/settings")
def ws_get_settings():
    saved = storage.load_named("workstation")
    if saved is not None:
        try:
            return workstation.WsSettings(**saved).model_dump()
        except Exception:  # noqa: BLE001 - corrupt/old file -> defaults
            pass
    return workstation.WsSettings().model_dump()


@app.put("/api/workstation/settings")
def ws_put_settings(st: workstation.WsSettings):
    try:
        workstation.books_for(st, "football", "single")
        workstation.books_for(st, "basketball", "parlay")
        workstation.rank(workstation.RankRequest(legs=[], settings=st))
    except workstation.WsError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    storage.save_named("workstation", st.model_dump())
    return st.model_dump()


@app.post("/api/workstation/check-leg")
def ws_check_leg(leg: workstation.WsLeg, max_age_min: int = 10):
    from datetime import datetime, timezone
    c = workstation.leg_check(leg, datetime.now(timezone.utc), max_age_min)
    return {k: (str(v) if k in ("jc_odds", "crown_odds") and v is not None else v) for k, v in c.items()}


@app.post("/api/workstation/rank")
def ws_rank(req: workstation.RankRequest):
    try:
        return workstation.rank(req)
    except workstation.WsError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.post("/api/hedge/check")
def hedge_check(req: HedgeCheckRequest):
    """Live validation for the UI: exact winning outcome sets of a JC leg and a Crown quote."""
    return service.hedge_check(req.leg, req.quote, "Crown hedge", req.mode).to_dict()


@app.post("/api/restage")
def restage(req: RestageRequest):
    return service.restage(req)


@app.post("/api/ocr")
async def ocr(image: UploadFile = File(...)):
    """Screenshot -> CANDIDATE values only. Nothing is calculated or saved here; the user must
    check, assign and confirm each value (calculations reject unconfirmed OCR values)."""
    from orion.ocr import engine, parse
    data = await image.read(engine.MAX_BYTES + 1)
    try:
        lines = await run_in_threadpool(engine.recognise, data)
    except engine.OcrUnavailable as e:
        raise HTTPException(status_code=501, detail=str(e)) from e
    except engine.BadImage as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    cands = parse.extract(lines)
    return {
        "engine": "RapidOCR (local, offline)",
        "lines": [{"text": l.text, "box": l.box, "score": round(l.score, 3)} for l in lines],
        "candidates": [c.to_dict() for c in cands],
        "warnings": ["Values are CANDIDATES read by OCR. Check every value against the screenshot before use.",
                     "Quarter and whole handicap lines and over/under lines cannot be used as binary hedges."],
    }


@app.post("/api/settle/preview")
def settle_preview(req: SettleRequest):
    """Compute an actual settlement WITHOUT saving it (nothing is recorded)."""
    return service.settle(req, require_confirmation=False)


@app.post("/api/ledger/settle")
def ledger_settle(req: SettleRequest):
    """Record an ACTUAL settled transaction; all money recomputed server-side."""
    record = service.settle(req)
    try:
        return ledger.add_settled(record, req.submission_id)
    except ledger.DuplicateConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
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
    try:
        deleted = ledger.delete(rid)
    except ledger.BackupFailed as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    if not deleted:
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
    if "\x00" in path or "\\" in path or PureWindowsPath(path).drive:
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
