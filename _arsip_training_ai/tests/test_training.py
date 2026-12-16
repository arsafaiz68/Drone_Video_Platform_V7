"""Training AI pengenalan titik: model, segmentasi berurutan, alur training → ekspor → analisis."""
import time

import numpy as np
import pytest

from app.services import point_model as PM


def test_classifier_learns_and_cross_validates():
    rng = np.random.default_rng(0)
    centers = rng.normal(0, 1, (3, PM.FEATURE_DIM))
    videos = [(centers[k] + rng.normal(0, 0.8, (20, PM.FEATURE_DIM)), k) for k in range(3) for _ in range(10)]
    m = PM.cross_validate(videos, 3)
    assert m["video_accuracy"] >= 0.9
    assert np.array(m["confusion"]).sum() == 30


def test_ordered_segmentation_keeps_route_order():
    T = 60
    lp = np.full((T, 3), np.log(0.1))
    lp[:18, 0] = lp[18:40, 1] = lp[40:, 2] = np.log(0.8)
    lp[25, 0] = np.log(0.95)  # derau: frame titik 1 di tengah titik 2 tidak boleh membalik urutan
    assert PM.ordered_segmentation(lp) == [0, 18, 40]


def test_home_point_weight_zero():
    from app.core.templates_config import all_templates
    for t in all_templates():
        h = next(p for p in t["points"] if p["code"] == "H")
        assert h["importance"] == 0 and h["zone_weight"] == 0


def _wait_idle(TS, code, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not TS.overview(code)["pending"]:
            return TS.list_videos(code)
        time.sleep(0.1)
    raise TimeoutError


def test_cross_validation_groups_sections_by_video():
    rng = np.random.default_rng(1)
    centers = rng.normal(0, 1, (3, PM.FEATURE_DIM))
    samples = [(centers[k] + rng.normal(0, 0.8, (15, PM.FEATURE_DIM)), k, v) for v in range(8) for k in range(3)]
    m = PM.cross_validate(samples, 3)
    assert m["videos"] == 8 and np.array(m["confusion"]).sum() == 24 and m["video_accuracy"] >= 0.9


def test_training_flow_export_and_analysis(project, assets, worker, monkeypatch):
    from app.services import batch_service as B
    from app.services import training_service as TS
    from app.database import db
    from tests.conftest import wait_batch
    monkeypatch.setattr(TS, "MIN_VIDEOS", 3)
    vid = str(assets["oneway"])  # 24 dtk, kamera bergerak terus: 3 titik terminal = 3 bagian 8 dtk
    vids = TS.add_paths("terminal", [vid, vid, vid])            # cukup video, tanpa nama lokasi
    _wait_idle(TS, "terminal")
    with pytest.raises(ValueError):
        TS.set_section(vids[0]["id"], "H", 0, 5)                 # Home Point tidak dilatih
    for j, v in enumerate(vids):
        off = 0.5 * j
        for code, base in (("1", 0.0), ("2", 8.0), ("3", 16.0)):
            TS.set_section(v["id"], code, base + off, base + off + 6.5)
    with pytest.raises(ValueError):
        TS.set_section(vids[0]["id"], "1", 7.0, 10.0)            # tumpang tindih dengan titik 2
    rows = _wait_idle(TS, "terminal")
    assert all(v["complete"] and v["points_marked"] == 3 for v in rows), rows
    ov = TS.overview("terminal")
    assert ov["ready_to_train"] and ov["videos_complete"] == 3 and [p["ready"] for p in ov["points"]] == [3, 3, 3]

    m = TS.train("terminal")
    assert m["version"] == 1 and m["sample_count"] == 3 and m["metrics"]["video_accuracy"] is not None
    res = TS.export_model(m["id"])
    assert res["config"]["kind"] == "point_classifier" and res["config"]["enabled"] == 1
    assert TS.load_active_classifier("terminal") is not None
    assert TS.load_active_classifier("pelabuhan") is None

    bt = B.create_batch(project["id"], None, 30, "outbound", 1)
    B.add_local_paths(bt["id"], [vid])
    B.start_batch(bt["id"])
    wait_batch(bt["id"])
    job = db.query_one("SELECT * FROM analysis_jobs WHERE status='done' ORDER BY id DESC LIMIT 1")
    r = job["result"]
    assert "model terlatih" in r["point_identification"]
    zones = [z for z in r["zones"] if z["point_code"] != "H"]
    assert [z["point_code"] for z in zones] == ["1", "2", "3"]
    assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(zones, zones[1:]))
    assert abs(zones[1]["start"] - 8) < 4 and abs(zones[2]["start"] - 16) < 4
    home = [z for z in r["zones"] if z["point_code"] == "H"]
    assert all(z["end"] - z["start"] == 0 for z in home)

    TS.delete_video(vids[0]["id"])
    assert TS.overview("terminal")["videos_complete"] == 2


def test_model_turnaround_round_trip():
    from app.services.ai_service import model_turnaround

    class Clf:
        classes = ["1", "2", "3"]
    times = np.arange(0, 60, 0.5)
    seq = [0] * 20 + [1] * 20 + [2] * 20 + [1] * 30 + [0] * 30   # 1-2-3-2-1, puncak titik 3 di 20..30 dtk
    lp = np.full((len(times), 3), np.log(0.05))
    lp[np.arange(len(times)), seq] = np.log(0.9)
    route = {"outbound": ["H", "1", "2", "3"], "return": ["3", "2", "1", "H"]}
    mt = model_turnaround(route, Clf(), lp, times)
    assert mt and abs(mt["time"] - 25) < 1.5 and mt["confidence"] > 0.8


def test_training_api_endpoints(env, assets):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    ov = c.get("/api/training/overview/pelabuhan").json()
    assert [p["code"] for p in ov["points"]] == ["1", "2", "3", "4"] and ov["min_videos"] == 30
    assert not ov["ready_to_train"]
    with open(assets["oneway"], "rb") as fh:
        r = c.post("/api/training/videos/upload", data={"template_code": "pelabuhan"},
                   files=[("files", ("a.mp4", fh, "video/mp4"))])
    assert r.status_code == 200, r.text
    vid = r.json()[0]["id"]
    t0 = time.time()
    while c.get(f"/api/training/videos/{vid}").json()["status"] != "ready" and time.time() - t0 < 60:
        time.sleep(0.1)
    r = c.put(f"/api/training/videos/{vid}/sections/2", json={"t_start": 3, "t_end": 9})
    assert r.status_code == 200 and r.json()["points_marked"] == 1 and not r.json()["complete"]
    assert c.put(f"/api/training/videos/{vid}/sections/2", json={"t_start": 3, "t_end": 99}).status_code == 400
    assert c.get(f"/api/training/videos/{vid}/stream", headers={"Range": "bytes=0-99"}).status_code == 206
    assert c.post("/api/training/train/pelabuhan").status_code == 400      # data belum cukup
    assert c.delete(f"/api/training/videos/{vid}/sections/2").json()["points_marked"] == 0
    assert c.post("/api/models/point-config/import", json={"path": str(assets["tiny"])}).status_code == 400
    assert c.delete(f"/api/training/videos/{vid}").json() == {"deleted": True}


class _FakeDownloader:
    """Pengganti yt-dlp: 'mengunduh' dengan menyalin video uji."""
    def __init__(self, src):
        self.src, self.calls = src, []

    def download(self, url, out_dir, base_name, quality, on_progress, cancel_event):
        import shutil
        from app.downloader.ytdlp import DownloadResult, ProgressInfo
        self.calls.append((url, quality))
        on_progress(ProgressInfo(stage="downloading", percent=50.0))
        dst = out_dir / f"{base_name}.mp4"
        shutil.copy(self.src, dst)
        return DownloadResult(path=dst, size=dst.stat().st_size, ext="mp4", height=480, title="Judul YouTube")


def test_youtube_source_mark_before_download_then_extract(env, assets, monkeypatch):
    from app.services import training_service as TS
    fake = _FakeDownloader(assets["oneway"])
    gate = __import__("threading").Event()
    real_dl = fake.download
    monkeypatch.setattr(fake, "download", lambda *a, **k: (gate.wait(10), real_dl(*a, **k))[1])
    monkeypatch.setattr(TS, "_make_downloader", lambda: fake)
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    r = TS.add_youtube("pelabuhan", [{"url": url, "title": "Pel. Merak pagi", "source_ref": "77"},
                                     {"url": "https://youtu.be/abcdefghijk"},          # duplikat
                                     {"url": "https://example.com/x"}])                # tidak valid
    assert len(r["added"]) == 1 and r["skipped"] == 1 and len(r["invalid"]) == 1
    v = r["added"][0]
    assert v["origin"] == "livedb" and v["youtube_id"] == "abcdefghijk" and not v["has_file"]
    # bagian titik dapat ditandai lewat YouTube sebelum unduhan selesai
    v = TS.set_section(v["id"], "1", 1.0, 6.0)
    assert v["points_marked"] == 1 and v["sections"][0]["status"] == "queued"
    assert TS.overview("pelabuhan")["downloading"] == 1
    gate.set()
    t0 = time.time()
    while time.time() - t0 < 60:
        v = TS.video_detail(v["id"])
        if v["status"] == "ready" and v["sections"][0]["status"] == "ready":
            break
        time.sleep(0.1)
    assert v["status"] == "ready" and v["sections"][0]["status"] == "ready", v
    assert v["duration"] > 20 and v["path"].endswith("yt_abcdefghijk.mp4")
    assert fake.calls == [("https://www.youtube.com/watch?v=abcdefghijk", TS.DOWNLOAD_QUALITY)]
    assert TS.add_youtube("pelabuhan", [{"url": url}])["skipped"] == 1   # sudah ada
    monkeypatch.setattr(TS, "_schedule", lambda *a: None)              # tanpa unduhan sungguhan
    assert TS.add_youtube("terminal", [{"url": url}])["added"]           # jenis simpul lain boleh
    TS.delete_video(v["id"])
    from pathlib import Path
    assert not Path(v["path"]).exists()


def test_youtube_download_failure_can_retry(env, assets, monkeypatch):
    from app.downloader.ytdlp import DownloadFailedError
    from app.services import training_service as TS

    class Bad:
        def download(self, *a, **k):
            raise DownloadFailedError("Video bersifat privat dan tidak dapat diakses.")
    monkeypatch.setattr(TS, "_make_downloader", lambda: Bad())
    v = TS.add_youtube("terminal", [{"url": "https://youtu.be/zzzzzzzzzzz"}])["added"][0]
    t0 = time.time()
    while TS.video_detail(v["id"])["status"] != "failed" and time.time() - t0 < 30:
        time.sleep(0.05)
    v = TS.video_detail(v["id"])
    assert v["status"] == "failed" and "privat" in v["error"]
    monkeypatch.setattr(TS, "_make_downloader", lambda: _FakeDownloader(assets["oneway"]))
    TS.retry_video(v["id"])
    t0 = time.time()
    while TS.video_detail(v["id"])["status"] != "ready" and time.time() - t0 < 60:
        time.sleep(0.05)
    v = TS.video_detail(v["id"])
    assert v["status"] == "ready" and v["filename"] == "Judul YouTube"


def test_livedb_streams_endpoint_filters_by_node_type(env, monkeypatch):
    from fastapi.testclient import TestClient
    from app.downloader.livedb.repository import LiveStreamRepository
    from app.main import app
    from app.services import training_service as TS

    rows = [{"id": "1", "category": "Pelabuhan", "location": "Pel. Merak", "video_id": "aaaaaaaaaaa", "url_valid": True,
             "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "video_title": "Merak"},
            {"id": "2", "category": "Terminal", "location": "Terminal Pulogebang", "video_id": "bbbbbbbbbbb",
             "url_valid": True, "url": "https://www.youtube.com/watch?v=bbbbbbbbbbb", "video_title": "Pulogebang"}]
    monkeypatch.setattr(LiveStreamRepository, "streams",
                        lambda self, *a, **k: {"items": [dict(r) for r in rows], "count": 2, "truncated": False, "limit": 500})
    mgr = app.state.downloader.livedb
    monkeypatch.setattr(mgr, "status", lambda: {"state": "connected", "message": None})
    monkeypatch.setattr(TS, "_schedule", lambda *a: None)
    c = TestClient(app)
    r = c.get("/api/training/livedb/streams", params={"template_code": "pelabuhan"}).json()
    assert [x["id"] for x in r["items"]] == ["1"] and r["total"] == 2 and not r["items"][0]["added"]
    r = c.get("/api/training/livedb/streams", params={"template_code": "pelabuhan", "only_match": False}).json()
    assert [x["template_guess"] for x in r["items"]] == ["pelabuhan", "terminal"]
    add = c.post("/api/training/videos/youtube", json={"template_code": "pelabuhan",
                                                         "items": [{"url": rows[0]["url"], "source_ref": "1"}]})
    assert add.status_code == 200 and len(add.json()["added"]) == 1
    r = c.get("/api/training/livedb/streams", params={"template_code": "pelabuhan"}).json()
    assert r["items"][0]["added"]
    monkeypatch.setattr(LiveStreamRepository, "locations", lambda self: [
        {"id": 5, "name": "Pel. Merak", "category": "Pelabuhan", "order": 1},
        {"id": 9, "name": "Terminal Pulogebang", "category": "Terminal", "order": 2}])
    seen = {}
    monkeypatch.setattr(LiveStreamRepository, "streams", lambda self, start, end, location_id, limit: (
        seen.update(loc=location_id), {"items": [dict(rows[0])], "count": 1, "truncated": False, "limit": 500})[1])
    locs = c.get("/api/training/livedb/locations", params={"template_code": "pelabuhan"}).json()["locations"]
    assert [(x["id"], x["matches"]) for x in locs] == [(5, True), (9, False)]
    c.get("/api/training/livedb/streams", params={"template_code": "pelabuhan", "location_id": 5})
    assert seen["loc"] == 5
    monkeypatch.setattr(mgr, "status", lambda: {"state": "disconnected", "message": "belum terhubung"})
    r = c.get("/api/training/livedb/streams", params={"template_code": "pelabuhan"}).json()
    assert r["items"] == [] and r["connection"]["state"] == "disconnected"
    assert c.get("/api/training/livedb/locations", params={"template_code": "pelabuhan"}).json() == {"locations": []}
