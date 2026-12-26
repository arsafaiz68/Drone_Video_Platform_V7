"""Bantuan AI Model Builder Assistant lewat Gemini API (Google AI Studio).

Dua tugas:
* ``suggest_folders`` — operator menulis instruksi bebas ("unduhan di D:\\Drone\\<bulan>\\<tanggal>\\<simpul>"),
  Gemini mengembalikan POLA folder (placeholder + aturan per jenis / simpul), lalu pola dikembangkan di sini
  untuk setiap (hari, simpul). Gemini tidak pernah diminta menulis ratusan path satu per satu.
* ``training_advice`` — metrik file JSON hasil training (akurasi, recall per titik, confusion, confidence
  per video, sumber label) + profil analisis Assistant dianalisis Gemini menjadi saran optimasi.

API key & daftar model diatur di halaman Pengaturan Automasi (disimpan di ``data/assistant/ai.json``,
tidak pernah dikirim balik ke browser) atau lewat ``GEMINI_API_KEY`` di ``backend/.env``.
Yang dikirim ke Google: instruksi operator, nama simpul & tanggal, dan metrik training — tanpa video.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import date
from pathlib import Path, PureWindowsPath
from typing import Any

import httpx

from ..core.logging_setup import get_logger
from ..core.templates_config import all_templates
from .store import ANALYSIS_KEYS, store

log = get_logger("assistant.ai")

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODELS = ["gemini-2.5-flash", "gemini-2.5-pro"]
TIMEOUT = httpx.Timeout(120.0, connect=15.0)
MAX_MODELS = 30

HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
         "November", "Desember"]
PLACEHOLDERS = ("tanggal", "yyyy", "mm", "dd", "bulan", "bulan3", "hari", "simpul", "jenis", "id")

_transport: httpx.BaseTransport | None = None  # diganti pada pengujian (httpx.MockTransport)
_lock = threading.Lock()


class AiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ====================================================================== pengaturan
def _settings_path() -> Path:
    return store.dir / "ai.json"


def _read() -> dict:
    try:
        d = json.loads(_settings_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean_model(name: Any) -> str:
    return re.sub(r"^models/", "", str(name or "").strip())


def settings() -> dict:
    d = _read()
    models = [m for m in (_clean_model(x) for x in d.get("models") or DEFAULT_MODELS) if m][:MAX_MODELS]
    default = _clean_model(d.get("default_model")) or (models[0] if models else "")
    if default not in models and models:
        default = models[0]
    return {"api_key": str(d.get("api_key") or ""), "models": models, "default_model": default,
            "temperature": float(d.get("temperature", 0.2))}


def _api_key() -> tuple[str, str | None]:
    k = settings()["api_key"]
    if k:
        return k, "pengaturan"
    env = os.environ.get("GEMINI_API_KEY", "").strip()
    return (env, ".env") if env else ("", None)


def public_settings() -> dict:
    s = settings()
    key, source = _api_key()
    return {"has_key": bool(key), "key_source": source, "key_hint": f"…{key[-4:]}" if len(key) >= 8 else None,
            "models": s["models"], "default_model": s["default_model"], "temperature": s["temperature"]}


def save_settings(body: dict) -> dict:
    with _lock:
        d = _read()
        if body.get("clear_key"):
            d.pop("api_key", None)
        key = str(body.get("api_key") or "").strip()
        if key:
            if len(key) < 20 or re.search(r"\s", key):
                raise AiError("API key Gemini tidak terlihat valid.")
            d["api_key"] = key
        if "models" in body:
            models = []
            for m in body.get("models") or []:
                m = _clean_model(m)
                if m and m not in models and re.fullmatch(r"[\w.\-]+", m):
                    models.append(m)
            if not models:
                raise AiError("Daftar model tidak boleh kosong.")
            d["models"] = models[:MAX_MODELS]
        if "default_model" in body:
            d["default_model"] = _clean_model(body.get("default_model"))
        if "temperature" in body:
            d["temperature"] = max(0.0, min(float(body["temperature"]), 1.0))
        store.dir.mkdir(parents=True, exist_ok=True)
        tmp = _settings_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, _settings_path())
    return public_settings()


# ====================================================================== klien Gemini
def _client() -> httpx.Client:
    key, _ = _api_key()
    if not key:
        raise AiError("API key Gemini belum diatur. Isi di Pengaturan Automasi → Asisten AI (Gemini).", 412)
    return httpx.Client(base_url=GEMINI_BASE, timeout=TIMEOUT, transport=_transport,
                        headers={"x-goog-api-key": key, "Content-Type": "application/json"})


def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    try:
        msg = resp.json().get("error", {}).get("message") or resp.text
    except ValueError:
        msg = resp.text
    msg = str(msg)[:300]
    if resp.status_code in (400, 401, 403) and re.search(r"api key|API_KEY|permission", msg, re.I):
        raise AiError(f"API key Gemini ditolak: {msg}", 401)
    if resp.status_code == 404:
        raise AiError(f"Model Gemini tidak ditemukan: {msg}", 404)
    if resp.status_code == 429:
        raise AiError(f"Kuota / batas permintaan Gemini habis, coba lagi nanti: {msg}", 429)
    raise AiError(f"Gemini mengembalikan galat {resp.status_code}: {msg}", 502)


def list_models() -> list[dict]:
    """Model Gemini yang mendukung generateContent (untuk ditambahkan ke daftar model)."""
    out, token = [], None
    try:
        with _client() as c:
            for _ in range(10):
                r = c.get("/models", params={"pageSize": 100, **({"pageToken": token} if token else {})})
                _raise_for(r)
                d = r.json()
                for m in d.get("models") or []:
                    if "generateContent" in (m.get("supportedGenerationMethods") or []):
                        out.append({"name": _clean_model(m.get("name")), "display_name": m.get("displayName"),
                                    "description": (m.get("description") or "")[:200],
                                    "input_token_limit": m.get("inputTokenLimit"),
                                    "output_token_limit": m.get("outputTokenLimit")})
                token = d.get("nextPageToken")
                if not token:
                    break
    except httpx.HTTPError as e:
        raise AiError(f"Tidak dapat menghubungi Gemini: {e}", 502) from e
    return out


def _parse_json(text: str) -> Any:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise AiError("Jawaban Gemini bukan JSON yang valid. Coba lagi atau pilih model lain.", 502)


def generate_json(system: str, prompt: str, model: str | None = None) -> tuple[Any, str]:
    s = settings()
    model = _clean_model(model) or s["default_model"]
    if not model:
        raise AiError("Belum ada model Gemini di daftar model.")
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": s["temperature"], "responseMimeType": "application/json"},
    }
    try:
        with _client() as c:
            r = c.post(f"/models/{model}:generateContent", json=body)
    except httpx.HTTPError as e:
        raise AiError(f"Tidak dapat menghubungi Gemini: {e}", 502) from e
    _raise_for(r)
    d = r.json()
    cands = d.get("candidates") or []
    if not cands:
        reason = (d.get("promptFeedback") or {}).get("blockReason")
        raise AiError(f"Gemini tidak memberi jawaban{f' ({reason})' if reason else ''}.", 502)
    text = "".join(p.get("text", "") for p in (cands[0].get("content") or {}).get("parts") or [])
    if not text.strip():
        raise AiError(f"Jawaban Gemini kosong (finishReason: {cands[0].get('finishReason')}).", 502)
    return _parse_json(text), model


def test_connection(model: str | None = None) -> dict:
    data, used = generate_json("Jawab hanya dengan JSON.", 'Balas {"ok": true}.', model)
    return {"ok": bool(isinstance(data, dict) and data.get("ok")), "model": used}


# ====================================================================== tugas 1: isi folder
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def _safe_component(s: str) -> str:
    s = _BAD_CHARS.sub(" ", str(s)).replace("/", " ").replace("\\", " ")
    return re.sub(r"\s+", " ", s).strip().rstrip(". ") or "_"


def expand_pattern(pattern: str, d: str, loc: dict, aliases: dict) -> str | None:
    """Kembangkan pola folder untuk satu (tanggal, simpul). None bila hasilnya bukan path absolut Windows."""
    if not pattern or not str(pattern).strip():
        return None
    dt = date.fromisoformat(d)
    values = {
        "tanggal": d, "yyyy": f"{dt.year:04d}", "mm": f"{dt.month:02d}", "dd": f"{dt.day:02d}",
        "bulan": BULAN[dt.month - 1], "bulan3": BULAN[dt.month - 1][:3], "hari": HARI[dt.weekday()],
        "simpul": aliases.get(str(loc["id"])) or loc["name"], "jenis": loc.get("template_name") or "Lainnya",
        "id": str(loc["id"]),
    }
    raw = str(pattern).strip().strip('"').replace("/", "\\")
    m = re.match(r"^([A-Za-z]:\\|\\\\[^\\]+\\[^\\]+\\?)", raw)
    if not m:
        return None
    root, rest = m.group(1), raw[m.end():]
    parts = []
    for comp in rest.split("\\"):
        if not comp:
            continue
        comp = re.sub(r"\{(\w+)\}", lambda x: values.get(x.group(1).lower(), x.group(0)), comp)
        comp = re.sub(r"\{\w+\}", "", comp)  # placeholder tak dikenal dibuang
        parts.append(_safe_component(comp))
    return str(PureWindowsPath(root, *parts))


FOLDER_SYSTEM = """Anda asisten konfigurasi folder untuk aplikasi Drone Video Platform (Windows).
Tugas: ubah instruksi operator menjadi POLA folder Windows untuk dua jenis folder:
- "download": folder hasil unduhan video per hari & simpul
- "trimmer": folder video hasil Trimmer (clip) per hari & simpul
Placeholder yang tersedia (pakai kurung kurawal): {tanggal}=YYYY-MM-DD, {yyyy}, {mm}, {dd}, {bulan}=nama bulan
Indonesia (Januari..), {bulan3}=3 huruf (Jan..), {hari}=nama hari (Senin..), {simpul}=nama simpul (atau alias),
{jenis}=jenis lokasi (Pelabuhan, Gerbang Tol, ...), {id}=id simpul.
Aturan: pola harus path absolut Windows (mis. D:\\Drone\\{tanggal}\\{simpul}). Jangan menebak drive yang tidak
disebut operator: bila operator tidak menyebut folder induk untuk salah satu jenis, pakai folder induk yang
disebut untuk jenis lainnya dengan subfolder yang masuk akal, atau kosongkan ("") bila tidak ada petunjuk sama sekali.
Gunakan "by_template" (kunci = kode jenis) atau "by_location" (kunci = id simpul) hanya bila operator meminta
aturan berbeda per jenis / simpul. Gunakan "aliases" bila operator meminta nama folder simpul yang berbeda dari
nama aslinya (mis. tanpa awalan "GT"). Jawab HANYA JSON dengan bentuk:
{"download": {"default": "...", "by_template": {}, "by_location": {}},
 "trimmer": {"default": "...", "by_template": {}, "by_location": {}},
 "aliases": {}, "notes": "penjelasan singkat bahasa Indonesia"}"""


def suggest_folders(instruction: str, dates: list[str], locations: list[dict], kinds: list[str],
                    examples: list[dict] | None = None, model: str | None = None) -> dict:
    instruction = (instruction or "").strip()
    if not instruction:
        raise AiError("Tulis instruksi folder terlebih dahulu.")
    if not dates or not locations:
        raise AiError("Pilih simpul dan jadwal hari terlebih dahulu.")
    kinds = [k for k in kinds or ["download", "trimmer"] if k in ("download", "trimmer")] or ["download", "trimmer"]
    names = {t["code"]: t["name"] for t in all_templates()}
    locs = [{"id": int(l["id"]), "name": str(l["name"]), "template_code": l.get("template_code"),
             "template_name": l.get("template_name") or names.get(l.get("template_code"))} for l in locations]
    ctx = {
        "instruksi_operator": instruction,
        "jenis_folder_diminta": kinds,
        "hari_data": [{"tanggal": d, "hari": HARI[date.fromisoformat(d).weekday()]} for d in dates[:5]]
                     + ([{"catatan": f"... total {len(dates)} hari s.d. {dates[-1]}"}] if len(dates) > 5 else []),
        "simpul": [{"id": l["id"], "nama": l["name"], "jenis_kode": l["template_code"], "jenis": l["template_name"]}
                   for l in locs],
        "kode_jenis_tersedia": names,
        "contoh_folder_yang_sudah_diisi_operator": (examples or [])[:6],
    }
    data, used = generate_json(FOLDER_SYSTEM, json.dumps(ctx, ensure_ascii=False, indent=1), model)
    if not isinstance(data, dict):
        raise AiError("Format jawaban Gemini tidak dikenali.", 502)
    aliases = {str(k): _safe_component(v) for k, v in (data.get("aliases") or {}).items() if v}
    folders: dict[str, dict[str, dict[str, str]]] = {}
    invalid = 0
    for kind in kinds:
        rule = data.get(kind) or {}
        if isinstance(rule, str):
            rule = {"default": rule}
        for loc in locs:
            pat = ((rule.get("by_location") or {}).get(str(loc["id"]))
                   or (rule.get("by_template") or {}).get(loc["template_code"] or "")
                   or rule.get("default"))
            for d in dates:
                path = expand_pattern(pat, d, loc, aliases) if pat else None
                if pat and not path:
                    invalid += 1
                if path:
                    folders.setdefault(d, {}).setdefault(str(loc["id"]), {})[kind] = path
    filled = sum(len(c) for row in folders.values() for c in row.values())
    if not filled:
        hint = str(data.get("notes") or "") or "Sebutkan folder induk (mis. D:\\Drone) di instruksi."
        raise AiError("Gemini tidak menghasilkan pola folder yang dapat dipakai. " + hint, 422)
    return {"folders": folders, "filled": filled, "invalid": invalid, "notes": str(data.get("notes") or ""),
            "patterns": {k: data.get(k) for k in kinds}, "aliases": aliases, "model": used}


# ====================================================================== tugas 2: analisis hasil training
def _training_summary(cfg_row: dict) -> dict:
    path = Path(cfg_row.get("path") or "")
    out: dict[str, Any] = {"file": path.name, "terdaftar_aktif": bool(cfg_row.get("enabled"))}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        out["galat"] = f"file tidak dapat dibaca: {e}"
        return out
    points = d.get("points") or []
    classes = d.get("classes") or [p.get("code") for p in points]
    pname = {str(p.get("code")): p.get("name") for p in points}
    m = d.get("metrics") or {}
    recall = m.get("per_class_recall") or []
    vids = [v for v in d.get("videos") or [] if isinstance(v, dict)]
    conf = sorted((float(v["confidence"]) for v in vids if v.get("confidence") is not None))
    locs: dict[str, int] = {}
    for v in vids:
        locs[v.get("location") or "?"] = locs.get(v.get("location") or "?", 0) + 1
    out.update({
        "jenis_lokasi": d.get("template_name") or d.get("template_code"),
        "titik": [{"kode": str(c), "nama": pname.get(str(c)),
                   "recall": round(recall[i], 3) if i < len(recall) and recall[i] is not None else None}
                  for i, c in enumerate(classes)],
        "confusion_matrix_baris_label_kolom_prediksi": m.get("confusion"),
        "akurasi_video": m.get("video_accuracy"), "akurasi_frame": m.get("frame_accuracy"),
        "kesepakatan_dengan_estimasi_temporal": m.get("agreement_with_temporal"),
        "rata_confidence": m.get("mean_confidence"), "fold_validasi_silang": m.get("folds"),
        "jumlah_video": d.get("video_count") or m.get("videos"), "jumlah_frame": d.get("frame_count"),
        "sumber_label": d.get("label_source") or m.get("label_source"),
        "mode_rute": d.get("route_modes"), "rentang_tanggal_data": d.get("date_range"),
        "versi": d.get("version"), "dilatih": d.get("trained_at"), "sumber_training": d.get("training_source"),
        "digabung_dari": d.get("merged_from"),
        "sebaran_confidence_video": ({"min": round(conf[0], 3), "p25": round(conf[len(conf) // 4], 3),
                                      "median": round(conf[len(conf) // 2], 3), "max": round(conf[-1], 3)}
                                     if conf else None),
        "video_confidence_terendah": [{k: v.get(k) for k in ("date", "time", "location", "confidence")}
                                      for v in sorted(vids, key=lambda v: v.get("confidence") or 0)[:8]],
        "video_per_lokasi": dict(sorted(locs.items(), key=lambda x: -x[1])[:15]),
    })
    return out


TRAINING_SYSTEM = """Anda pakar machine learning untuk analisis video drone pemantauan transportasi.
Aplikasi memakai model pengenalan titik pemantauan: regresi logistik softmax pada deskriptor frame 211 dimensi
(histogram HSV, tata letak warna Lab, orientasi tepi, statistik global), validasi silang per video, prediksi
tingkat video = rata-rata log-probabilitas frame, lalu segmentasi titik berurutan sesuai rute (dynamic programming).
Label training bisa berupa pseudo-label otomatis (estimasi temporal template + self-training) — akurasi tinggi
pada pseudo-label belum tentu berarti benar terhadap kenyataan.
Analisis metrik setiap model: titik yang sering tertukar (confusion), recall rendah, ketidakseimbangan data,
data terlalu sedikit/terlalu homogen (satu lokasi/rentang tanggal), confidence rendah, risiko overfitting,
kecocokan model dengan simpul yang memakainya. Beri saran KONKRET yang bisa dilakukan operator: data tambahan
apa yang perlu dikumpulkan, video mana yang perlu dicek/dilabel manual, kapan perlu melatih ulang, dan
penyesuaian parameter analisis Assistant. Parameter analisis yang boleh disarankan (hanya dalam rentang ini):
{ranges}
Jawab HANYA JSON bahasa Indonesia dengan bentuk:
{{"ringkasan": "...",
 "model": [{{"file": "...", "penilaian": "baik|cukup|perlu perbaikan", "temuan": ["..."], "saran": ["..."]}}],
 "langkah_training": ["..."],
 "parameter_analisis": {{"nama_parameter": nilai}},
 "alasan_parameter": "..."}}
Kosongkan "parameter_analisis" ({{}}) bila tidak ada perubahan yang diperlukan."""


def training_advice(model_rows: list[dict], analysis_profile: dict, usage: list[dict], question: str = "",
                    model: str | None = None) -> dict:
    if not model_rows:
        raise AiError("Tidak ada file hasil training yang dipilih untuk dianalisis.")
    ranges = {k: ("true/false" if typ is bool else f"{lo}–{hi}") for k, (typ, lo, hi) in ANALYSIS_KEYS.items()}
    ctx = {
        "pertanyaan_operator": (question or "").strip() or "Bagaimana mengoptimalkan model ini?",
        "hasil_training": [_training_summary(r) for r in model_rows],
        "pemakaian_model_per_simpul": usage,
        "parameter_analisis_assistant_saat_ini": analysis_profile,
    }
    system = TRAINING_SYSTEM.format(ranges=json.dumps(ranges, ensure_ascii=False))
    data, used = generate_json(system, json.dumps(ctx, ensure_ascii=False, indent=1), model)
    if not isinstance(data, dict):
        raise AiError("Format jawaban Gemini tidak dikenali.", 502)
    # saran parameter disaring ke kunci & rentang yang valid
    params, dropped = {}, []
    for k, v in (data.get("parameter_analisis") or {}).items():
        spec = ANALYSIS_KEYS.get(k)
        if not spec:
            dropped.append(k)
            continue
        typ, lo, hi = spec
        try:
            v = bool(v) if typ is bool else typ(v)
        except (TypeError, ValueError):
            dropped.append(k)
            continue
        if typ is not bool and not lo <= v <= hi:
            dropped.append(k)
            continue
        params[k] = v
    return {
        "summary": str(data.get("ringkasan") or ""),
        "models": [{"file": str(m.get("file") or ""), "assessment": str(m.get("penilaian") or ""),
                    "findings": [str(x) for x in m.get("temuan") or []],
                    "recommendations": [str(x) for x in m.get("saran") or []]}
                   for m in data.get("model") or [] if isinstance(m, dict)],
        "training_steps": [str(x) for x in data.get("langkah_training") or []],
        "analysis_params": params, "params_reason": str(data.get("alasan_parameter") or ""),
        "dropped_params": dropped, "model": used,
    }
