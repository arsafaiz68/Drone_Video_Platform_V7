"""Integrasi database PostgreSQL "Strategi" (tabel ``mst_live_streaming``) ke Drone Video Downloader.

Alur: koneksi read-only ke PostgreSQL → filter daftar link live streaming YouTube (lokasi &
rentang tanggal) → item terpilih dikirim ke engine batch downloader yang sudah ada
(``POST /api/downloader/batches``) dengan nama file ``YYYY-MM-DD_HH-MM_Nama_Lokasi_videoId``.

Endpoint ada di bawah ``/api/downloader/livedb`` (lihat ``router.py``).
"""
from .config import DbConfig, config_from_env
from .connection import DbConnectionManager, DbError
from .repository import LiveStreamRepository

__all__ = ["DbConfig", "config_from_env", "DbConnectionManager", "DbError", "LiveStreamRepository"]
