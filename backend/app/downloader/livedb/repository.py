"""Query read-only ke tabel ``mst_live_streaming`` & ``mst_lokasi_livestreaming``.

Catatan optimasi (untuk admin database — modul ini sendiri tidak pernah menulis ke DB):

    -- filter utama: deleted_at IS NULL + rentang tanggal + lokasi
    CREATE INDEX IF NOT EXISTS idx_mls_aktif_tanggal_lokasi
        ON public.mst_live_streaming (tanggal, id_lokasi_livestreaming)
        WHERE deleted_at IS NULL;

Filter tanggal ditulis sebagai rentang setengah-terbuka ``tanggal >= :start AND tanggal < :end+1``
(bukan ``tanggal::date BETWEEN ...``) agar index pada kolom ``tanggal`` tetap terpakai.
Kondisi hanya ditambahkan bila filternya diisi (tanpa pola ``:x IS NULL OR ...``) sehingga
planner PostgreSQL mendapat query yang sederhana.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from ..urls import check_youtube_url
from .connection import DbConnectionManager, DbError
from .naming import build_livedb_basename

MAX_LIMIT = 2000

SQL_LOCATIONS = """
SELECT l.id, l.nama_lokasi, l.kategori, l.order_simpul
FROM public.mst_lokasi_livestreaming AS l
ORDER BY l.order_simpul ASC NULLS LAST, l.nama_lokasi ASC
"""

SQL_STREAMS_BASE = """
SELECT s.id::text                  AS id,
       s.tanggal,
       s.jam,
       s.link_live,
       s.video_id,
       s.video_title,
       s.lokasi,
       s.id_lokasi_livestreaming   AS id_lokasi,
       l.nama_lokasi,
       l.kategori,
       s.kondisi_cuaca,
       s.kondisi_lalu_lintas,
       s.person_in_charge
FROM public.mst_live_streaming AS s
LEFT JOIN public.mst_lokasi_livestreaming AS l ON l.id = s.id_lokasi_livestreaming
WHERE s.deleted_at IS NULL
"""

SQL_STREAMS_ORDER = """
ORDER BY s.tanggal DESC, s.jam DESC NULLS LAST, l.order_simpul ASC NULLS LAST
LIMIT :limit
"""


def build_streams_query(start: date | None, end: date | None, location_id: int | None,
                        limit: int) -> tuple[str, dict[str, Any]]:
    """Susun query + parameter. Hanya fragmen tetap yang digabung; nilai selalu lewat parameter."""
    where: list[str] = []
    params: dict[str, Any] = {"limit": max(1, min(int(limit), MAX_LIMIT)) + 1}  # +1 → deteksi terpotong
    if start is not None:
        where.append("AND s.tanggal >= :start")
        params["start"] = datetime.combine(start, time.min)
    if end is not None:
        where.append("AND s.tanggal < :end_excl")
        params["end_excl"] = datetime.combine(end + timedelta(days=1), time.min)
    if location_id is not None:
        where.append("AND s.id_lokasi_livestreaming = :lokasi")
        params["lokasi"] = int(location_id)
    sql = SQL_STREAMS_BASE + "\n".join(where) + SQL_STREAMS_ORDER
    return sql, params


def _fmt_date(v: Any) -> str | None:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10] if v else None


def _fmt_time(jam: Any, tanggal: Any) -> str | None:
    if isinstance(jam, time):
        return jam.strftime("%H:%M")
    if isinstance(jam, str) and len(jam) >= 4:
        return jam[:5]
    # jam kosong → pakai komponen waktu dari kolom tanggal (bila bukan tengah malam)
    if isinstance(tanggal, datetime) and tanggal.time() != time.min:
        return tanggal.strftime("%H:%M")
    return None


def _txt(v: Any) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s or None


def row_to_item(row: dict) -> dict:
    """Satu baris DB → item untuk UI (sudah termasuk validasi URL & nama file)."""
    link = _txt(row.get("link_live")) or ""
    check = check_youtube_url(link)
    video_id = _txt(row.get("video_id"))
    if check.valid and check.video_id:
        video_id = check.video_id  # ID dari URL adalah yang benar-benar diunduh
    location = _txt(row.get("nama_lokasi")) or _txt(row.get("lokasi"))
    d, t = _fmt_date(row.get("tanggal")), _fmt_time(row.get("jam"), row.get("tanggal"))
    return {
        "id": str(row.get("id")),
        "date": d,
        "time": t,
        "location": location,
        "location_id": row.get("id_lokasi"),
        "location_text": _txt(row.get("lokasi")),
        "category": _txt(row.get("kategori")),
        "video_title": _txt(row.get("video_title")),
        "video_id": video_id,
        "weather": _txt(row.get("kondisi_cuaca")),
        "traffic": _txt(row.get("kondisi_lalu_lintas")),
        "pic": _txt(row.get("person_in_charge")),
        "link_live": link,
        "url": check.normalized,
        "url_valid": check.valid,
        "url_error": check.error,
        "filename": build_livedb_basename(d, t, location, video_id),
    }


class LiveStreamRepository:
    def __init__(self, manager: DbConnectionManager):
        self.db = manager

    def locations(self) -> list[dict]:
        return [
            {"id": r["id"], "name": _txt(r.get("nama_lokasi")) or f"Lokasi #{r['id']}",
             "category": _txt(r.get("kategori")), "order": r.get("order_simpul")}
            for r in self.db.query(SQL_LOCATIONS)
        ]

    def streams(self, start: date | None = None, end: date | None = None, location_id: int | None = None,
                limit: int = 500) -> dict:
        if start and end and start > end:
            raise DbError("Tanggal mulai tidak boleh setelah tanggal akhir.", "filter", 422)
        sql, params = build_streams_query(start, end, location_id, limit)
        rows = self.db.query(sql, **params)
        cap = params["limit"] - 1
        truncated = len(rows) > cap
        items = [row_to_item(r) for r in rows[:cap]]
        return {"items": items, "count": len(items), "truncated": truncated, "limit": cap}
