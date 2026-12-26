"""Config AI pengenalan titik pemantauan (dimuat dari menu Model AI).

Model dilatih secara manual di luar aplikasi, lalu hasilnya (file config AI JSON berformat
``point_model.CONFIG_FORMAT``) dipanggil/diunggah di menu Model AI. Satu config aktif per jenis
simpul (template); worker analisis memakai config aktif untuk menentukan zona titik dan titik
putar balik. Tanpa config aktif, titik diestimasi dari urutan temporal template.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from ..core.config import paths
from ..core.logging_setup import get_logger
from ..database import db
from . import point_model

log = get_logger("point_config")

_lock = threading.Lock()
_clf_cache: dict = {}


def config_dir() -> Path:
    p = paths.models / "point_classifiers"
    p.mkdir(parents=True, exist_ok=True)
    return p


def register_config(path: str, activate: bool = True) -> dict:
    """Daftarkan file config AI pengenalan titik ke Model AI (memvalidasi isinya lebih dulu)."""
    clf = point_model.PointClassifier.load(path)  # ValueError bila format/isi tidak valid
    cfg = clf.cfg
    params = {"template_code": clf.template_code, "version": cfg.get("version"),
              "video_accuracy": clf.accuracy, "classes": clf.classes}
    existing = db.query_one("SELECT * FROM model_configurations WHERE kind='point_classifier' AND path=?", (str(path),))
    if activate:
        deactivate_template(clf.template_code)
    if existing:
        db.update("model_configurations", existing["id"], {"enabled": int(activate) or existing["enabled"],
                                                           "params_json": params})
        return db.get("model_configurations", existing["id"])
    mid = db.insert("model_configurations", {
        "kind": "point_classifier", "name": f"Pengenalan titik — {clf.name}", "path": str(path),
        "enabled": int(activate), "params_json": params, "validated": int(clf.accuracy is not None),
        "created_at": db.now_iso()})
    return db.get("model_configurations", mid)


def save_uploaded(filename: str, content: bytes, activate: bool = True) -> dict:
    """Simpan file config AI yang diunggah dari browser ke folder model, lalu daftarkan."""
    stem = re.sub(r"[^\w.-]+", "_", Path(filename or "config").stem).strip("._") or "config"
    dst = config_dir() / f"{stem}.json"
    n = 1
    while dst.exists() and dst.read_bytes() != content:
        n += 1
        dst = config_dir() / f"{stem}_{n}.json"
    tmp = dst.with_suffix(".json.tmp")
    tmp.write_bytes(content)
    try:
        point_model.PointClassifier.load(tmp)  # validasi sebelum disimpan permanen
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dst)
    return register_config(str(dst), activate)


def deactivate_template(template_code: str | None) -> None:
    for c in db.query("SELECT * FROM model_configurations WHERE kind='point_classifier' AND enabled=1"):
        if (c.get("params") or {}).get("template_code") == template_code:
            db.update("model_configurations", c["id"], {"enabled": 0})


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


def load_classifier_by_id(model_id: int) -> point_model.PointClassifier | None:
    """Model pengenalan titik tertentu (aktif atau tidak) — dipakai profil Model Builder Assistant."""
    cfg = db.get("model_configurations", int(model_id))
    if not cfg or cfg.get("kind") != "point_classifier" or not cfg.get("path") or not Path(cfg["path"]).is_file():
        return None
    key = (cfg["path"], Path(cfg["path"]).stat().st_mtime)
    cache_key = f"id:{model_id}"
    with _lock:
        if _clf_cache.get(cache_key, (None,))[0] != key:
            try:
                _clf_cache[cache_key] = (key, point_model.PointClassifier.load(cfg["path"]))
            except Exception as e:  # noqa: BLE001
                log.warning("Config AI titik %s tidak dapat dimuat: %s", cfg["path"], e)
                return None
        return _clf_cache[cache_key][1]
