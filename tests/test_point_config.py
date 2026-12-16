"""Model pengenalan titik: model, segmentasi berurutan, dan pemuatan config AI (hasil training manual)."""
import json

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


def _section_features(path, a, b):
    from app.services import video_service
    feats = []
    frames = video_service.iter_frames(path, 4.0, 160)
    try:
        for t, frame in frames:
            if t < a:
                continue
            if t > b:
                break
            feats.append(PM.frame_descriptor(frame))
    finally:
        frames.close()
    return np.stack(feats).astype(np.float32)


def _trained_config(video: str) -> dict:
    """Simulasi training manual di luar aplikasi: 3 titik terminal = 3 bagian 8 dtk."""
    from app.core.templates_config import get_template
    t = get_template("terminal")
    classes = ["1", "2", "3"]
    samples = [(_section_features(video, base + 0.5, base + 7.5), k) for k, base in enumerate((0.0, 8.0, 16.0))]
    X = np.concatenate([s[0] for s in samples])
    y = np.concatenate([np.full(len(s[0]), s[1]) for s in samples])
    params = PM.train_classifier(X, y, len(classes))
    return PM.build_config(params, t, classes, {"video_accuracy": 1.0}, {"version": 1})


def test_import_config_and_use_in_analysis(project, assets, worker, tmp_path):
    from app.database import db
    from app.services import batch_service as B, point_config_service as PC
    from tests.conftest import wait_batch
    vid = str(assets["oneway"])
    cfg_path = tmp_path / "titik_terminal_v1.json"
    cfg_path.write_text(json.dumps(_trained_config(vid)), encoding="utf-8")

    bad = tmp_path / "bukan_config.json"
    bad.write_text(json.dumps({"format": "lain"}), encoding="utf-8")
    with pytest.raises(ValueError):
        PC.register_config(str(bad))

    c = PC.register_config(str(cfg_path))
    assert c["kind"] == "point_classifier" and c["enabled"] == 1
    assert PC.load_active_classifier("terminal") is not None
    assert PC.load_active_classifier("pelabuhan") is None

    bt = B.create_batch(project["id"], None, 30, "outbound", 1)
    B.add_local_paths(bt["id"], [vid])
    B.start_batch(bt["id"])
    wait_batch(bt["id"])
    job = db.query_one("SELECT * FROM analysis_jobs WHERE status='done' ORDER BY id DESC LIMIT 1")
    r = job["result"]
    assert "model terlatih" in r["point_identification"]
    zones = [z for z in r["zones"] if z["point_code"] != "H"]
    assert [z["point_code"] for z in zones] == ["1", "2", "3"]


def test_point_config_api_upload_and_path(env, tmp_path, monkeypatch):
    monkeypatch.setenv("ADT_DISABLE_WORKER", "1")
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.templates_config import get_template
    rng = np.random.default_rng(3)
    params = {"mean": np.zeros(PM.FEATURE_DIM), "std": np.ones(PM.FEATURE_DIM),
              "W": rng.normal(0, 1, (PM.FEATURE_DIM, 3)), "b": np.zeros(3)}
    cfg = PM.build_config(params, get_template("terminal"), ["1", "2", "3"], {"video_accuracy": 0.9}, {"version": 2})
    raw = json.dumps(cfg).encode()
    with TestClient(app) as cl:
        r = cl.post("/api/models/point-config/upload", files={"file": ("model titik.json", raw, "application/json")})
        assert r.status_code == 200, r.text
        assert r.json()["enabled"] == 1 and r.json()["params"]["template_code"] == "terminal"
        r = cl.post("/api/models/point-config/upload", files={"file": ("rusak.json", b"{bukan json", "application/json")})
        assert r.status_code == 400
        p = tmp_path / "cfg.json"
        p.write_bytes(raw)
        r = cl.post("/api/models/point-config/import", json={"path": str(p)})
        assert r.status_code == 200
        pts = [m for m in cl.get("/api/models").json()["configurations"] if m["kind"] == "point_classifier"]
        assert len(pts) == 2 and sum(m["enabled"] for m in pts) == 1   # satu model aktif per jenis simpul
        assert cl.get("/api/training/videos?template_code=terminal").status_code == 404


def test_generic_model_upload_json_onnx_and_reject(env, tmp_path, monkeypatch):
    """Unggah dari Pengaturan: .json -> config titik, .onnx -> detektor, format lain ditolak."""
    import cv2
    monkeypatch.setenv("ADT_DISABLE_WORKER", "1")
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.templates_config import get_template
    rng = np.random.default_rng(5)
    params = {"mean": np.zeros(PM.FEATURE_DIM), "std": np.ones(PM.FEATURE_DIM),
              "W": rng.normal(0, 1, (PM.FEATURE_DIM, 2)), "b": np.zeros(2)}
    cfg = PM.build_config(params, get_template("jalan_tol"), ["1", "2"], {}, {"version": 1})
    with TestClient(app) as cl:
        r = cl.post("/api/models/upload", files={"file": ("tol.json", json.dumps(cfg).encode(), "application/json")})
        assert r.status_code == 200, r.text
        assert r.json()["type"] == "point_config" and r.json()["model"]["enabled"] == 1
        r = cl.post("/api/models/upload", files={"file": ("rusak.onnx", b"bukan onnx", "application/octet-stream")})
        assert r.status_code == 400 and "ONNX" in r.json()["detail"]
        from app.core.config import paths
        assert not list(paths.models.glob("*.onnx")) and not list(paths.models.glob(".*.upload"))
        r = cl.post("/api/models/upload", files={"file": ("model.pt", b"x", "application/octet-stream")})
        assert r.status_code == 400 and ".pt" in r.json()["detail"]
