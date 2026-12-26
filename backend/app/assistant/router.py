"""Endpoint ``/api/assistant/...`` untuk widget monyet hijau & halaman Pengaturan Automasi."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ..core.config import CONCURRENCY_OPTIONS, FINAL_DURATIONS, TRIP_MODES
from ..core.templates_config import all_templates, detect_template
from ..database import db
from ..services import batch_service
from .store import AUTO_PROJECT_NAME, DEFAULT_CONFIG, MAX_DAYS, ConfigError, missing_folders, store

router = APIRouter(prefix="/api/assistant", tags=["Model Builder Assistant"])


def _assistant(request: Request):
    return request.app.state.assistant


def _bad(e: Exception) -> HTTPException:
    return HTTPException(400, str(e))


@router.get("/status")
def status(request: Request):
    return _assistant(request).status()


@router.get("/config")
def get_config():
    return {"config": store.config(), "defaults": DEFAULT_CONFIG}


@router.put("/config")
def put_config(body: dict):
    cfg = dict(body.get("config") or body)
    cfg["enabled"] = store.config()["enabled"]  # aktif/tidur hanya lewat /activate & /sleep
    try:
        saved = store.save_config(cfg)
    except (ConfigError, ValueError, TypeError) as e:
        raise _bad(e)
    store.event("Pengaturan automasi disimpan.")
    return {"config": saved, "missing_folders": missing_folders(saved)}


@router.post("/activate")
def activate(request: Request):
    try:
        _assistant(request).activate()
    except ConfigError as e:
        raise _bad(e)
    return _assistant(request).status()


@router.post("/sleep")
def sleep(request: Request):
    _assistant(request).sleep()
    return _assistant(request).status()


@router.post("/run-now")
async def run_now(request: Request):
    a = _assistant(request)
    try:
        run = await a.run_now()
    except ConfigError as e:
        raise HTTPException(409, str(e))
    return {"run": {k: v for k, v in run.items() if k != "profile"}, "status": a.status()}


@router.post("/days/{data_date}/reset")
def reset_day(data_date: str, request: Request):
    _assistant(request).reset_day(data_date)
    return _assistant(request).status()


@router.get("/runs")
def runs():
    return {"runs": store.state()["runs"]}


@router.post("/reset-seen")
def reset_seen(request: Request):
    return {"cleared": _assistant(request).reset_seen()}


@router.get("/options")
async def options(request: Request):
    """Pilihan untuk halaman pengaturan: simpul DB, proyek, jenis simpul & model AI, batasan."""
    a = _assistant(request)
    locations, loc_error = [], None
    try:
        from ..downloader.livedb.repository import LiveStreamRepository
        await run_in_threadpool(a._ensure_db)
        locations = await run_in_threadpool(LiveStreamRepository(a.dl.livedb).locations)
    except Exception as e:  # noqa: BLE001 - halaman tetap dapat dibuka tanpa DB
        loc_error = str(e)
    names = {t["code"]: t["name"] for t in all_templates()}
    for loc in locations:  # jenis lokasi terdeteksi dari nama simpul (dipakai bila model = ikuti model aktif)
        loc["template_code"] = detect_template(loc.get("name"))
        loc["template_name"] = names.get(loc["template_code"])
    models = []
    for m in db.query("SELECT * FROM model_configurations WHERE kind='point_classifier' ORDER BY id DESC"):
        prm = m.get("params") or {}
        models.append({"id": m["id"], "name": Path(m["path"]).name if m.get("path") else m["name"],  # nama file JSON
                       "template_code": prm.get("template_code"), "template_name": names.get(prm.get("template_code")),
                       "enabled": bool(m["enabled"]), "accuracy": prm.get("video_accuracy"),
                       "exists": bool(m.get("path")) and Path(m["path"]).is_file()})
    models.sort(key=lambda m: m["name"].lower())
    templates = [{"code": c, "name": n} for c, n in names.items()]
    return {
        "locations": locations, "locations_error": loc_error,
        "db_state": a.dl.livedb.state,
        "projects": [{"id": p["id"], "name": p["name"], "template_code": p["template_code"]}
                     for p in batch_service.list_projects()],
        "auto_project_name": AUTO_PROJECT_NAME,
        "templates": templates, "models": models,
        "durations": list(FINAL_DURATIONS), "trip_modes": list(TRIP_MODES),
        "concurrency_options": list(CONCURRENCY_OPTIONS),
        "default_output_dir": str(Path(a.dl.settings.default_output_dir) / AUTO_PROJECT_NAME),
        "max_days": MAX_DAYS,
        "max_parallel": a.dl.settings.max_parallel,
    }


# ====================================================================== bantuan AI (Gemini)
def _ai_call(fn, *args, **kw):
    from . import ai
    try:
        return fn(*args, **kw)
    except ai.AiError as e:
        raise HTTPException(e.status, str(e))


@router.get("/ai/settings")
def ai_settings():
    from . import ai
    return ai.public_settings()


@router.put("/ai/settings")
def ai_save_settings(body: dict):
    from . import ai
    return _ai_call(ai.save_settings, body or {})


@router.get("/ai/models")
async def ai_models():
    """Model Gemini yang tersedia untuk API key ini (untuk menambah daftar model)."""
    from . import ai
    return {"models": await run_in_threadpool(_ai_call, ai.list_models)}


@router.post("/ai/test")
async def ai_test(body: dict | None = None):
    from . import ai
    return await run_in_threadpool(_ai_call, ai.test_connection, (body or {}).get("model"))


@router.post("/ai/folders")
async def ai_folders(body: dict, request: Request):
    """Saran folder unduhan / hasil Trimmer per (hari, simpul) dari instruksi bebas operator.
    Tidak menyimpan apa pun: hasil diisi ke tabel di halaman dan baru tersimpan saat operator menyimpan."""
    from . import ai
    names = {t["code"]: t["name"] for t in all_templates()}
    locs = []
    for l in body.get("locations") or []:
        code = l.get("template_code") or detect_template(l.get("name"))
        locs.append({"id": int(l["id"]), "name": str(l.get("name") or f"Simpul #{l['id']}"),
                     "template_code": code, "template_name": names.get(code)})
    return await run_in_threadpool(_ai_call, ai.suggest_folders, body.get("instruction") or "",
                                   [str(d) for d in body.get("dates") or []][:62], locs,
                                   body.get("kinds") or ["download", "trimmer"], body.get("examples") or [],
                                   body.get("model"))


@router.post("/ai/training-advice")
async def ai_training_advice(body: dict):
    """Analisis file JSON hasil training oleh Gemini + saran optimasi (model & parameter analisis)."""
    from . import ai
    ids = [int(i) for i in body.get("model_ids") or []]
    rows = [r for r in db.query("SELECT * FROM model_configurations WHERE kind='point_classifier' ORDER BY id DESC")
            if not ids or r["id"] in ids]
    cfg = store.config()
    usage = []
    for loc in cfg["sources"]["location_ids"]:
        mid = int(cfg["models"].get(str(loc)) or 0)
        m = next((r for r in rows if r["id"] == mid), None)
        usage.append({"simpul": cfg["sources"]["location_names"].get(str(loc), f"Simpul #{loc}"),
                      "jenis_terdeteksi": detect_template(cfg["sources"]["location_names"].get(str(loc))),
                      "model": Path(m["path"]).name if m else ("tanpa model" if mid < 0 else "ikuti model aktif")})
    analysis = body.get("analysis") or cfg["analysis"]
    return await run_in_threadpool(_ai_call, ai.training_advice, rows, analysis, usage,
                                   body.get("question") or "", body.get("model"))
