"""Jembatan Drone Video Downloader -> Drone Video Trimmer.

Hasil unduhan beserta informasi parsing laporan (lokasi, tanggal, waktu, kondisi
lalin) dibaca langsung dari riwayat batch downloader atau dari manifest
``_info_video_drone.json`` di folder video, sehingga operator tidak perlu mengisi
informasi video satu per satu di Trimmer.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..core.config import FINAL_DURATIONS, MAX_BATCH_VIDEOS, TRIP_MODES, VIDEO_EXTENSIONS
from ..core.logging_setup import get_logger
from ..database import db
from ..downloader.manifest import MANIFEST_NAME, guess_from_filename, read_manifest
from . import batch_service
from .timeline_service import NotFound, ValidationError

_OK = {"success", "skipped"}
AUTO_PROJECT_NAME = "Pemantauan Video Drone"

log = get_logger("integration")


def _video_entry(path: str | None, info: dict, **extra) -> dict:
    exists = bool(path and os.path.isfile(path))
    return {
        "path": path,
        "filename": Path(path).name if path else None,
        "exists": exists,
        "size_bytes": os.path.getsize(path) if exists else None,
        "info": info,
        "fields": batch_service.info_from_download(info),
        **extra,
    }


def _job_entry(batch: dict, job: dict) -> dict:
    meta = dict(job.get("metadata") or {})
    meta.setdefault("report_date", batch.get("report_date"))
    meta["batch_id"] = batch["id"]
    meta["job_id"] = job["id"]
    return _video_entry(job.get("output_path"), meta, job_id=job["id"], index=job.get("index"),
                        status=job.get("status"))


def list_download_batches(manager) -> list[dict]:
    """Riwayat batch downloader, terbaru dulu, beserta video yang berhasil diunduh."""
    out = []
    for b in manager.list():
        d = b.to_dict()
        videos = [_job_entry(d, j) for j in d.get("jobs") or [] if j.get("status") in _OK and j.get("output_path")]
        out.append({
            "id": d["id"], "created_at": d["created_at"], "report_date": d.get("report_date"),
            "output_dir": d.get("output_dir"), "status": d.get("status"), "summary": d.get("summary"),
            "videos": videos, "available": sum(1 for v in videos if v["exists"]),
        })
    return out


def download_batch_videos(manager, batch_id: str, job_ids: list[str] | None = None) -> list[dict]:
    try:
        b = manager.get(batch_id)
    except Exception as e:  # noqa: BLE001 - BatchError milik modul downloader
        raise NotFound(f"Batch unduhan {batch_id} tidak ditemukan") from e
    d = b.to_dict()
    wanted = set(job_ids or [])
    vids = [_job_entry(d, j) for j in d.get("jobs") or []
            if j.get("status") in _OK and j.get("output_path") and (not wanted or j["id"] in wanted)]
    if not vids:
        raise ValidationError("Batch unduhan ini belum memiliki video yang berhasil diunduh.")
    return vids


def scan_folder(folder: str) -> dict:
    """Daftar video di folder (tidak rekursif) beserta informasinya dari manifest / nama file."""
    p = Path(os.path.expandvars(os.path.expanduser(folder or "")))
    if not p.is_dir():
        raise NotFound("Folder tidak ditemukan.")
    manifest = read_manifest(p)
    videos = []
    for f in sorted(p.iterdir(), key=lambda x: x.name.lower()):
        if not f.is_file() or f.suffix.lower() not in VIDEO_EXTENSIONS or f.name.endswith(".part.mp4"):
            continue
        info = manifest.get(f.name)
        source = "manifest" if info else None
        if not info:
            info = guess_from_filename(f.name)
            source = "filename" if info else None
        videos.append(_video_entry(str(f), info or {}, info_source=source))
    return {"path": str(p), "has_manifest": bool(manifest), "manifest_name": MANIFEST_NAME, "videos": videos}


def import_videos(batch_id: int, items: list[dict[str, Any]]) -> list[dict]:
    """Tambahkan video ke batch sebagai path lokal (tanpa disalin) beserta informasinya."""
    if not items:
        raise ValidationError("Tidak ada video yang dipilih untuk diimpor.")
    if len(items) > MAX_BATCH_VIDEOS:
        raise ValidationError(f"Maksimal {MAX_BATCH_VIDEOS} video per batch ({len(items)} dipilih). "
                              "Pisahkan menjadi beberapa batch.")
    missing = [i["path"] for i in items if not i.get("path") or not os.path.isfile(i["path"])]
    if missing:
        raise ValidationError("File video tidak ditemukan di komputer: " + ", ".join(map(str, missing)))
    existing = {os.path.normcase(os.path.abspath(r["path"]))
                for r in batch_service.list_items(batch_id)}
    fresh = [i for i in items if os.path.normcase(os.path.abspath(i["path"])) not in existing]
    if not fresh:
        raise ValidationError("Semua video yang dipilih sudah ada di batch ini.")
    return batch_service.add_local_paths(batch_id, [i["path"] for i in fresh],
                                         [i.get("info") or None for i in fresh])


# ====================================================================== batch Trimmer otomatis
def _auto_project(settings: dict) -> dict:
    """Proyek tujuan batch otomatis: dari Pengaturan, proyek terbaru, atau proyek baru."""
    pid = int(settings.get("auto_trimmer_project_id") or 0)
    if pid:
        try:
            return batch_service.get_project(pid)
        except NotFound:
            log.warning("Proyek batch otomatis #%s tidak ada lagi; memakai proyek terbaru.", pid)
    row = db.query_one("SELECT id FROM projects ORDER BY id DESC LIMIT 1")
    if row:
        return batch_service.get_project(row["id"])
    # jenis lokasi tetap ditentukan per video dari informasi unduhan
    return batch_service.create_project(AUTO_PROJECT_NAME, "terminal")


def auto_batch_from_download(dl_batch: dict, job_ids: list[str]) -> dict | None:
    """Dipanggil downloader setelah sebuah batch unduhan selesai.

    Bila "Otomatis buat batch Trimmer" aktif di Pengaturan, video yang berhasil diunduh langsung
    dijadikan batch Trimmer baru (durasi, mode perjalanan, dan proses bersamaan mengikuti default
    batch di Pengaturan), lalu analisis langsung dimulai bila opsi itu aktif.
    Mengembalikan None bila fitur nonaktif.
    """
    st = db.get_settings()
    if not st.get("auto_trimmer_after_download"):
        return None
    wanted = set(job_ids)
    vids = [v for v in (_job_entry(dl_batch, j) for j in dl_batch.get("jobs") or []
                        if j.get("id") in wanted and j.get("status") in _OK and j.get("output_path"))
            if v["exists"]]
    if not vids:
        return {"batches": []}
    project = _auto_project(st)
    duration = st.get("default_final_duration")
    duration = duration if duration in FINAL_DURATIONS else 30
    trip = st.get("default_trip_mode") if st.get("default_trip_mode") in TRIP_MODES else "round_trip"
    label = dl_batch.get("report_date") or dl_batch.get("id")
    chunks = [vids[i:i + MAX_BATCH_VIDEOS] for i in range(0, len(vids), MAX_BATCH_VIDEOS)]
    created = []
    for n, chunk in enumerate(chunks, 1):
        name = f"Unduhan {label}" + (f" ({n}/{len(chunks)})" if len(chunks) > 1 else "")
        b = batch_service.create_batch(project["id"], name, duration, trip, st.get("default_concurrency"),
                                       "per_final")
        try:
            import_videos(b["id"], [{"path": v["path"], "info": v["info"]} for v in chunk])
        except Exception:
            batch_service.delete_batch_if_empty(b["id"])
            raise
        started = False
        if st.get("auto_trimmer_start", True):
            batch_service.start_batch(b["id"])
            started = True
        log.info("Batch Trimmer #%s dibuat otomatis dari unduhan %s (%d video)", b["id"], dl_batch.get("id"), len(chunk))
        created.append({"id": b["id"], "name": name, "project_id": project["id"],
                        "project_name": project["name"], "videos": len(chunk), "started": started,
                        "final_duration": duration})
    return {"batches": created}
