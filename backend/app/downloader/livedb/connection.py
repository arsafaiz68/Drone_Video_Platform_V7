"""Koneksi PostgreSQL read-only + connection pool kecil + terjemahan error.

Driver: ``pg8000`` (pure-Python, tanpa libpq/kompilasi — aman untuk Python Windows terbaru).

Pengaman agar UI tidak pernah "freeze":
  * ``connect_timeout`` (bawaan 5 detik) untuk membuka koneksi — server/VPN mati langsung gagal.
  * ``statement_timeout`` di sisi server + timeout socket di sisi klien untuk setiap query.
  * Semua pemanggilan berjalan di threadpool FastAPI (endpoint sinkron), bukan di event loop.
  * Antrean pool dibatasi: jika semua koneksi sibuk > ``connect_timeout`` detik → error, bukan menunggu.

Read-only dijamin berlapis:
  1. Sesi diset ``SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY`` → server menolak INSERT/UPDATE/DELETE/DDL.
  2. ``query()`` hanya menerima pernyataan yang diawali SELECT / WITH.
  3. Modul ini tidak punya satu pun pernyataan tulis.
"""
from __future__ import annotations

import errno
import logging
import re
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Protocol

from pathlib import Path

from .config import DbConfig, save_config

log = logging.getLogger("app.downloader.livedb")

APP_NAME = "DroneVideoPlatform-Downloader (read-only)"
_READ_ONLY_SQL = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


class DbError(Exception):
    """Error database yang sudah diterjemahkan ke pesan bahasa Indonesia untuk UI."""

    def __init__(self, message: str, kind: str = "error", status: int = 502, detail: str | None = None):
        super().__init__(message)
        self.kind = kind          # timeout | refused | unreachable | dns | auth | hba | database | ...
        self.status = status
        self.detail = detail      # pesan asli driver (untuk log / tooltip)

    @property
    def is_connection_problem(self) -> bool:
        return self.kind in {"timeout", "refused", "unreachable", "dns", "network", "broken"}


class Connection(Protocol):
    """Subset API ``pg8000.native.Connection`` yang dipakai modul ini (memudahkan pengujian)."""

    columns: list[dict] | None

    def run(self, sql: str, **params: Any) -> list[list[Any]] | None: ...

    def close(self) -> None: ...


Connector = Callable[[DbConfig], Connection]


# ---------------------------------------------------------------- terjemahan error
_NET_UNREACHABLE = {errno.ENETUNREACH, errno.EHOSTUNREACH, 10051, 10065}  # 100xx = WinSock
_REFUSED = {errno.ECONNREFUSED, 10061}
_RESET = {errno.ECONNRESET, errno.ECONNABORTED, errno.EPIPE, 10053, 10054}

_PG_CODES: dict[str, tuple[str, str]] = {
    "28P01": ("auth", "Autentikasi gagal: username atau password salah."),
    "28000": ("hba", "Akses ditolak server (pg_hba.conf): IP komputer ini / user tersebut tidak diizinkan. "
                     "Hubungi admin database."),
    "3D000": ("database", "Database '{database}' tidak ditemukan di server."),
    "53300": ("busy", "Server menolak koneksi: jumlah koneksi sudah penuh. Coba lagi beberapa saat."),
    "57P03": ("busy", "Server PostgreSQL sedang memulai / tidak menerima koneksi saat ini."),
    "57014": ("query_timeout", "Query dibatalkan karena melebihi batas waktu {query_timeout} detik. "
                               "Persempit rentang tanggal / lokasi."),
    "25006": ("read_only", "Ditolak: koneksi ini bersifat read-only (hanya SELECT)."),
    "42P01": ("schema", "Tabel tidak ditemukan. Pastikan public.mst_live_streaming dan "
                        "public.mst_lokasi_livestreaming ada di database '{database}'."),
    "42703": ("schema", "Kolom yang dibutuhkan tidak ada di tabel (struktur tabel berbeda)."),
    "42501": ("privilege", "User '{username}' tidak memiliki hak SELECT pada tabel live streaming."),
}


def _walk_causes(exc: BaseException) -> Iterator[BaseException]:
    seen = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__ or cur.__context__


def translate_db_error(exc: BaseException, cfg: DbConfig) -> DbError:
    if isinstance(exc, DbError):
        return exc
    fmt = {"host": cfg.host, "port": cfg.port, "database": cfg.database, "username": cfg.username,
           "connect_timeout": cfg.connect_timeout, "query_timeout": cfg.query_timeout}
    detail = str(exc)
    target = f"{cfg.host}:{cfg.port}"

    # 1) Error dari server PostgreSQL (pg8000 DatabaseError membawa dict {'C': kode, 'M': pesan})
    for e in _walk_causes(exc):
        arg = e.args[0] if getattr(e, "args", None) else None
        if isinstance(arg, dict) and "C" in arg:
            code, server_msg = arg.get("C", ""), arg.get("M", "")
            if code in _PG_CODES:
                kind, msg = _PG_CODES[code]
                if code == "28000" and "does not exist" in server_msg:
                    kind, msg = "auth", "User '{username}' tidak terdaftar di server database."
                return DbError(msg.format(**fmt), kind, 400 if kind in {"read_only"} else 502, server_msg)
            return DbError(f"Error database ({code}): {server_msg}", "query", 502, server_msg)

    # 2) Error jaringan / socket
    for e in _walk_causes(exc):
        if isinstance(e, socket.gaierror):
            return DbError(f"Host '{cfg.host}' tidak dikenali (DNS gagal). Periksa alamat host.", "dns", 502, detail)
        if isinstance(e, (socket.timeout, TimeoutError)):
            return DbError(
                f"Server {target} tidak merespons dalam {cfg.connect_timeout} detik. Pastikan VPN / jaringan "
                f"lokal aktif dan IP dapat dijangkau (coba ping {cfg.host}).", "timeout", 504, detail)
        if isinstance(e, ConnectionRefusedError) or (isinstance(e, OSError) and e.errno in _REFUSED):
            return DbError(
                f"Koneksi ditolak oleh {target}. Host terjangkau tetapi PostgreSQL tidak menerima koneksi di "
                f"port {cfg.port} (cek port, layanan PostgreSQL, atau firewall).", "refused", 502, detail)
        if isinstance(e, OSError) and e.errno in _NET_UNREACHABLE:
            return DbError(
                f"Jaringan ke {cfg.host} tidak dapat dijangkau. Kemungkinan VPN belum tersambung atau "
                f"komputer tidak berada di jaringan lokal yang sama.", "unreachable", 502, detail)
        if isinstance(e, OSError) and e.errno in _RESET:
            return DbError("Koneksi ke database terputus. Klik Connect untuk menyambung ulang.", "broken", 502, detail)

    low = detail.lower()
    if "timed out" in low or "timeout" in low:
        return DbError(f"Server {target} tidak merespons (timeout). Periksa VPN / jaringan.", "timeout", 504, detail)
    if "ssl" in low:
        return DbError(f"Negosiasi SSL dengan {target} gagal: {detail}", "network", 502, detail)
    if exc.__class__.__name__ == "InterfaceError":
        return DbError(f"Gagal berkomunikasi dengan {target}: {detail}", "network", 502, detail)
    return DbError(f"Kesalahan database: {detail}", "error", 502, detail)


# ---------------------------------------------------------------- driver
def pg8000_connect(cfg: DbConfig) -> Connection:
    try:
        import pg8000.native  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise DbError("Driver PostgreSQL (pg8000) belum terpasang. Jalankan: pip install -r requirements.txt",
                      "driver", 500) from exc

    con = pg8000.native.Connection(
        user=cfg.username, password=cfg.password or None, host=cfg.host, port=int(cfg.port),
        database=cfg.database, timeout=cfg.connect_timeout, application_name=APP_NAME,
    )
    try:
        con.run("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        con.run(f"SET statement_timeout = {int(cfg.query_timeout * 1000)}")
        con.run("SET TIME ZONE 'Asia/Jakarta'")
        # Setelah terhubung, timeout socket dilonggarkan sedikit di atas statement_timeout server.
        sock = getattr(con, "_usock", None)
        if sock is not None and hasattr(sock, "settimeout"):
            sock.settimeout(cfg.query_timeout + 5)
    except Exception:
        _safe_close(con)
        raise
    return con


def _safe_close(con: Any) -> None:
    try:
        con.close()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- pool
class ReadOnlyPool:
    """Pool koneksi sederhana & thread-safe (maksimal ``cfg.pool_size`` koneksi)."""

    def __init__(self, cfg: DbConfig, connector: Connector):
        self.cfg = cfg
        self._connector = connector
        self._idle: deque[Connection] = deque()
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(1, cfg.pool_size))
        self._closed = False

    def _new(self) -> Connection:
        try:
            return self._connector(self.cfg)
        except Exception as exc:
            raise translate_db_error(exc, self.cfg) from exc

    def prime(self) -> Connection:
        """Buka satu koneksi awal (dipakai saat Connect) dan simpan di pool."""
        con = self._new()
        with self._lock:
            self._idle.append(con)
        return con

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        if self._closed:
            raise DbError("Database belum terhubung. Klik Connect terlebih dahulu.", "not_connected", 409)
        if not self._slots.acquire(timeout=self.cfg.connect_timeout):
            raise DbError("Semua koneksi database sedang sibuk. Coba lagi sebentar.", "busy", 503)
        con: Connection | None = None
        broken = False
        try:
            with self._lock:
                con = self._idle.popleft() if self._idle else None
            if con is None:
                con = self._new()
            yield con
        except Exception as exc:
            err = translate_db_error(exc, self.cfg)
            broken = err.is_connection_problem or err.kind in {"network", "error"}
            raise err from exc
        finally:
            if con is not None:
                if broken or self._closed:
                    _safe_close(con)
                else:
                    with self._lock:
                        self._idle.append(con)
            self._slots.release()

    def close(self) -> None:
        self._closed = True
        with self._lock:
            while self._idle:
                _safe_close(self._idle.popleft())


def rows_as_dicts(con: Connection, rows: list[list[Any]] | None) -> list[dict]:
    cols = [c["name"] for c in (con.columns or [])]
    return [dict(zip(cols, r)) for r in (rows or [])]


# ---------------------------------------------------------------- manager
class DbConnectionManager:
    """Status koneksi (Connected / Disconnected / Error) + akses query read-only."""

    def __init__(self, config: DbConfig, connector: Connector | None = None, store_path: Path | None = None):
        self.config = config
        self.store_path = store_path  # simpan pengaturan non-rahasia (tanpa password) bila diisi
        self._connector: Connector = connector or pg8000_connect
        self._pool: ReadOnlyPool | None = None
        self._lock = threading.RLock()
        self.state = "disconnected"
        self.message: str | None = None
        self.error_kind: str | None = None
        self.server_version: str | None = None
        self.connected_at: str | None = None

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        return {
            "state": self.state,
            "message": self.message,
            "error_kind": self.error_kind,
            "server_version": self.server_version,
            "connected_at": self.connected_at,
            "config": self.config.public(),
        }

    def _set_error(self, err: DbError) -> None:
        self.state, self.message, self.error_kind = "error", str(err), err.kind

    # ------------------------------------------------------------ aksi
    def test(self, cfg: DbConfig) -> dict:
        """Coba koneksi baru tanpa mengubah status koneksi aktif."""
        problems = cfg.validate()
        if problems:
            raise DbError("; ".join(problems), "config", 422)
        t0 = time.perf_counter()
        con = None
        try:
            con = self._connector(cfg)
            info = rows_as_dicts(con, con.run(
                "SELECT version() AS version, current_setting('transaction_read_only') AS read_only, "
                "to_regclass('public.mst_live_streaming') IS NOT NULL AS has_streams, "
                "to_regclass('public.mst_lokasi_livestreaming') IS NOT NULL AS has_locations"))[0]
        except Exception as exc:
            raise translate_db_error(exc, cfg) from exc
        finally:
            if con is not None:
                _safe_close(con)
        latency = round((time.perf_counter() - t0) * 1000)
        warnings = []
        if not info.get("has_streams"):
            warnings.append("Tabel public.mst_live_streaming tidak ditemukan / tidak terlihat oleh user ini.")
        if not info.get("has_locations"):
            warnings.append("Tabel public.mst_lokasi_livestreaming tidak ditemukan / tidak terlihat oleh user ini.")
        return {
            "ok": True,
            "latency_ms": latency,
            "server_version": _short_version(info.get("version")),
            "read_only": str(info.get("read_only")).lower() == "on",
            "warnings": warnings,
            "message": f"Koneksi berhasil ({latency} ms)." + (" " + " ".join(warnings) if warnings else ""),
        }

    def connect(self, cfg: DbConfig) -> dict:
        problems = cfg.validate()
        if problems:
            raise DbError("; ".join(problems), "config", 422)
        with self._lock:
            self._close_pool()
            self.config = cfg
            pool = ReadOnlyPool(cfg, self._connector)
            try:
                con = pool.prime()
                version = rows_as_dicts(con, con.run("SELECT version() AS version"))[0]["version"]
            except Exception as exc:
                pool.close()
                err = translate_db_error(exc, cfg)
                self._set_error(err)
                log.warning("Koneksi DB Strategi gagal (%s): %s", err.kind, err.detail or err)
                raise err from exc
            self._pool = pool
            self.state, self.message, self.error_kind = "connected", None, None
            self.server_version = _short_version(version)
            self.connected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            save_config(cfg, self.store_path)
            log.info("Terhubung ke DB Strategi %s:%s/%s (read-only)", cfg.host, cfg.port, cfg.database)
            return self.status()

    def disconnect(self) -> dict:
        with self._lock:
            self._close_pool()
            self.state, self.message, self.error_kind = "disconnected", None, None
            self.server_version = self.connected_at = None
            return self.status()

    def update_config(self, cfg: DbConfig) -> dict:
        with self._lock:
            if self.state == "connected" and cfg != self.config:
                self._close_pool()
                self.state, self.message = "disconnected", "Konfigurasi diubah — klik Connect untuk menyambung ulang."
            self.config = cfg
            save_config(cfg, self.store_path)
            return self.status()

    def auto_connect(self) -> bool:
        """Sambungkan otomatis saat aplikasi mulai bila pengaturan lengkap (termasuk password)."""
        cfg = self.config
        if cfg.validate() or not cfg.password or self.state == "connected":
            return False
        try:
            self.connect(cfg)
            return True
        except DbError:
            return False

    def _close_pool(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    # ------------------------------------------------------------ query
    def query(self, sql: str, **params: Any) -> list[dict]:
        if not _READ_ONLY_SQL.match(sql):
            raise DbError("Hanya query SELECT yang diizinkan.", "read_only", 400)
        pool = self._pool
        if pool is None or self.state != "connected":
            raise DbError("Database belum terhubung. Klik Connect terlebih dahulu.", "not_connected", 409)
        for attempt in (1, 2):
            try:
                with pool.connection() as con:
                    return rows_as_dicts(con, con.run(sql, **params))
            except DbError as err:
                # Koneksi idle bisa basi (VPN sempat putus) → coba sekali lagi dengan koneksi baru.
                if attempt == 1 and err.kind == "broken":
                    continue
                if err.is_connection_problem:
                    with self._lock:
                        if self._pool is pool:
                            self._close_pool()
                            self._set_error(err)
                raise
        raise DbError("Koneksi database terputus.", "broken")  # pragma: no cover


def _short_version(v: Any) -> str | None:
    if not v:
        return None
    m = re.match(r"(PostgreSQL [\d.]+)", str(v))
    return m.group(1) if m else str(v)[:60]
