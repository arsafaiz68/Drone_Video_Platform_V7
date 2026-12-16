"""Endpoint Training AI pengenalan titik pemantauan."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from ..core.templates_config import detect_template
from ..services import training_service as TS
from .media import stream_file

router = APIRouter(prefix="/api/training")


def _nf(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except TS.NotFound as e:
        raise HTTPException(404, str(e)) from e


@router.get("/overview/{template_code}")
def overview(template_code: str):
    return TS.overview(template_code)


# ---------------------------------------------------------------- video latih
@router.get("/videos")
def videos(template_code: str):
    return TS.list_videos(template_code)


@router.get("/videos/{video_id}")
def video(video_id: int):
    return _nf(TS.video_detail, video_id)


@router.post("/videos/upload")
def upload(template_code: str = Form(...), files: list[UploadFile] = File(...)):
    return TS.add_uploaded(template_code, [(f.filename, f.file) for f in files])


@router.post("/videos/paths")
def add_paths(body: dict):
    return TS.add_paths(body.get("template_code", ""), body.get("paths") or [])


@router.post("/videos/youtube")
def add_youtube(body: dict):
    return TS.add_youtube(body.get("template_code", ""), body.get("items") or [])


# ---------------------------------------------------------------- sumber: database video (Drone Downloader)
def _guess(item: dict) -> str | None:
    for key in ("category", "location", "location_text", "video_title"):
        code = detect_template(item.get(key))
        if code:
            return code
    return None


@router.get("/livedb/locations")
def livedb_locations(request: Request, template_code: str):
    """Daftar lokasi database live streaming, ditandai jenis simpulnya (untuk filter lokasi)."""
    from ..downloader.livedb.connection import DbError
    from ..downloader.livedb.repository import LiveStreamRepository
    manager = request.app.state.downloader.livedb
    if manager.status().get("state") != "connected":
        return {"locations": []}
    try:
        locs = LiveStreamRepository(manager).locations()
    except DbError as err:
        raise HTTPException(err.status, detail=str(err)) from err
    for loc in locs:
        loc["template_guess"] = detect_template(loc.get("category")) or detect_template(loc.get("name"))
        loc["matches"] = loc["template_guess"] == template_code
    return {"locations": locs}


@router.get("/livedb/streams")
def livedb_streams(request: Request, template_code: str, start: Optional[date] = None,
                   end: Optional[date] = None, location_id: Optional[int] = None,
                   only_match: bool = True, limit: int = Query(500, ge=1, le=2000)):
    """Daftar video dari database live streaming (Drone Downloader), ditandai jenis simpulnya.
    ``only_match`` = hanya video yang jenis simpulnya cocok dengan ``template_code``."""
    from ..downloader.livedb.connection import DbError
    from ..downloader.livedb.repository import LiveStreamRepository
    manager = request.app.state.downloader.livedb
    status = manager.status()
    if status.get("state") != "connected":
        return {"connection": status, "items": [], "count": 0, "total": 0, "truncated": False}
    try:
        data = LiveStreamRepository(manager).streams(start, end, location_id, limit)
    except DbError as err:
        raise HTTPException(err.status, detail=str(err)) from err
    added = TS.youtube_ids(template_code)
    items = []
    for it in data["items"]:
        it["template_guess"] = _guess(it)
        it["matches"] = it["template_guess"] == template_code
        it["added"] = bool(it.get("video_id")) and it["video_id"] in added
        if not only_match or it["matches"]:
            items.append(it)
    return {"connection": status, "items": items, "count": len(items), "total": data["count"],
            "truncated": data["truncated"]}


@router.post("/videos/from-candidates")
def from_candidates(body: dict):
    return TS.import_verified_candidates(body.get("template_code", ""))


@router.delete("/videos/{video_id}")
def delete_video(video_id: int):
    _nf(TS.delete_video, video_id)
    return {"deleted": True}


@router.post("/videos/{video_id}/retry")
def retry(video_id: int):
    return _nf(TS.retry_video, video_id)


@router.get("/videos/{video_id}/stream")
def stream(video_id: int, request: Request):
    return stream_file(_nf(TS.stream_path, video_id), request)


# ---------------------------------------------------------------- bagian titik
@router.put("/videos/{video_id}/sections/{point_code}")
def set_section(video_id: int, point_code: str, body: dict):
    return _nf(TS.set_section, video_id, point_code, body.get("t_start"), body.get("t_end"))


@router.delete("/videos/{video_id}/sections/{point_code}")
def delete_section(video_id: int, point_code: str):
    return _nf(TS.delete_section, video_id, point_code)


# ---------------------------------------------------------------- training & ekspor
@router.post("/train/{template_code}")
def train(template_code: str):
    return TS.train(template_code)


@router.get("/models")
def models(template_code: str | None = None):
    return TS.list_models(template_code)


@router.post("/models/{model_id}/export")
def export(model_id: int, activate: bool = True):
    return _nf(TS.export_model, model_id, activate)


@router.get("/models/{model_id}/config")
def download_config(model_id: int):
    m = _nf(TS.get_model, model_id)
    p = Path(m.get("config_path") or m["params_path"])
    if not p.is_file():
        raise HTTPException(404, "File config tidak ditemukan.")
    return FileResponse(p, media_type="application/json", filename=p.name)


@router.delete("/models/{model_id}")
def delete_model(model_id: int):
    _nf(TS.delete_model, model_id)
    return {"deleted": True}
