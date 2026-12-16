"""Training AI pengenalan titik pemantauan per jenis simpul (template).

Alur (umum per jenis simpul, tanpa nama lokasi spesifik):
1. Operator memilih jenis simpul dan menambahkan video penerbangan (minimal ``MIN_VIDEOS`` video):
   unggah file, path lokal, kandidat terverifikasi, atau langsung dari database video live streaming
   (Drone Downloader). Video dari database dapat langsung ditandai lewat pemutar YouTube, sementara
   file-nya diunduh (resolusi rendah) di latar belakang untuk ekstraksi fitur.
2. Pada setiap video, operator menandai bagian (awal–akhir) untuk setiap titik alur pemantauan
   (Home Point tidak dilatih). Video berstatus "lengkap" bila semua titik sudah ditandai.
3. Fitur visual setiap bagian diekstrak di latar belakang (``point_model.frame_descriptor``).
4. Bila jumlah video lengkap >= ``MIN_VIDEOS``, model dapat dilatih. Akurasi diukur dengan validasi
   silang per video (video yang diuji tidak pernah ikut dilatih pada fold tersebut).
5. Hasil training diekspor menjadi file config AI (JSON) di ``data/models/point_classifiers`` dan
   didaftarkan + diaktifkan pada Model AI. Analisis video berikutnya langsung memakai model ini.
"""
from __future__ import annotations

import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

import numpy as np

from ..core.config import VIDEO_EXTENSIONS, paths
from ..core.logging_setup import get_logger
from ..core.templates_config import get_template
from ..database import db
from . import point_model, video_service

log = get_logger("training")

MIN_VIDEOS = 30
FRAMES_PER_SECTION = 40
VIDEO_STATUS = {"queued": "Menunggu", "downloading": "Mengunduh dari YouTube", "probing": "Membaca video",
                "ready": "Siap", "failed": "Gagal"}
DOWNLOAD_QUALITY = 480  # cukup untuk fitur (lebar 160 px) & langsung dapat diputar di browser
SECTION_STATUS = {"queued": "Menunggu", "extracting": "Ekstraksi fitur", "ready": "Siap", "failed": "Gagal"}

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="training")
_dl_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="training-dl")
_cancel: dict[int, threading.Event] = {}
_lock = threading.Lock()
_active: set[tuple[str, int]] = set()
_clf_cache: dict = {}


class NotFound(Exception):
    pass


def _dir(*parts: str) -> Path:
    p = paths.models.joinpath("training", *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_dir() -> Path:
    p = paths.models / "point_classifiers"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _template(code: str) -> dict:
    t = get_template(code or "")
    if not t:
        raise ValueError(f"Jenis simpul '{code}' tidak dikenal.")
    return t


def monitoring_points(template: dict) -> list[dict]:
    return [p for p in template["points"] if p["code"] != "H"]


# ====================================================================== video latih
def _video_public(v: dict, sections: list[dict] | None = None) -> dict:
    v = dict(v)
    t = get_template(v["template_code"]) or {"points": []}
    codes = [p["code"] for p in monitoring_points(t)]
    secs = sections if sections is not None else db.query(
        "SELECT * FROM training_sections WHERE video_id=? ORDER BY t_start", (v["id"],))
    v["sections"] = [_section_public(s) for s in secs]
    marked = {s["point_code"] for s in secs}
    ready = {s["point_code"] for s in secs if s["status"] == "ready"}
    v["points_marked"] = len(marked & set(codes))
    v["points_total"] = len(codes)
    v["missing_points"] = [c for c in codes if c not in marked]
    v["complete"] = bool(codes) and set(codes) <= ready
    v["status_label"] = VIDEO_STATUS.get(v["status"], v["status"])
    v["has_proxy"] = bool(v.get("proxy_path"))
    v["has_file"] = v["status"] == "ready"
    return v


def _section_public(s: dict) -> dict:
    s = dict(s)
    s.pop("features_path", None)
    s["status_label"] = SECTION_STATUS.get(s["status"], s["status"])
    return s


def get_video(vid: int) -> dict:
    v = db.get("training_videos", vid)
    if not v:
        raise NotFound(f"Video latih {vid} tidak ditemukan")
    return v


def video_detail(vid: int) -> dict:
    return _video_public(get_video(vid))


def list_videos(template_code: str) -> list[dict]:
    vids = db.query("SELECT * FROM training_videos WHERE template_code=? ORDER BY id", (template_code,))
    secs = db.query("""SELECT s.* FROM training_sections s JOIN training_videos v ON v.id = s.video_id
                       WHERE v.template_code=? ORDER BY s.t_start""", (template_code,))
    by: dict[int, list] = {}
    for s in secs:
        by.setdefault(s["video_id"], []).append(s)
    return [_video_public(v, by.get(v["id"], [])) for v in vids]


def _insert_video(template_code: str, filename: str, path: str, uploaded: bool, origin: str = "manual",
                  source_video_id: int | None = None) -> int:
    vid = db.insert("training_videos", {
        "template_code": template_code, "filename": filename, "path": path, "is_uploaded": int(uploaded),
        "origin": origin, "source_video_id": source_video_id, "status": "queued", "created_at": db.now_iso()})
    _schedule("video", vid)
    return vid


def add_uploaded(template_code: str, files: list[tuple[str, BinaryIO]]) -> list[dict]:
    _template(template_code)
    if not files:
        raise ValueError("Tidak ada file yang dipilih.")
    bad = [f for f, _ in files if Path(f).suffix.lower() not in VIDEO_EXTENSIONS]
    if bad:
        raise ValueError(f"Format file tidak didukung: {', '.join(bad)}")
    dest = _dir("videos", template_code)
    out = []
    for fname, fobj in files:
        safe = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in Path(fname).name) or "video.mp4"
        dst, i = dest / safe, 1
        while dst.exists():
            dst = dest / f"{Path(safe).stem}_{i:02d}{Path(safe).suffix}"
            i += 1
        with open(dst, "wb") as fh:
            shutil.copyfileobj(fobj, fh, length=8 * 1024 * 1024)
        out.append(video_detail(_insert_video(template_code, fname, str(dst), True)))
    return out


def add_paths(template_code: str, local_paths: list[str]) -> list[dict]:
    _template(template_code)
    local_paths = [p.strip().strip('"') for p in local_paths if p and p.strip()]
    if not local_paths:
        raise ValueError("Daftar path kosong.")
    bad = [p for p in local_paths if Path(p).suffix.lower() not in VIDEO_EXTENSIONS]
    if bad:
        raise ValueError(f"Format file tidak didukung: {', '.join(bad)}")
    missing = [p for p in local_paths if not Path(p).is_file()]
    if missing:
        raise ValueError(f"File tidak ditemukan: {', '.join(missing[:5])}")
    return [video_detail(_insert_video(template_code, Path(p).name, p, False)) for p in local_paths]


def add_youtube(template_code: str, items: list[dict]) -> dict:
    """Tambah video latih dari link YouTube (database live streaming Drone Downloader).

    ``items`` = [{"url", "title"?, "source_ref"?}]. Video yang sama (ID YouTube) untuk jenis simpul yang
    sama tidak ditambahkan dua kali. File diunduh di latar belakang; penandaan titik dapat langsung
    dilakukan lewat pemutar YouTube."""
    from ..downloader.urls import check_youtube_url
    _template(template_code)
    if not items:
        raise ValueError("Tidak ada video yang dipilih.")
    have = {r["youtube_id"] for r in db.query(
        "SELECT youtube_id FROM training_videos WHERE template_code=? AND youtube_id IS NOT NULL", (template_code,))}
    added, skipped, invalid = [], 0, []
    for it in items:
        chk = check_youtube_url(str(it.get("url") or "").strip())
        if not chk.valid or not chk.video_id:
            invalid.append(str(it.get("url") or "")[:120])
            continue
        if chk.video_id in have:
            skipped += 1
            continue
        have.add(chk.video_id)
        title = (str(it.get("title") or "").strip() or f"YouTube {chk.video_id}")[:300]
        vid = db.insert("training_videos", {
            "template_code": template_code, "filename": title, "path": "", "is_uploaded": 1, "origin": "livedb",
            "source_url": chk.normalized, "youtube_id": chk.video_id, "title": title,
            "source_ref": str(it["source_ref"]) if it.get("source_ref") is not None else None,
            "status": "queued", "progress": 0.0, "created_at": db.now_iso()})
        _schedule("download", vid)
        added.append(video_detail(vid))
    return {"added": added, "skipped": skipped, "invalid": invalid}


def youtube_ids(template_code: str) -> set[str]:
    return {r["youtube_id"] for r in db.query(
        "SELECT youtube_id FROM training_videos WHERE template_code=? AND youtube_id IS NOT NULL", (template_code,))}


def import_verified_candidates(template_code: str) -> dict:
    """Video sumber yang kandidatnya sudah DIVERIFIKASI operator dijadikan video latih; bagian tiap titik
    diambil dari kandidat terverifikasi (lintasan pergi diutamakan, kualitas tertinggi)."""
    t = _template(template_code)
    codes = {p["code"] for p in monitoring_points(t)}
    rows = db.query(
        """SELECT c.*, v.path, v.filename, v.duration AS v_duration, v.template_code AS v_tmpl,
                  b.template_code AS b_tmpl
           FROM candidate_segments c JOIN source_videos v ON v.id = c.video_id
           LEFT JOIN batch_jobs b ON b.id = v.batch_id
           WHERE c.deleted = 0 AND c.verified = 1""")
    have = {r["source_video_id"] for r in db.query(
        "SELECT source_video_id FROM training_videos WHERE source_video_id IS NOT NULL AND template_code=?",
        (template_code,))}
    by_video: dict[int, list] = {}
    for r in rows:
        tmpl = r["v_tmpl"] if get_template(r["v_tmpl"] or "") else r["b_tmpl"]
        if tmpl == template_code and r["point_code"] in codes:
            by_video.setdefault(r["video_id"], []).append(r)
    added = skipped = 0
    for svid, cands in by_video.items():
        first = cands[0]
        if svid in have or not first["path"] or not Path(first["path"]).is_file():
            skipped += 1
            continue
        vid = _insert_video(template_code, first["filename"], first["path"], False, "candidate", svid)
        best: dict[str, dict] = {}
        for c in sorted(cands, key=lambda c: (c["direction"] != "return", c.get("quality_score") or 0), reverse=True):
            if c["point_code"] in best:
                continue
            if any(min(c["t_end"], o["t_end"]) - max(c["t_start"], o["t_start"]) > 0 for o in best.values()):
                continue
            best[c["point_code"]] = c
        for code, c in best.items():
            _upsert_section(vid, code, float(c["t_start"]), float(c["t_end"]), schedule=False)
        added += 1
    return {"added": added, "skipped": skipped}


def delete_video(vid: int) -> None:
    v = get_video(vid)
    ev = _cancel.get(vid)
    if ev:
        ev.set()  # hentikan unduhan yang sedang berjalan
    secs = db.query("SELECT features_path FROM training_sections WHERE video_id=?", (vid,))
    db.execute("DELETE FROM training_sections WHERE video_id=?", (vid,))
    db.execute("DELETE FROM training_videos WHERE id=?", (vid,))
    files = [s["features_path"] for s in secs] + [v.get("proxy_path")] + ([v["path"]] if v["is_uploaded"] else [])
    for p in files:
        if p:
            _unlink_retry(Path(p))


def _unlink_retry(p: Path, tries: int = 20, delay: float = 0.1) -> bool:
    """Hapus file; di Windows file video bisa masih terkunci sesaat oleh decoder yang baru ditutup."""
    import time as _t
    for i in range(tries):
        try:
            p.unlink(missing_ok=True)
            return True
        except PermissionError:
            _t.sleep(delay)
        except OSError:
            return False
    log.warning("File %s tidak dapat dihapus (masih dipakai proses lain).", p)
    return False


def stream_path(vid: int) -> str:
    v = get_video(vid)
    if not v.get("path"):
        raise NotFound("File video belum tersedia (masih diunduh).")
    return v["proxy_path"] if v.get("proxy_path") and Path(v["proxy_path"]).is_file() else v["path"]


# ====================================================================== bagian titik
def _upsert_section(vid: int, point_code: str, a: float, b: float, schedule: bool = True) -> int:
    ex = db.query_one("SELECT * FROM training_sections WHERE video_id=? AND point_code=?", (vid, point_code))
    if ex:
        if (ex["t_start"], ex["t_end"]) != (a, b) or ex["status"] == "failed":
            db.update("training_sections", ex["id"], {"t_start": a, "t_end": b, "status": "queued", "error": None,
                                                      "updated_at": db.now_iso()})
        sid = ex["id"]
    else:
        sid = db.insert("training_sections", {"video_id": vid, "point_code": point_code, "t_start": a, "t_end": b,
                                              "status": "queued", "created_at": db.now_iso()})
    v = db.get("training_videos", vid)
    if (schedule or (v and v["status"] == "ready")) and db.get("training_sections", sid)["status"] == "queued":
        _schedule("section", sid)
    return sid


def set_section(vid: int, point_code: str, t_start, t_end) -> dict:
    v = get_video(vid)
    t = _template(v["template_code"])
    if point_code not in {p["code"] for p in monitoring_points(t)}:
        raise ValueError(f"Titik '{point_code}' tidak ada pada {t['name']} (Home Point tidak dilatih).")
    if t_start in (None, "") or t_end in (None, ""):
        raise ValueError("Isi awal dan akhir bagian titik.")
    a, b = round(float(t_start), 3), round(float(t_end), 3)
    if a < 0 or b - a < 1.0:
        raise ValueError("Bagian titik minimal 1 detik (akhir harus setelah awal).")
    if v.get("duration") and b > v["duration"] + 0.05:
        raise ValueError(f"Akhir bagian melebihi durasi video ({v['duration']:.1f} dtk).")
    for o in db.query("SELECT * FROM training_sections WHERE video_id=? AND point_code<>?", (vid, point_code)):
        if min(b, o["t_end"]) - max(a, o["t_start"]) > 0.25:
            raise ValueError(f"Bagian tumpang tindih dengan bagian titik {o['point_code']}; "
                             "setiap detik video hanya boleh milik satu titik.")
    _upsert_section(vid, point_code, a, b, schedule=v["status"] == "ready")
    return video_detail(vid)


def delete_section(vid: int, point_code: str) -> dict:
    get_video(vid)
    s = db.query_one("SELECT * FROM training_sections WHERE video_id=? AND point_code=?", (vid, point_code))
    if s:
        db.execute("DELETE FROM training_sections WHERE id=?", (s["id"],))
        if s.get("features_path"):
            Path(s["features_path"]).unlink(missing_ok=True)
    return video_detail(vid)


def retry_video(vid: int) -> dict:
    v = get_video(vid)
    if v["status"] == "failed":
        db.update("training_videos", vid, {"status": "queued", "error": None})
        need_dl = v.get("origin") == "livedb" and not (v.get("path") and Path(v["path"]).is_file())
        _schedule("download" if need_dl else "video", vid)
    for s in db.query("SELECT id FROM training_sections WHERE video_id=? AND status='failed'", (vid,)):
        db.update("training_sections", s["id"], {"status": "queued", "error": None})
        _schedule("section", s["id"])
    return video_detail(vid)


# ====================================================================== pekerjaan latar belakang
def _schedule(kind: str, rid: int) -> None:
    with _lock:
        if (kind, rid) in _active:
            return
        _active.add((kind, rid))
    (_dl_executor if kind == "download" else _executor).submit(_job, kind, rid)


def resume_pending() -> int:
    """Dipanggil saat aplikasi mulai: lanjutkan pembacaan video / ekstraksi yang belum selesai."""
    n = 0
    for r in db.query("SELECT id, origin, path FROM training_videos WHERE status IN ('queued','downloading','probing')"):
        need_dl = r["origin"] == "livedb" and not (r["path"] and Path(r["path"]).is_file())
        _schedule("download" if need_dl else "video", r["id"])
        n += 1
    for r in db.query("""SELECT s.id FROM training_sections s JOIN training_videos v ON v.id = s.video_id
                         WHERE s.status IN ('queued','extracting') AND v.status='ready'"""):
        _schedule("section", r["id"])
        n += 1
    return n


def _job(kind: str, rid: int) -> None:
    try:
        if kind == "download":
            _download_video(rid)
        elif kind == "video":
            _probe_video(rid)
        else:
            _extract_section(rid)
    finally:
        with _lock:
            _active.discard((kind, rid))
        db.close_thread_conn()


def _make_downloader():
    """Pengunduh YouTube (dapat diganti saat pengujian)."""
    from ..downloader.config import settings as dl_settings
    from ..downloader.ytdlp import YtDlpDownloader
    return YtDlpDownloader(dl_settings.ffmpeg_location)


def _download_video(vid: int) -> None:
    from ..downloader.ytdlp import DownloadCancelledError
    v = db.get("training_videos", vid)
    if not v:
        return
    ev = threading.Event()
    _cancel[vid] = ev
    last = {"t": 0.0}

    def on_progress(info) -> None:
        import time as _t
        now = _t.monotonic()
        if info.percent is None or now - last["t"] < 1.0:
            return
        last["t"] = now
        if db.get("training_videos", vid):
            db.update("training_videos", vid, {"progress": round(float(info.percent) / 100.0, 3)})

    try:
        db.update("training_videos", vid, {"status": "downloading", "error": None, "progress": 0.0})
        quality = int(db.get_settings().get("training_download_quality", DOWNLOAD_QUALITY) or DOWNLOAD_QUALITY)
        res = _make_downloader().download(v["source_url"], _dir("youtube", v["template_code"]),
                                          f"yt_{v['youtube_id']}", quality, on_progress, ev)
        if not db.get("training_videos", vid):  # dihapus saat mengunduh
            Path(res.path).unlink(missing_ok=True)
            return
        upd = {"path": str(res.path), "progress": 1.0, "status": "queued", "updated_at": db.now_iso()}
        if res.title and v.get("filename", "").startswith("YouTube "):
            upd["filename"] = upd["title"] = res.title[:300]
        db.update("training_videos", vid, upd)
    except DownloadCancelledError:
        return
    except Exception as e:  # noqa: BLE001 - DownloadFailedError, jaringan, dsb.
        log.warning("Unduh video latih %s gagal: %s", vid, e)
        if db.get("training_videos", vid):
            db.update("training_videos", vid, {"status": "failed", "error": str(e)[:500], "updated_at": db.now_iso()})
        return
    finally:
        _cancel.pop(vid, None)
    _probe_video(vid)


def _probe_video(vid: int) -> None:
    v = db.get("training_videos", vid)
    if not v:
        return
    try:
        db.update("training_videos", vid, {"status": "probing", "error": None})
        meta = video_service.probe(v["path"])
        upd = {"duration": meta["duration"], "width": meta["width"], "height": meta["height"], "codec": meta["codec"]}
        st = db.get_settings()
        if st.get("generate_preview_proxy", True) and (meta.get("codec") != "h264" or (meta.get("height") or 0) > 1080):
            try:  # proxy agar video dapat diputar di browser saat menandai bagian titik
                upd["proxy_path"] = video_service.make_proxy(v["path"], str(_dir("proxy") / f"{vid}.mp4"),
                                                             int(st.get("proxy_height", 480)), "libx264")
            except Exception as e:  # noqa: BLE001
                log.warning("Proxy video latih %s gagal: %s", vid, e)
        upd.update({"status": "ready", "updated_at": db.now_iso()})
        if db.get("training_videos", vid):
            db.update("training_videos", vid, upd)
            for s in db.query("SELECT id FROM training_sections WHERE video_id=? AND status='queued'", (vid,)):
                _schedule("section", s["id"])
    except Exception as e:  # noqa: BLE001
        log.warning("Video latih %s gagal dibaca: %s", vid, e)
        if db.get("training_videos", vid):
            db.update("training_videos", vid, {"status": "failed", "error": str(e)[:500], "updated_at": db.now_iso()})


def extract_features(path: str, t_start: float, t_end: float, duration: float | None) -> np.ndarray:
    a = max(0.0, t_start)
    b = min(duration, t_end) if duration else t_end
    if b - a < 0.5:
        raise RuntimeError("Bagian titik berada di luar durasi video.")
    fps = float(np.clip(FRAMES_PER_SECTION / (b - a), 0.2, 4.0))
    feats = []
    frames = video_service.iter_frames(path, fps, 160)
    try:
        for t, frame in frames:
            if t < a:
                continue
            if t > b:
                break
            feats.append(point_model.frame_descriptor(frame))
    finally:
        frames.close()  # tutup file video segera (Windows mengunci file yang masih terbuka)
    if len(feats) < 3:
        raise RuntimeError("Frame bagian ini tidak dapat dibaca (file rusak, codec tidak didukung, atau terlalu pendek).")
    return np.stack(feats).astype(np.float32)


def _extract_section(sid: int) -> None:
    s = db.get("training_sections", sid)
    if not s:
        return
    v = db.get("training_videos", s["video_id"])
    if not v or v["status"] != "ready":
        return  # diekstrak setelah video selesai dibaca
    try:
        db.update("training_sections", sid, {"status": "extracting", "error": None})
        a, b = s["t_start"], s["t_end"]
        X = extract_features(v["path"], a, b, v.get("duration"))
        cur = db.get("training_sections", sid)
        if not cur or (cur["t_start"], cur["t_end"]) != (a, b):
            if cur:
                _schedule_later(sid)
            return
        fp = _dir("features") / f"{sid}.npy"
        np.save(fp, X)
        db.update("training_sections", sid, {"status": "ready", "frame_count": int(len(X)),
                                             "features_path": str(fp), "updated_at": db.now_iso()})
    except Exception as e:  # noqa: BLE001
        log.warning("Ekstraksi bagian titik %s gagal: %s", sid, e)
        if db.get("training_sections", sid):
            db.update("training_sections", sid, {"status": "failed", "error": str(e)[:500], "updated_at": db.now_iso()})


def _schedule_later(sid: int) -> None:
    """Rentang berubah saat ekstraksi berjalan: jadwalkan ulang setelah pekerjaan ini selesai."""
    def again():
        with _lock:
            _active.discard(("section", sid))
        db.update("training_sections", sid, {"status": "queued"})
        _schedule("section", sid)
    threading.Timer(0.05, again).start()


# ====================================================================== ringkasan
def overview(template_code: str) -> dict:
    t = _template(template_code)
    vids = list_videos(template_code)
    complete = sum(1 for v in vids if v["complete"])
    points = []
    for p in monitoring_points(t):
        secs = [s for v in vids for s in v["sections"] if s["point_code"] == p["code"]]
        points.append({"code": p["code"], "name": p["name"], "description": p["description"],
                       "marked": len(secs), "ready": sum(1 for s in secs if s["status"] == "ready")})
    pending = any(v["status"] in ("queued", "downloading", "probing") for v in vids) or \
        any(s["status"] in ("queued", "extracting") for v in vids for s in v["sections"])
    # pemrosesan yang sebentar lagi selesai (unduhan panjang tidak menghalangi training)
    processing = any(v["status"] in ("probing",) for v in vids) or \
        any(s["status"] in ("queued", "extracting") for v in vids if v["status"] == "ready" for s in v["sections"])
    downloading = sum(1 for v in vids if v["status"] in ("queued", "downloading") and v.get("origin") == "livedb")
    blockers = []
    if complete < MIN_VIDEOS:
        blockers.append(f"Baru {complete}/{MIN_VIDEOS} video lengkap (semua titik sudah ditandai dan siap).")
    return {"template": {"code": t["code"], "name": t["name"], "location_type": t["location_type"]},
            "min_videos": MIN_VIDEOS, "points": points, "videos_total": len(vids), "videos_complete": complete,
            "needed": max(0, MIN_VIDEOS - complete), "pending": pending,
            "processing": processing, "downloading": downloading,
            "ready_to_train": not blockers, "blockers": blockers,
            "models": list_models(template_code), "active_model": active_config(template_code)}


# ====================================================================== training
def train(template_code: str) -> dict:
    t = _template(template_code)
    classes = [p["code"] for p in monitoring_points(t)]
    ov = overview(template_code)
    if not ov["ready_to_train"]:
        raise ValueError(f"Data latih belum cukup (minimal {MIN_VIDEOS} video lengkap): " + "; ".join(ov["blockers"]))
    rows = db.query("""SELECT s.* FROM training_sections s JOIN training_videos v ON v.id = s.video_id
                       WHERE v.template_code=? AND s.status='ready' ORDER BY s.video_id, s.t_start""",
                    (template_code,))
    samples = []
    for r in rows:
        if r["point_code"] in classes and r.get("features_path") and Path(r["features_path"]).is_file():
            samples.append((np.load(r["features_path"]), classes.index(r["point_code"]), r["video_id"]))
    counts = {c: sum(1 for smp in samples if classes[smp[1]] == c) for c in classes}
    if any(n == 0 for n in counts.values()):
        raise ValueError("Ada titik tanpa bagian siap; periksa video latih.")
    metrics = point_model.cross_validate(samples, len(classes))
    X = np.concatenate([smp[0] for smp in samples])
    y = np.concatenate([np.full(len(smp[0]), smp[1]) for smp in samples])
    params = point_model.train_classifier(X, y, len(classes))
    version = int(db.scalar("SELECT COALESCE(MAX(version),0) FROM training_models WHERE template_code=?",
                            (template_code,)) or 0) + 1
    n_videos = len({smp[2] for smp in samples})
    cfg = point_model.build_config(params, t, classes, metrics, {
        "version": version, "trained_at": db.now_iso(), "video_count": n_videos, "section_counts": counts,
        "frame_count": int(len(X)), "min_videos": MIN_VIDEOS})
    params_path = _dir("models") / f"{template_code}_v{version}.json"
    params_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    mid = db.insert("training_models", {
        "template_code": template_code, "version": version, "sample_count": n_videos,
        "frame_count": int(len(X)), "counts_json": counts, "metrics_json": metrics,
        "params_path": str(params_path), "created_at": db.now_iso()})
    log.info("Model titik %s v%s dilatih: %s video, akurasi %.2f", template_code, version, n_videos,
             metrics.get("video_accuracy") or 0)
    return get_model(mid)


def _model_public(m: dict) -> dict:
    m = dict(m)
    t = get_template(m["template_code"]) or {}
    m["template_name"] = t.get("name", m["template_code"])
    m["point_names"] = {p["code"]: p["name"] for p in t.get("points", [])}
    cfg = db.get("model_configurations", m["model_config_id"]) if m.get("model_config_id") else None
    m["active"] = bool(cfg and cfg["enabled"])
    m["exported"] = bool(m.get("config_path"))
    return m


def get_model(mid: int) -> dict:
    m = db.get("training_models", mid)
    if not m:
        raise NotFound(f"Model training {mid} tidak ditemukan")
    return _model_public(m)


def list_models(template_code: str | None = None) -> list[dict]:
    sql, params = "SELECT * FROM training_models", []
    if template_code:
        sql += " WHERE template_code=?"
        params.append(template_code)
    return [_model_public(m) for m in db.query(sql + " ORDER BY id DESC", params)]


def delete_model(mid: int) -> None:
    m = get_model(mid)
    if m["active"]:
        raise ValueError("Model sedang aktif di Model AI. Nonaktifkan dulu sebelum menghapus.")
    db.execute("DELETE FROM training_models WHERE id=?", (mid,))
    try:
        Path(m["params_path"]).unlink(missing_ok=True)
    except OSError:
        pass


# ====================================================================== ekspor ke config AI
def register_config(path: str, activate: bool = True) -> dict:
    """Daftarkan file config AI pengenalan titik ke Model AI (dipakai juga untuk impor file)."""
    clf = point_model.PointClassifier.load(path)  # validasi isi
    cfg = clf.cfg
    params = {"template_code": clf.template_code, "version": cfg.get("version"),
              "video_accuracy": clf.accuracy, "classes": clf.classes}
    existing = db.query_one("SELECT * FROM model_configurations WHERE kind='point_classifier' AND path=?", (str(path),))
    if activate:
        _deactivate_template(clf.template_code)
    if existing:
        db.update("model_configurations", existing["id"], {"enabled": int(activate) or existing["enabled"],
                                                           "params_json": params})
        return db.get("model_configurations", existing["id"])
    mid = db.insert("model_configurations", {
        "kind": "point_classifier", "name": f"Pengenalan titik — {clf.name}", "path": str(path),
        "enabled": int(activate), "params_json": params, "validated": int(clf.accuracy is not None),
        "created_at": db.now_iso()})
    return db.get("model_configurations", mid)


def _deactivate_template(template_code: str | None) -> None:
    for c in db.query("SELECT * FROM model_configurations WHERE kind='point_classifier' AND enabled=1"):
        if (c.get("params") or {}).get("template_code") == template_code:
            db.update("model_configurations", c["id"], {"enabled": 0})


def export_model(mid: int, activate: bool = True) -> dict:
    m = get_model(mid)
    src = Path(m["params_path"])
    if not src.is_file():
        raise ValueError("File hasil training tidak ditemukan.")
    dst = config_dir() / f"titik_{m['template_code']}_v{m['version']}.json"
    shutil.copyfile(src, dst)
    cfg = register_config(str(dst), activate)
    db.update("training_models", mid, {"config_path": str(dst), "model_config_id": cfg["id"],
                                       "exported_at": db.now_iso()})
    return {"model": get_model(mid), "config": cfg, "path": str(dst)}


def active_config(template_code: str) -> dict | None:
    for c in db.query("SELECT * FROM model_configurations WHERE kind='point_classifier' AND enabled=1 ORDER BY id DESC"):
        if (c.get("params") or {}).get("template_code") == template_code:
            return c
    return None


def load_active_classifier(template_code: str) -> point_model.PointClassifier | None:
    """Model pengenalan titik aktif untuk jenis simpul (dipakai worker analisis). None bila tidak ada."""
    cfg = active_config(template_code)
    if not cfg or not cfg.get("path") or not Path(cfg["path"]).is_file():
        return None
    key = (cfg["path"], Path(cfg["path"]).stat().st_mtime)
    with _lock:
        if _clf_cache.get(template_code, (None,))[0] != key:
            try:
                _clf_cache[template_code] = (key, point_model.PointClassifier.load(cfg["path"]))
            except Exception as e:  # noqa: BLE001
                log.warning("Config AI titik %s tidak dapat dimuat: %s", cfg["path"], e)
                return None
        return _clf_cache[template_code][1]
