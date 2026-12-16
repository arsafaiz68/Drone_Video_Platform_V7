"""Endpoint ``/api/downloader/livedb/...`` — dipasang di router modul downloader (akses lokal saja).

Semua endpoint ditulis sinkron (``def``) sehingga FastAPI menjalankannya di threadpool:
query/koneksi yang lambat tidak pernah memblokir event loop maupun WebSocket progres unduhan.
"""
from __future__ import annotations

from datetime import date
from typing import Callable, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .config import DbConfig
from .connection import DbConnectionManager, DbError
from .probe import Prober, probe_stream
from .repository import MAX_LIMIT, LiveStreamRepository


class ConfigIn(BaseModel):
    host: Optional[str] = Field(None, max_length=255)
    port: Optional[int] = Field(None, ge=1, le=65535)
    database: Optional[str] = Field(None, max_length=255)
    username: Optional[str] = Field(None, max_length=255)
    # Diabaikan: koneksi hanya diatur lewat .env (field dipertahankan agar klien lama tidak error)
    password: Optional[str] = Field(None, max_length=1000)
    connect_timeout: Optional[int] = Field(None, ge=1, le=60)
    query_timeout: Optional[int] = Field(None, ge=1, le=300)


class ProbeIn(BaseModel):
    url: str = Field(..., min_length=1, max_length=2000)


def _http(err: DbError) -> HTTPException:
    return HTTPException(err.status, detail=str(err), headers={"X-Db-Error-Kind": err.kind})


def build_livedb_router(manager: DbConnectionManager, prober: Prober | None = None,
                        config_loader: Callable[[], DbConfig] | None = None) -> APIRouter:
    """Konfigurasi koneksi HANYA dari ``.env`` (rahasia) — body request dari browser diabaikan.

    ``config_loader`` (biasanya ``config_from_env``) dibaca ulang setiap Test/Connect sehingga
    perubahan ``.env`` langsung terpakai tanpa restart.
    """
    repo = LiveStreamRepository(manager)
    probe = prober or probe_stream
    r = APIRouter(prefix="/livedb", tags=["Database Live Streaming"])

    def cfg_from(_body: ConfigIn | None = None) -> DbConfig:
        if config_loader is not None:
            cfg = config_loader()
            if cfg != manager.config:
                manager.update_config(cfg)
        return manager.config

    # ------------------------------------------------------------ koneksi
    @r.get("/status")
    def status():
        return manager.status()

    @r.post("/test")
    def test_connection(body: ConfigIn | None = None):
        try:
            return manager.test(cfg_from(body))
        except DbError as err:
            return {"ok": False, "message": str(err), "error_kind": err.kind, "detail": err.detail}

    @r.post("/connect")
    def connect(body: ConfigIn | None = None):
        try:
            return manager.connect(cfg_from(body))
        except DbError:
            return manager.status()  # state "error" + pesan spesifik; UI cukup membaca status

    @r.post("/disconnect")
    def disconnect():
        return manager.disconnect()

    # ------------------------------------------------------------ data
    @r.get("/locations")
    def locations():
        try:
            return {"locations": repo.locations()}
        except DbError as err:
            raise _http(err)

    @r.get("/streams")
    def streams(
        start: Optional[date] = None,
        end: Optional[date] = None,
        location_id: Optional[int] = None,
        limit: int = Query(500, ge=1, le=MAX_LIMIT),
    ):
        try:
            return repo.streams(start, end, location_id, limit)
        except DbError as err:
            raise _http(err)

    @r.post("/probe")
    def probe_url(body: ProbeIn):
        return probe(body.url)

    return r
