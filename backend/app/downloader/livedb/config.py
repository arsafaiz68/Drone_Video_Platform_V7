"""Konfigurasi koneksi database Strategi.

Nilai bawaan dibaca dari ``.env`` (``backend/.env`` lalu ``.env`` di folder platform):

    DB_HOST_STRATEGI=192.168.59.128
    DB_PORT_STRATEGI=5432
    DB_DATABASE_STRATEGI=...
    DB_USERNAME_STRATEGI=...
    DB_PASSWORD_STRATEGI=...

Koneksi HANYA diatur lewat ``.env`` (lihat ``backend/.env.example``) karena memuat password
rahasia. Tidak ada form di UI; browser hanya bisa melihat status & memicu Connect/Disconnect,
dan password tidak pernah dikirim ke browser. ``.env`` dibaca ulang setiap Test/Connect.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

try:
    from dotenv import dotenv_values
except ImportError:  # pragma: no cover
    dotenv_values = None  # type: ignore

_BACKEND_DIR = Path(__file__).resolve().parents[3]
_ENV_FILES = (_BACKEND_DIR / ".env", _BACKEND_DIR.parent / ".env")


def _int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip()) if value not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class DbConfig:
    host: str = ""
    port: int = 5432
    database: str = ""
    username: str = ""
    password: str = ""
    connect_timeout: int = 5      # detik — batas waktu membuka koneksi (server/VPN tak terjangkau)
    query_timeout: int = 20       # detik — batas waktu satu query (statement_timeout server)
    pool_size: int = 4

    def validate(self) -> list[str]:
        errors = []
        if not self.host.strip():
            errors.append("Host wajib diisi")
        if not (1 <= int(self.port) <= 65535):
            errors.append("Port harus 1–65535")
        if not self.database.strip():
            errors.append("Nama database wajib diisi")
        if not self.username.strip():
            errors.append("Username wajib diisi")
        return errors

    def public(self) -> dict:
        """Representasi aman untuk dikirim ke UI (tanpa password)."""
        return {
            "host": self.host,
            "port": self.port,
            "database": self.database,
            "username": self.username,
            "password_set": bool(self.password),
            "connect_timeout": self.connect_timeout,
            "query_timeout": self.query_timeout,
        }

    def merged(self, **changes) -> "DbConfig":
        """Gabungkan perubahan dari UI. ``password=None`` = pakai password yang tersimpan."""
        clean = {k: v for k, v in changes.items() if v is not None}
        for k in ("host", "database", "username"):
            if k in clean:
                clean[k] = str(clean[k]).strip()
        return replace(self, **clean)


_SAVED_KEYS = ("host", "port", "database", "username", "connect_timeout", "query_timeout")


def load_saved(cfg: DbConfig, path: Path | None) -> DbConfig:
    """Timpa konfigurasi .env dengan pengaturan non-rahasia yang disimpan dari UI."""
    import json
    if not path or not Path(path).is_file():
        return cfg
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    clean = {k: data[k] for k in _SAVED_KEYS if data.get(k) not in (None, "")}
    for k in ("port", "connect_timeout", "query_timeout"):
        if k in clean:
            clean[k] = _int(clean[k], getattr(cfg, k))
    return replace(cfg, **clean)


def save_config(cfg: DbConfig, path: Path | None) -> None:
    """Simpan pengaturan non-rahasia (tanpa password)."""
    import json
    if not path:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({k: getattr(cfg, k) for k in _SAVED_KEYS}, indent=2), encoding="utf-8")
    except OSError:
        pass


def config_from_env(environ: dict[str, str] | None = None) -> DbConfig:
    values: dict[str, str] = {}
    if environ is None:
        if dotenv_values is not None:
            for f in reversed(_ENV_FILES):  # backend/.env menang atas .env root
                if f.is_file():
                    values.update({k: v for k, v in dotenv_values(f).items() if v is not None})
        values.update({k: v for k, v in os.environ.items() if k.endswith("_STRATEGI")})
    else:
        values = dict(environ)
    return DbConfig(
        host=(values.get("DB_HOST_STRATEGI") or "").strip(),
        port=_int(values.get("DB_PORT_STRATEGI"), 5432),
        database=(values.get("DB_DATABASE_STRATEGI") or "").strip(),
        username=(values.get("DB_USERNAME_STRATEGI") or "").strip(),
        password=values.get("DB_PASSWORD_STRATEGI") or "",
        connect_timeout=max(1, _int(values.get("DB_CONNECT_TIMEOUT_STRATEGI"), 5)),
        query_timeout=max(1, _int(values.get("DB_QUERY_TIMEOUT_STRATEGI"), 20)),
    )
