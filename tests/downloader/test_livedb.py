"""Pengujian integrasi database live streaming (tanpa server PostgreSQL sungguhan)."""
from __future__ import annotations

import socket
import threading
from dataclasses import replace
from datetime import date, datetime, time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app.downloader.config import load_settings  # noqa: E402
from app.downloader.livedb import DbConfig, DbConnectionManager, DbError, config_from_env  # noqa: E402
from app.downloader.livedb.connection import pg8000_connect, translate_db_error  # noqa: E402
from app.downloader.livedb.naming import build_livedb_basename  # noqa: E402
from app.downloader.livedb.probe import summarize_formats  # noqa: E402
from app.downloader.livedb.repository import build_streams_query, row_to_item  # noqa: E402
from app.downloader.router import create_app  # noqa: E402

from .conftest import FakeDownloader  # noqa: E402

ORIGIN = "http://localhost:5173"
CFG = DbConfig(host="192.168.59.128", port=5432, database="strategi", username="viewer", password="rahasia")

LOCATIONS = [
    {"id": 2, "nama_lokasi": "Pel. Ketapang", "kategori": "Pelabuhan", "order_simpul": 2},
    {"id": 1, "nama_lokasi": "Pel. Merak", "kategori": "Pelabuhan", "order_simpul": 1},
]
STREAMS = [
    {"id": "a1b2", "tanggal": datetime(2025, 3, 27, 0, 0), "jam": time(14, 0),
     "link_live": "https://youtube.com/live/oI_vvooixFU?feature=share", "video_id": "oI_vvooixFU",
     "video_title": "Live Merak", "lokasi": "Merak", "id_lokasi": 1, "nama_lokasi": "Pel. Merak",
     "kategori": "Pelabuhan", "kondisi_cuaca": "Cerah", "kondisi_lalu_lintas": "Ramai Lancar",
     "person_in_charge": "Budi"},
    {"id": "c3d4", "tanggal": datetime(2025, 3, 27, 9, 30), "jam": None,
     "link_live": "bukan-url", "video_id": None, "video_title": None, "lokasi": "Gilimanuk",
     "id_lokasi": None, "nama_lokasi": None, "kategori": None, "kondisi_cuaca": None,
     "kondisi_lalu_lintas": None, "person_in_charge": None},
]


class FakeConn:
    """Meniru pg8000.native.Connection: mencatat SQL & mengembalikan baris sesuai tabel."""

    def __init__(self, log: list):
        self.log = log
        self.columns = None
        self.closed = False

    def run(self, sql, **params):
        self.log.append((sql, params))
        if "mst_live_streaming" in sql and "FROM" in sql:
            rows = STREAMS
        elif "mst_lokasi_livestreaming" in sql and "to_regclass" not in sql:
            rows = sorted(LOCATIONS, key=lambda r: r["order_simpul"])
        elif "version()" in sql:
            rows = [{"version": "PostgreSQL 15.4 on x86_64", "read_only": "on",
                     "has_streams": True, "has_locations": True}]
        else:
            rows = []
        if rows:
            self.columns = [{"name": k} for k in rows[0]]
            return [list(r.values()) for r in rows]
        self.columns = []
        return []

    def close(self):
        self.closed = True


class FakeConnector:
    def __init__(self, fail: Exception | None = None):
        self.fail = fail
        self.calls = 0
        self.log: list = []
        self.conns: list[FakeConn] = []

    def __call__(self, cfg):
        self.calls += 1
        if self.fail:
            raise self.fail
        c = FakeConn(self.log)
        self.conns.append(c)
        return c


# ---------------------------------------------------------------- unit
def test_config_from_env_and_merge():
    cfg = config_from_env({"DB_HOST_STRATEGI": " 192.168.59.128 ", "DB_PORT_STRATEGI": "5433",
                           "DB_DATABASE_STRATEGI": "db", "DB_USERNAME_STRATEGI": "u",
                           "DB_PASSWORD_STRATEGI": "p"})
    assert (cfg.host, cfg.port, cfg.connect_timeout) == ("192.168.59.128", 5433, 5)
    assert cfg.public()["password_set"] is True and "password" not in cfg.public()
    assert cfg.merged(password=None, host="10.0.0.1").password == "p"  # None = pakai yang tersimpan
    assert cfg.merged(password="").password == ""
    assert DbConfig().validate()


def test_filename_format():
    assert build_livedb_basename("2025-03-27", "14:00", "Pel. Merak", "oI_vvooixFU") == \
        "2025-03-27_14-00_Pel_Merak_oI_vvooixFU"
    assert build_livedb_basename(None, None, None, "zzz") == "0000-00-00_00-00_TanpaLokasi_TanpaID"
    assert build_livedb_basename("2025-01-02", "7.05", 'Pel: "Gili/manuk"', "oI_vvooixFU") == \
        "2025-01-02_07-05_Pel_Gili_manuk_oI_vvooixFU"


def test_streams_query_is_parameterized():
    sql, params = build_streams_query(date(2025, 3, 1), date(2025, 3, 31), 3, 100)
    assert "deleted_at IS NULL" in sql and "LEFT JOIN public.mst_lokasi_livestreaming" in sql
    assert ":start" in sql and ":end_excl" in sql and ":lokasi" in sql
    assert params["end_excl"] == datetime(2025, 4, 1)  # rentang setengah-terbuka (index-friendly)
    assert params["limit"] == 101
    sql2, params2 = build_streams_query(None, None, None, 10)
    assert ":start" not in sql2 and ":lokasi" not in sql2 and set(params2) == {"limit"}


def test_row_to_item():
    item = row_to_item(STREAMS[0])
    assert item["url"] == "https://www.youtube.com/watch?v=oI_vvooixFU" and item["url_valid"]
    assert item["date"] == "2025-03-27" and item["time"] == "14:00"
    assert item["filename"] == "2025-03-27_14-00_Pel_Merak_oI_vvooixFU"
    bad = row_to_item(STREAMS[1])
    assert not bad["url_valid"] and bad["location"] == "Gilimanuk" and bad["time"] == "09:30"


def test_error_translation():
    def wrapped(cause):
        try:
            try:
                raise cause
            except Exception as e:
                raise RuntimeError("Can't create a connection") from e
        except RuntimeError as outer:
            return translate_db_error(outer, CFG)

    assert wrapped(socket.timeout("timed out")).kind == "timeout"
    assert "VPN" in str(wrapped(socket.timeout("timed out")))
    assert wrapped(ConnectionRefusedError(10061, "refused")).kind == "refused"
    assert wrapped(OSError(10065, "No route")).kind == "unreachable"
    assert wrapped(socket.gaierror("nope")).kind == "dns"
    assert translate_db_error(Exception({"C": "28P01", "M": "password authentication failed"}), CFG).kind == "auth"
    assert translate_db_error(Exception({"C": "3D000", "M": "x"}), CFG).kind == "database"
    assert translate_db_error(Exception({"C": "25006", "M": "read-only"}), CFG).kind == "read_only"


def test_real_driver_refused_is_fast_and_specific():
    pytest.importorskip("pg8000")
    with socket.socket() as s:  # port lokal yang pasti tertutup
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = replace(CFG, host="127.0.0.1", port=port, connect_timeout=5)
    with pytest.raises(Exception) as ei:
        pg8000_connect(cfg)
    assert translate_db_error(ei.value, cfg).kind == "refused"


def test_manager_query_guard_and_states():
    conn = FakeConnector()
    m = DbConnectionManager(CFG, conn)
    with pytest.raises(DbError) as ei:
        m.query("SELECT 1")
    assert ei.value.kind == "not_connected"
    assert m.connect(CFG)["state"] == "connected"
    with pytest.raises(DbError):
        m.query("DELETE FROM public.mst_live_streaming")
    assert m.query("SELECT 1") == []
    assert m.disconnect()["state"] == "disconnected"
    assert all(c.closed for c in conn.conns)


def test_pool_is_thread_safe_and_bounded():
    conn = FakeConnector()
    m = DbConnectionManager(replace(CFG, pool_size=2), conn)
    m.connect(m.config)
    errs = []

    def worker():
        try:
            for _ in range(20):
                m.query("SELECT version()")
        except Exception as e:  # pragma: no cover
            errs.append(e)

    ts = [threading.Thread(target=worker) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs and conn.calls <= 2


def test_connection_failure_sets_error_state():
    m = DbConnectionManager(CFG, FakeConnector(fail=socket.timeout("timed out")))
    with pytest.raises(DbError):
        m.connect(CFG)
    st = m.status()
    assert st["state"] == "error" and st["error_kind"] == "timeout" and "192.168.59.128" in st["message"]


def test_summarize_formats():
    fm = summarize_formats([
        {"height": 720, "vcodec": "avc1.4d", "ext": "mp4", "fps": 30, "filesize": 10},
        {"height": 720, "vcodec": "vp9", "ext": "webm", "fps": 30},
        {"height": 1080, "vcodec": "avc1", "ext": "mp4", "fps": 30},
        {"height": None, "vcodec": "none", "ext": "m4a"},
    ])
    assert [f["height"] for f in fm] == [1080, 720] and fm[1]["ext"] == "mp4"


# ---------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path):
    s = replace(load_settings(), data_dir=tmp_path, log_dir=tmp_path / "logs", history_dir=tmp_path / "hist",
                default_output_dir=tmp_path / "out")
    conn = FakeConnector()
    probes = []

    def prober(url):
        probes.append(url)
        return {"url": url, "status": "ready", "downloadable": True, "formats": [{"height": 1080}]}

    app = create_app(s, downloader=FakeDownloader(), livedb=DbConnectionManager(CFG, conn), prober=prober)
    with TestClient(app) as c:
        c.tmp, c.conn, c.probes = tmp_path, conn, probes
        yield c


def test_api_flow(client):
    st = client.get("/api/downloader/livedb/status").json()
    assert st["state"] == "disconnected" and st["config"]["host"] == "192.168.59.128"
    assert "password" not in st["config"]

    assert client.get("/api/downloader/livedb/locations").status_code == 409  # belum connect

    t = client.post("/api/downloader/livedb/test", json={}).json()
    assert t["ok"] and t["read_only"] and client.get("/api/downloader/livedb/status").json()["state"] == "disconnected"

    assert client.post("/api/downloader/livedb/connect", json={"host": "192.168.59.128"}).json()["state"] == "connected"

    locs = client.get("/api/downloader/livedb/locations").json()["locations"]
    assert [loc["name"] for loc in locs] == ["Pel. Merak", "Pel. Ketapang"]

    r = client.get("/api/downloader/livedb/streams",
                   params={"start": "2025-03-01", "end": "2025-03-31", "location_id": 1})
    assert r.status_code == 200
    data = r.json()
    assert data["count"] == 2 and data["items"][0]["filename"] == "2025-03-27_14-00_Pel_Merak_oI_vvooixFU"
    sql, params = client.conn.log[-1]
    assert params["lokasi"] == 1 and "deleted_at IS NULL" in sql

    bad = client.get("/api/downloader/livedb/streams", params={"start": "2025-04-01", "end": "2025-03-01"})
    assert bad.status_code == 422

    p = client.post("/api/downloader/livedb/probe", json={"url": data["items"][0]["link_live"]}).json()
    assert p["downloadable"] and client.probes

    assert client.post("/api/downloader/livedb/disconnect").json()["state"] == "disconnected"


def test_api_rejects_foreign_origin(client):
    r = client.post("/api/downloader/livedb/connect", json={}, headers={"Origin": "https://evil.com"})
    assert r.status_code == 403


def test_db_items_flow_into_existing_batch_engine(client):
    """Item DB → POST /batches (engine lama) memakai nama file format DB."""
    client.post("/api/downloader/livedb/connect", json={})
    item = client.get("/api/downloader/livedb/streams").json()["items"][0]
    entry = {"id": item["id"], "location": item["location"], "date": item["date"], "time": item["time"],
             "weather": item["weather"], "traffic": item["traffic"], "url_original": item["link_live"],
             "filename": item["filename"], "filename_manual": True}
    out = client.tmp / "out"
    r = client.post("/api/downloader/batches", headers={"Origin": ORIGIN},
                    json={"entries": [entry, dict(entry, id="dup")], "output_dir": str(out), "create_dir": True})
    assert r.status_code == 201, r.text
    names = [j["base_name"] for j in r.json()["jobs"]]
    assert names == ["2025-03-27_14-00_Pel_Merak_oI_vvooixFU", "2025-03-27_14-00_Pel_Merak_oI_vvooixFU_2"]


def test_config_only_from_env_and_auto_connect():
    """Koneksi hanya dari .env: body dari browser diabaikan, .env dibaca ulang setiap Connect."""
    from app.downloader.livedb.router import build_livedb_router
    from fastapi import FastAPI
    env = {"cfg": CFG}
    m = DbConnectionManager(CFG, FakeConnector())
    app = FastAPI()
    app.include_router(build_livedb_router(m, config_loader=lambda: env["cfg"]))
    with TestClient(app) as c:
        st = c.post("/livedb/connect", json={"host": "10.6.6.6", "password": "dari-browser"}).json()
        assert st["state"] == "connected" and st["config"]["host"] == CFG.host
        assert m.config.password == "rahasia" and "password" not in st["config"]
        assert c.put("/livedb/config", json={"host": "x"}).status_code in (404, 405)
        env["cfg"] = replace(CFG, host="10.0.0.5")  # .env diubah → dipakai saat Connect berikutnya
        assert c.post("/livedb/connect", json={}).json()["config"]["host"] == "10.0.0.5"
    assert DbConnectionManager(CFG, FakeConnector()).auto_connect()
    # tanpa password → tidak mencoba menyambung
    m3 = DbConnectionManager(replace(CFG, password=""), FakeConnector())
    assert not m3.auto_connect() and m3.status()["state"] == "disconnected"
