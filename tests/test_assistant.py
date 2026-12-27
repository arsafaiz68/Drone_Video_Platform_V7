"""Model Builder Assistant: jadwal harian, folder otomatis per hari & simpul, DB livestream -> Downloader -> Trimmer,
override AI, verifikasi & ekspor otomatis."""
import asyncio
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.assistant import store as S
from app.assistant.service import Assistant, livedb_item_to_entry
from app.services import batch_service as B

YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


# ------------------------------------------------------------------ tiruan modul downloader
class FakeLiveDb:
    state = "connected"

    def __init__(self, rows):
        self.rows = rows
        self.config = None

    def query(self, sql, **params):
        if "mst_lokasi_livestreaming AS l\nORDER" in sql:
            return [{"id": 1, "nama_lokasi": "Pel. Merak", "kategori": "Pelabuhan", "order_simpul": 1},
                    {"id": 2, "nama_lokasi": "GT Cikatama", "kategori": "Gerbang Tol", "order_simpul": 2}]
        out = []
        for r in self.rows:
            if params.get("lokasi") is not None and r["id_lokasi"] != params["lokasi"]:
                continue
            if "start" in params and r["tanggal"] < params["start"]:
                continue
            if "end_excl" in params and r["tanggal"] >= params["end_excl"]:
                continue
            out.append(r)
        return out


class FakeBatch:
    def __init__(self, bid, entries, out):
        self.id, self.entries, self.output_dir = bid, entries, out
        self.finished = False

    def summary(self):
        n = len(self.entries)
        return {"total": n, "success": n if self.finished else 0, "skipped": 0, "failed": 0, "cancelled": 0,
                "pending": 0 if self.finished else n, "finished": self.finished}


class FakeJobs:
    def __init__(self):
        self.created, self.started = [], []

    def create_batch(self, entries, **kw):
        b = FakeBatch(f"dl{len(self.created) + 1}", entries, kw["output_dir"])
        b.kw = kw
        self.created.append(b)
        return b

    def start(self, batch):
        self.started.append(batch.id)

    def get(self, bid):
        return next(b for b in self.created if b.id == bid)


class FakeSettings:
    default_output_dir = Path("C:/tmp/dvp")
    max_parallel = 3


class FakeDl:
    def __init__(self, rows):
        self.livedb = FakeLiveDb(rows)
        self.jobs = FakeJobs()
        self.settings = FakeSettings()


def _row(i, loc=1, day=None, link=None):
    day = date.fromisoformat(day or YESTERDAY)
    return {"id": str(i), "tanggal": datetime.combine(day, datetime.min.time()) + timedelta(hours=i % 20),
            "jam": f"{i % 20:02d}:00", "link_live": link or f"https://www.youtube.com/watch?v=abcdefghij{i % 10}",
            "video_id": None, "video_title": f"Live {i}", "lokasi": None, "id_lokasi": loc,
            "nama_lokasi": "Pel. Merak" if loc == 1 else "GT Cikatama", "kategori": None,
            "kondisi_cuaca": "Cerah", "kondisi_lalu_lintas": "Lancar", "person_in_charge": "Budi"}


def _config(tmp_path, locs=(1,), start=None, days=1, **over):
    cfg = S.normalize_config({})
    cfg["schedule"].update(start_date=start or YESTERDAY, days=days)
    cfg["sources"]["location_ids"] = list(locs)
    cfg["sources"]["location_names"] = {"1": "Pel. Merak", "2": "GT Cikatama"}
    cfg["output"]["root_dir"] = str(tmp_path / "out")
    for k, v in over.items():
        cfg[k].update(v)
    return S.store.save_config(cfg)


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ konfigurasi & jadwal
def test_normalize_config_validates(env):
    c = S.normalize_config({})
    assert not c["enabled"] and c["trimmer"]["final_duration"] == 30 and c["schedule"]["run_time"] == "00:01"
    assert not c["trimmer"]["auto_verify"] and c["models"] == {}
    for bad in ({"trimmer": {"final_duration": 33}}, {"schedule": {"days": 0}}, {"schedule": {"days": 40}},
                {"schedule": {"run_time": "25:00"}}, {"schedule": {"start_date": "kemarin"}},
                {"analysis": {"min_segment_seconds": 20, "max_segment_seconds": 10}}):
        with pytest.raises(S.ConfigError):
            S.normalize_config(bad)
    # satu folder induk; subfolder <tanggal>/<simpul>/(Full Clip|Clipped) dibuat otomatis
    c = S.normalize_config({"sources": {"location_ids": [1], "location_names": {"1": 'GT "A/B"'}},
                            "output": {"root_dir": ' "D:\\Drone" '}, "folders": {"x": {}}})
    assert c["output"] == {"root_dir": "D:\\Drone"} and "folders" not in c and S.missing_folders(c) == []
    assert S.folder_for(c, "2026-12-24", 1, "download") == str(Path("D:\\Drone") / "2026-12-24" / "GT A B" / "Full Clip")
    assert S.folder_for(c, "2026-12-24", 1, "trimmer").endswith("Clipped")
    with pytest.raises(S.ConfigError, match="path lengkap"):
        S.normalize_config({"output": {"root_dir": "Drone"}})
    c = S.normalize_config({})
    # model per simpul: hanya simpul terpilih, kunci lama per jenis lokasi dibuang
    assert S.normalize_config({"sources": {"location_ids": [1, 2]}, "models": {"1": 5, "pelabuhan": 3}})["models"] == {"1": 5, "2": 0}
    assert S.missing_folders(c) == [{"kind": "root"}] and S.folder_for(c, YESTERDAY, 1, "download") is None


def test_daily_schedule_takes_previous_day_after_midnight(env):
    c = S.normalize_config({"schedule": {"start_date": "2026-12-24", "days": 3, "run_time": "00:01"}})
    assert S.data_dates(c) == ["2026-12-24", "2026-12-25", "2026-12-26"]
    # data Kamis 24/12 diambil Jumat 25/12 pukul 00:01
    assert S.run_at(c, "2026-12-24") == datetime(2026, 12, 25, 0, 1)


def test_entry_from_livedb_item():
    e = livedb_item_to_entry({"id": "9", "location": "Pel. Merak", "date": "2026-12-27", "time": "07:00",
                              "link_live": "https://youtu.be/x", "url": "https://youtu.be/x", "video_title": "T",
                              "pic": "Budi", "filename": "f"}, 1)
    assert e["filename_manual"] and e["notes"] == ["T", "Petugas: Budi"] and e["location"] == "Pel. Merak"


# ------------------------------------------------------------------ siklus
def test_cycle_one_download_batch_per_location_into_its_folder(env, tmp_path):
    _config(tmp_path, locs=(1, 2))
    today = date.today().isoformat()
    dl = FakeDl([_row(1), _row(2), _row(3, link="bukan url"), _row(4, loc=2), _row(5, day=today)])
    a = Assistant(dl)
    r = run(a.run_now())
    assert r["status"] == "downloading" and r["data_date"] == YESTERDAY and r["queued"] == 3 and r["invalid"] == 1
    b1, b2 = dl.jobs.created
    assert [e["id"] for e in b1.entries] == ["1", "2"] and [e["id"] for e in b2.entries] == ["4"]  # hari ini tidak ikut
    assert b1.output_dir == str(tmp_path / "out" / YESTERDAY / "Pel. Merak" / "Full Clip")
    assert b2.output_dir == str(tmp_path / "out" / YESTERDAY / "GT Cikatama" / "Full Clip")
    assert b1.kw["conflict_behavior"] == "skip" and b1.kw["report_date"] == YESTERDAY
    assert dl.jobs.started == ["dl1", "dl2"]
    # hari sudah diproses -> tidak ada yang tertunda
    with pytest.raises(S.ConfigError):
        run(a.run_now())
    assert S.store.state()["days"][YESTERDAY]["status"] == "downloading"


def test_activate_requires_locations_and_output_folder(env, tmp_path):
    a = Assistant(FakeDl([]))
    with pytest.raises(S.ConfigError):
        a.activate()
    cfg = _config(tmp_path, locs=(1, 2), days=2)
    cfg["output"]["root_dir"] = ""
    S.store.save_config(cfg)
    with pytest.raises(S.ConfigError, match="Folder output belum dipilih"):
        a.activate()


def test_tick_runs_due_days_and_sleeps_when_finished(env, tmp_path):
    start = (date.today() - timedelta(days=2)).isoformat()
    _config(tmp_path, start=start, days=3)      # 2 hari lalu, kemarin (sudah waktunya), hari ini (besok 00:01)
    dl = FakeDl([_row(1, day=start), _row(2)])
    a = Assistant(dl)
    assert run(a.tick()) is None                                # tidur
    a.activate()
    r1 = run(a.tick())
    assert r1["data_date"] == start
    assert run(a.tick()) is None                                # tunggu unduhan hari sebelumnya selesai
    dl.jobs.created[0].finished = True
    r2 = run(a.tick())
    assert r2 and r2["data_date"] == YESTERDAY
    assert run(a.tick()) is None                                # hari ini baru diambil besok 00:01
    st = a.status()
    assert st["enabled"] and st["next_run_at"].startswith(date.today().isoformat()[:4])
    assert [d["status"] for d in st["days"]] == ["downloading", "downloading", "pending"]
    # hari terakhir selesai -> tidur sendiri
    S.store.update_state(lambda s: s["days"].__setitem__(date.today().isoformat(), {"status": "nothing"}))
    assert run(a.tick()) is None and not S.store.config()["enabled"]


def test_failed_cycle_is_retried_later(env, tmp_path):
    _config(tmp_path)
    a = Assistant(FakeDl([_row(1)]))
    a._ensure_db = lambda: (_ for _ in ()).throw(RuntimeError("DB mati"))
    r = run(a.run_cycle(YESTERDAY))
    assert r["status"] == "error" and "DB mati" in r["message"]
    assert a.pending_dates() == []                              # menunggu jeda coba ulang
    assert a.pending_dates(due_only=False) == [YESTERDAY]


# ------------------------------------------------------------------ unduhan selesai -> Trimmer -> ekspor
def _finish_download(a, dl, tmp_path, assets, r):
    g = r["groups"][0]
    vid = tmp_path / "2026-12-27_01-00_Pel_Merak_x.mp4"
    shutil.copy(assets["roundtrip"], vid)
    dl_dict = {"id": g["dl_batch_id"], "report_date": YESTERDAY, "output_dir": str(tmp_path),
               "jobs": [{"id": "j1", "index": 1, "status": "success", "output_path": str(vid),
                         "metadata": {"location": "Pel. Merak", "date": YESTERDAY, "time": "01:00"}},
                        {"id": "j2", "index": 2, "status": "failed", "output_path": None, "metadata": {}}]}
    return a.on_download_finished(dl_dict, ["j1", "j2"])


def test_download_finished_creates_trimmer_batch_with_profile(env, tmp_path, assets):
    cfg = _config(tmp_path, trimmer={"final_duration": 45, "trip_mode": "outbound", "auto_start": False,
                                     "concurrency": 1},
                  analysis={"analysis_sample_fps": 1.0, "include_home_point": True})
    cfg["models"]["1"] = -1          # model dipilih per simpul (id 1 = Pel. Merak)
    S.store.save_config(cfg)
    dl = FakeDl([_row(1)])
    a = Assistant(dl)
    res = _finish_download(a, dl, tmp_path, assets, run(a.run_now()))
    info = res["batches"][0]
    assert info["videos"] == 1 and not info["started"] and info["project_name"] == S.AUTO_PROJECT_NAME
    assert "Pel. Merak" in info["name"]
    bt = B.get_batch(info["id"])
    assert bt["final_duration"] == 45 and bt["trip_mode"] == "outbound"
    assert S.store.state()["runs"][0]["status"] == "analyzing"
    base = {"analysis_sample_fps": 2.0, "include_home_point": False, "export_crf": 16}
    eff = S.batch_settings(info["id"], base)
    assert eff["analysis_sample_fps"] == 1.0 and eff["include_home_point"] and eff["export_crf"] == 16
    assert S.batch_settings(info["id"] + 999, base) == base
    assert S.batch_classifier(info["id"], "pelabuhan") is None  # -1 = tanpa model titik untuk simpul ini
    # hasil Trimmer -> <induk>/<tanggal>/<simpul>/Clipped
    from app.services import export_service as E
    assert E.output_dir_for({"batch_id": info["id"], "project_id": bt["project_id"]}) == tmp_path / "out" / YESTERDAY / "Pel. Merak" / "Clipped"
    assert a._project(S.store.config()["trimmer"])["id"] == info["project_id"]


def test_auto_verify_exports_to_trimmer_folder(env, tmp_path, assets, worker):
    from conftest import wait_batch
    from app.services import export_service as E
    _config(tmp_path, trimmer={"final_duration": 10, "auto_verify": True})
    dl = FakeDl([_row(1)])
    a = Assistant(dl)
    res = _finish_download(a, dl, tmp_path, assets, run(a.run_now()))
    bid = res["batches"][0]["id"]
    wait_batch(bid)
    assert a.postprocess() == [bid] and a.postprocess() == []   # sekali saja
    E.wait_all(180)
    out = list((tmp_path / "out" / YESTERDAY / "Pel. Merak" / "Clipped").glob("*.mp4"))
    assert len(out) == 1
    items = B.list_items(bid)
    assert items[0]["status"] == "done"                         # semua kandidat terverifikasi
    assert S.store.state()["runs"][0]["status"] == "exporting"


def test_model_per_location_sets_video_template(env, tmp_path, assets):
    from app.database import db
    mid = db.insert("model_configurations", {"kind": "point_classifier", "name": "x", "path": str(tmp_path / "Training_KM_57.json"),
                                             "enabled": 0, "params_json": {"template_code": "rest_area"},
                                             "validated": 0, "created_at": db.now_iso()})
    cfg = _config(tmp_path, trimmer={"auto_start": False})
    cfg["models"]["1"] = mid
    S.store.save_config(cfg)
    dl = FakeDl([_row(1)])
    a = Assistant(dl)
    bid = _finish_download(a, dl, tmp_path, assets, run(a.run_now()))["batches"][0]["id"]
    # "Pel. Merak" terdeteksi pelabuhan, tetapi model simpul ini dilatih untuk rest area
    assert [v["template_code"] for v in db.query("SELECT template_code FROM source_videos WHERE batch_id=?", (bid,))] == ["rest_area"]
    # file model tidak ada -> jatuh ke model aktif (tidak ada) tanpa error
    assert S.batch_classifier(bid, "rest_area") is None


def test_foreign_download_uses_default_hook(env):
    a = Assistant(FakeDl([]))
    calls = []
    a._fallback_hook = lambda b, j: calls.append((b["id"], j)) or None
    assert a.on_download_finished({"id": "manual-1", "jobs": []}, ["x"]) is None
    assert calls == [("manual-1", ["x"])]


def test_assistant_api(env, monkeypatch, tmp_path):
    monkeypatch.setenv("ADT_DISABLE_WORKER", "1")
    monkeypatch.setenv("ADT_DISABLE_ASSISTANT", "1")
    from fastapi.testclient import TestClient
    import app.main as M
    monkeypatch.setattr(M, "assistant", Assistant(FakeDl([_row(1)])))
    with TestClient(M.app) as c:
        M.app.state.assistant = Assistant(FakeDl([_row(1)]))
        assert c.get("/api/assistant/status").json()["phase"] == "sleeping"
        assert c.post("/api/assistant/activate").status_code == 400      # belum ada simpul
        cfg = c.get("/api/assistant/config").json()["config"]
        cfg["sources"]["location_ids"] = [1]
        cfg["schedule"]["start_date"] = YESTERDAY
        cfg["trimmer"]["final_duration"] = 33
        assert c.put("/api/assistant/config", json={"config": cfg}).status_code == 400
        cfg["trimmer"]["final_duration"] = 20
        r = c.put("/api/assistant/config", json={"config": cfg}).json()
        assert r["config"]["trimmer"]["final_duration"] == 20 and len(r["missing_folders"]) == 1
        assert c.post("/api/assistant/activate").status_code == 400      # folder induk belum dipilih
        cfg["output"] = {"root_dir": str(tmp_path / "out")}
        assert c.put("/api/assistant/config", json={"config": cfg}).json()["missing_folders"] == []
        opts = c.get("/api/assistant/options").json()
        assert opts["locations"][0]["name"] == "Pel. Merak" and opts["locations"][0]["template_code"] == "pelabuhan"
        assert opts["locations"][1]["template_code"] == "gerbang_tol" and isinstance(opts["models"], list)
        st = c.post("/api/assistant/activate").json()
        assert st["enabled"] and st["days"][0]["date"] == YESTERDAY
        assert c.post("/api/assistant/run-now").json()["run"]["status"] == "downloading"
        assert c.post("/api/assistant/run-now").status_code == 409     # tidak ada hari tertunda
        assert c.post(f"/api/assistant/days/{YESTERDAY}/reset").json()["days"][0]["status"] == "pending"
        assert c.post("/api/assistant/sleep").json()["phase"] == "sleeping"
