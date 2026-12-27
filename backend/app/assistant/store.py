"""Penyimpanan Model Builder Assistant: konfigurasi automasi, status berjalan, dan override per batch.

Jadwal HARIAN: Assistant memproses ``days`` hari data mulai ``start_date``. Data tanggal D diambil
setelah berganti hari, yaitu pada D+1 pukul ``run_time`` (bawaan 00:01), mencakup D 00:00–23:59.

Folder dibuat otomatis di bawah satu folder induk (``output.root_dir``)::

    <root>/<YYYY-MM-DD>/<nama simpul>/Full Clip   <- hasil unduhan (video utuh)
    <root>/<YYYY-MM-DD>/<nama simpul>/Clipped     <- hasil ekspor Trimmer

Semua disimpan sebagai JSON di ``<data>/assistant`` (ikut ``ADT_DATA_DIR``). Modul ini tidak bergantung
pada modul downloader agar worker analisis & ekspor dapat memakai override tanpa impor melingkar.
Profil analisis AI & model hanya berlaku untuk batch Trimmer yang DIBUAT Assistant (snapshot per siklus).
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from ..core.config import CONCURRENCY_OPTIONS, FINAL_DURATIONS, TRIP_MODES, paths
from ..core.logging_setup import get_logger

log = get_logger("assistant")

AUTO_PROJECT_NAME = "Model Builder Assistant"
MAX_EVENTS = 150
MAX_RUNS = 60
MAX_SEEN = 20000
MAX_DAYS = 31
ERROR_RETRY_MINUTES = 15
FOLDER_NAMES = {"download": "Full Clip", "trimmer": "Clipped"}
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')

# Kunci pengaturan analisis yang boleh dioverride Assistant (sama dengan Pengaturan Trimmer)
ANALYSIS_KEYS = {
    "analysis_sample_fps": (float, 0.5, 10.0),
    "analysis_width": (int, 160, 960),
    "detector_sample_fps": (float, 0.2, 5.0),
    "min_segment_seconds": (float, 1.0, 30.0),
    "max_segment_seconds": (float, 2.0, 60.0),
    "support_share": (float, 0.0, 0.6),
    "include_home_point": (bool, None, None),
}

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "schedule": {
        "start_date": None,        # "YYYY-MM-DD" hari data pertama (kosong = kemarin)
        "days": 1,                 # jumlah hari data yang diproses
        "run_time": "00:01",       # jam pengambilan setelah berganti hari
    },
    "sources": {
        "location_ids": [],        # simpul (mst_lokasi_livestreaming.id)
        "location_names": {},      # cache nama untuk tampilan {id: nama}
    },
    "download": {"quality": 1080, "parallel": 3},
    "output": {"root_dir": ""},    # folder induk; subfolder hari/simpul/Full Clip|Clipped dibuat otomatis
    "trimmer": {
        "project_id": 0,           # 0 = proyek "Model Builder Assistant" (dibuat otomatis)
        "final_duration": 30,
        "trip_mode": "round_trip",
        "concurrency": 2,
        "auto_start": True,        # langsung analisis setelah unduhan selesai
        "auto_verify": False,      # verifikasi semua kandidat AI + ekspor otomatis setelah analisis
    },
    "analysis": {
        "analysis_sample_fps": 2.0,
        "analysis_width": 320,
        "detector_sample_fps": 1.0,
        "min_segment_seconds": 3.0,
        "max_segment_seconds": 20.0,
        "support_share": 0.2,
        "include_home_point": False,
    },
    # per simpul {"<id simpul>": n}: 0 = ikuti model aktif untuk jenis lokasi terdeteksi,
    # -1 = tanpa model titik, >0 = id model tertentu (jenis lokasi video mengikuti jenis model)
    "models": {},
    "compiler": {"enabled": False},  # coming soon
}

DEFAULT_STATE: dict[str, Any] = {
    "last_run_at": None,
    "seen_stream_ids": [],
    "days": {},                     # tanggal data -> {"run_id", "status", "retry_after"}
    "runs": [],                     # terbaru di depan
    "events": [],                   # terbaru di depan
    "dl_batches": {},               # id batch unduhan -> {"run", "loc"}
    "trimmer_batches": {},          # id batch Trimmer (str) -> {"run", "loc"}
    "postprocessed": [],            # id batch Trimmer yang sudah diproses setelah analisis
}


class ConfigError(ValueError):
    """Konfigurasi Assistant tidak valid (pesan untuk operator)."""


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def parse_dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).strip().replace("Z", "")).replace(tzinfo=None)
    except ValueError as e:
        raise ConfigError(f"Format waktu tidak dikenal: {v}") from e


def _parse_date(v: Any) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError as e:
        raise ConfigError(f"Format tanggal tidak dikenal: {v}") from e


def _parse_time(v: Any) -> time:
    m = re.match(r"^(\d{1,2})[:.](\d{2})$", str(v or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ConfigError("Jam pengambilan harus berformat HH:MM (00:00–23:59).")
    return time(int(m.group(1)), int(m.group(2)))


# ====================================================================== jadwal harian
def data_dates(cfg: dict) -> list[str]:
    """Daftar tanggal data (ISO) yang diproses automasi."""
    s = cfg["schedule"]
    start = _parse_date(s.get("start_date")) or (date.today() - timedelta(days=1))
    return [(start + timedelta(days=i)).isoformat() for i in range(int(s.get("days") or 1))]


def run_at(cfg: dict, data_date: str) -> datetime:
    """Waktu pengambilan data tanggal D: D+1 pukul run_time (setelah berganti hari)."""
    d = date.fromisoformat(data_date) + timedelta(days=1)
    return datetime.combine(d, _parse_time(cfg["schedule"]["run_time"]))


def missing_folders(cfg: dict, dates: list[str] | None = None) -> list[dict]:
    """Kosong bila folder induk sudah ditentukan; selain itu satu entri ``{"kind": "root"}``."""
    return [] if root_dir(cfg) else [{"kind": "root"}]


def root_dir(cfg: dict) -> str | None:
    return str((cfg.get("output") or {}).get("root_dir") or "").strip().strip('"') or None


def safe_name(s: Any) -> str:
    """Nama aman untuk satu komponen folder Windows."""
    s = _BAD_CHARS.sub(" ", str(s)).replace("/", " ").replace("\\", " ")
    return re.sub(r"\s+", " ", s).strip().rstrip(". ") or "_"


def location_label(cfg: dict, loc: int) -> str:
    return (cfg.get("sources") or {}).get("location_names", {}).get(str(loc)) or f"Simpul {loc}"


def folder_for(cfg: dict, data_date: str, loc: int, kind: str) -> str | None:
    """<root>/<tanggal>/<simpul>/(Full Clip|Clipped) — None bila folder induk belum ditentukan."""
    root = root_dir(cfg)
    if not root:
        return None
    return str(Path(root) / data_date / safe_name(location_label(cfg, loc)) / FOLDER_NAMES[kind])


# ====================================================================== validasi
def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("location_names", "models"):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def normalize_config(raw: dict) -> dict:
    """Gabungkan dengan bawaan, validasi, dan rapikan nilai. Melempar ConfigError bila tidak valid."""
    c = _deep_merge(DEFAULT_CONFIG, raw or {})
    c["enabled"] = bool(c.get("enabled"))
    for k in [k for k in c if k not in DEFAULT_CONFIG]:
        c.pop(k)

    s = c["schedule"]
    for k in [k for k in s if k not in DEFAULT_CONFIG["schedule"]]:
        s.pop(k)
    sd = _parse_date(s.get("start_date"))
    s["start_date"] = sd.isoformat() if sd else None
    try:
        days = int(s["days"]) if s.get("days") not in (None, "") else 1
    except (TypeError, ValueError) as e:
        raise ConfigError("Jumlah hari harus berupa angka.") from e
    if not 1 <= days <= MAX_DAYS:
        raise ConfigError(f"Jumlah hari automasi harus antara 1 dan {MAX_DAYS}.")
    s["days"] = days
    s["run_time"] = _parse_time(s.get("run_time") or "00:01").strftime("%H:%M")

    src = c["sources"]
    for k in [k for k in src if k not in DEFAULT_CONFIG["sources"]]:
        src.pop(k)
    try:
        src["location_ids"] = sorted({int(x) for x in src.get("location_ids") or []})
    except (TypeError, ValueError) as e:
        raise ConfigError("ID simpul tidak valid.") from e
    src["location_names"] = {str(k): str(v) for k, v in (src.get("location_names") or {}).items()
                             if str(k).lstrip("-").isdigit() and int(k) in src["location_ids"]}

    d = c["download"]
    if int(d.get("quality") or 1080) not in (480, 720, 1080):
        raise ConfigError("Kualitas unduhan harus 480, 720, atau 1080.")
    c["download"] = {"quality": int(d.get("quality") or 1080), "parallel": max(1, min(int(d.get("parallel") or 3), 3))}

    root = root_dir(c)
    if root and not re.match(r"^([A-Za-z]:[\\/]|\\\\)", root):
        raise ConfigError("Folder output harus path lengkap, mis. D:\\Drone\\Assistant.")
    c["output"] = {"root_dir": root or ""}

    t = c["trimmer"]
    for k in [k for k in t if k not in DEFAULT_CONFIG["trimmer"]]:
        t.pop(k)
    t["project_id"] = int(t.get("project_id") or 0)
    if int(t.get("final_duration") or 0) not in FINAL_DURATIONS:
        raise ConfigError("Durasi tiap video hasil harus kelipatan 5 detik, antara 10 dan 60 detik.")
    t["final_duration"] = int(t["final_duration"])
    if t.get("trip_mode") not in TRIP_MODES:
        raise ConfigError("Mode perjalanan harus 'outbound' atau 'round_trip'.")
    if int(t.get("concurrency") or 0) not in CONCURRENCY_OPTIONS:
        raise ConfigError("Proses bersamaan harus 1, 2, atau 4.")
    t["concurrency"] = int(t["concurrency"])
    t["auto_start"] = bool(t.get("auto_start"))
    t["auto_verify"] = bool(t.get("auto_verify"))

    a = c["analysis"]
    for key, (typ, lo, hi) in ANALYSIS_KEYS.items():
        v = a.get(key, DEFAULT_CONFIG["analysis"][key])
        if typ is bool:
            a[key] = bool(v)
            continue
        try:
            v = typ(v)
        except (TypeError, ValueError) as e:
            raise ConfigError(f"Nilai {key} tidak valid.") from e
        if not lo <= v <= hi:
            raise ConfigError(f"Nilai {key} harus antara {lo} dan {hi}.")
        a[key] = v
    if a["min_segment_seconds"] >= a["max_segment_seconds"]:
        raise ConfigError("Durasi segmen minimum harus lebih kecil dari maksimum.")
    for k in [k for k in a if k not in ANALYSIS_KEYS]:
        a.pop(k)

    models = {}
    for loc in src["location_ids"]:
        try:
            models[str(loc)] = int((c.get("models") or {}).get(str(loc)) or 0)
        except (TypeError, ValueError) as e:
            raise ConfigError("Pilihan model AI tidak valid.") from e
    c["models"] = models
    c["compiler"] = {"enabled": False}
    return c


# ====================================================================== penyimpanan
class Store:
    """Konfigurasi + status, thread-safe, disimpan atomik ke disk."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._root: Path | None = None
        self._config: dict = {}
        self._state: dict = {}

    @property
    def dir(self) -> Path:
        return paths.data / "assistant"

    def _ensure(self) -> None:
        if self._root == self.dir:
            return
        self._root = self.dir
        raw = self._read("config.json", DEFAULT_CONFIG)
        try:
            self._config = normalize_config(raw)
        except ConfigError as e:
            log.warning("Konfigurasi Assistant tidak valid (%s); memakai bawaan.", e)
            self._config = normalize_config({})
        st = _deep_merge(DEFAULT_STATE, self._read("state.json", DEFAULT_STATE))
        # status versi lama (nilai berupa string id run) tidak dipakai lagi
        for key in ("dl_batches", "trimmer_batches"):
            st[key] = {k: v for k, v in st[key].items() if isinstance(v, dict)}
        self._state = st

    def _read(self, name: str, default: dict) -> dict:
        p = self.dir / name
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return copy.deepcopy(default)
        except (OSError, ValueError) as e:
            log.warning("%s tidak dapat dibaca (%s); memakai bawaan.", p, e)
            return copy.deepcopy(default)

    def _write(self, name: str, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / name
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)

    # ------------------------------------------------------------ konfigurasi
    def config(self) -> dict:
        with self._lock:
            self._ensure()
            return copy.deepcopy(self._config)

    def save_config(self, cfg: dict) -> dict:
        cfg = normalize_config(cfg)
        with self._lock:
            self._ensure()
            self._config = cfg
            self._write("config.json", cfg)
            return copy.deepcopy(cfg)

    # ------------------------------------------------------------ status
    def state(self) -> dict:
        with self._lock:
            self._ensure()
            return copy.deepcopy(self._state)

    def update_state(self, fn) -> dict:
        """``fn(state)`` mengubah status di tempat; hasil disimpan ke disk."""
        with self._lock:
            self._ensure()
            fn(self._state)
            st = self._state
            st["seen_stream_ids"] = st["seen_stream_ids"][-MAX_SEEN:]
            st["runs"] = st["runs"][:MAX_RUNS]
            st["events"] = st["events"][:MAX_EVENTS]
            live = {r["id"] for r in st["runs"]}
            for key in ("dl_batches", "trimmer_batches"):
                st[key] = {k: v for k, v in st[key].items() if v.get("run") in live}
            st["postprocessed"] = [b for b in st["postprocessed"] if str(b) in st["trimmer_batches"]]
            self._write("state.json", st)
            return copy.deepcopy(st)

    def event(self, text: str, level: str = "info", run_id: str | None = None) -> None:
        log.info("[Assistant] %s", text)
        ev = {"at": iso(now()), "level": level, "text": text, "run_id": run_id}
        self.update_state(lambda st: st["events"].insert(0, ev))

    def owner_of_trimmer_batch(self, batch_id: int) -> tuple[dict, dict] | None:
        """(run, grup simpul) pemilik batch Trimmer, atau None bila bukan batch Assistant."""
        with self._lock:
            self._ensure()
            ref = self._state["trimmer_batches"].get(str(batch_id))
            if not ref:
                return None
            run = next((r for r in self._state["runs"] if r["id"] == ref["run"]), None)
            if not run:
                return None
            group = next((g for g in run.get("groups") or [] if g["location_id"] == ref.get("loc")), {})
            return copy.deepcopy(run), copy.deepcopy(group)


store = Store()


# ====================================================================== override untuk worker, seleksi, ekspor
def _owner(batch_id) -> tuple[dict, dict] | None:
    if not batch_id:
        return None
    try:
        return store.owner_of_trimmer_batch(int(batch_id))
    except Exception:  # noqa: BLE001 - override tidak boleh menggagalkan analisis/ekspor
        return None


def batch_settings(batch_id: int | None, base: dict) -> dict:
    """Pengaturan efektif untuk batch: profil analisis Assistant bila batch dibuat Assistant."""
    own = _owner(batch_id)
    if not own:
        return base
    out = dict(base)
    out.update((own[0].get("profile") or {}).get("analysis") or {})
    return out


def model_choice(run: dict, location_id: int | None) -> int:
    """Pilihan model titik untuk simpul pada profil siklus (0 = ikuti model aktif)."""
    try:
        return int(((run.get("profile") or {}).get("models") or {}).get(str(location_id)) or 0)
    except (TypeError, ValueError):
        return 0


def batch_classifier(batch_id: int | None, template_code: str):
    """Model pengenalan titik untuk batch: pilihan Assistant untuk simpulnya, atau model aktif Trimmer."""
    from ..services import point_config_service as pcs
    own = _owner(batch_id)
    choice = model_choice(own[0], (own[1] or {}).get("location_id")) if own else 0
    if choice < 0:
        return None
    if choice > 0:
        clf = pcs.load_classifier_by_id(choice)
        if clf is not None:
            return clf
        log.warning("Model #%s pilihan Assistant tidak dapat dimuat; memakai model aktif.", choice)
    return pcs.load_active_classifier(template_code)


def batch_output_dir(batch_id: int | None) -> Path | None:
    """Folder hasil Trimmer untuk batch Assistant (per hari & simpul), atau None (folder bawaan)."""
    own = _owner(batch_id)
    folder = (own[1] or {}).get("trimmer_dir") if own else None
    return Path(folder) if folder else None
