"""Bantuan AI Model Builder Assistant (Gemini) — memakai server Gemini tiruan (httpx.MockTransport)."""
import json

import httpx
import pytest

from app.assistant import ai

KEY = "AIzaSyTEST-0123456789abcdefghij"


class FakeGemini:
    def __init__(self, reply=None, status=200):
        self.reply, self.status, self.requests = reply, status, []

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "API key not valid. Please pass a valid API key."}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash",
                 "supportedGenerationMethods": ["generateContent", "countTokens"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]})
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})


@pytest.fixture()
def gemini(env, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    fake = FakeGemini()
    monkeypatch.setattr(ai, "_transport", httpx.MockTransport(fake))
    return fake


def test_settings_never_expose_key(gemini, monkeypatch):
    assert not ai.public_settings()["has_key"]
    with pytest.raises(ai.AiError) as e:
        ai.generate_json("s", "p")
    assert e.value.status == 412
    pub = ai.save_settings({"api_key": KEY, "models": ["models/gemini-2.5-pro", "gemini-2.5-flash", "bad name!"],
                            "default_model": "gemini-2.5-flash"})
    assert pub["has_key"] and pub["key_hint"] == "…ghij" and KEY not in json.dumps(pub)
    assert pub["models"] == ["gemini-2.5-pro", "gemini-2.5-flash"] and pub["default_model"] == "gemini-2.5-flash"
    # kunci tetap bila tidak dikirim ulang; bisa dihapus; .env sebagai cadangan
    assert ai.save_settings({"models": ["gemini-2.5-pro"]})["has_key"]
    assert not ai.save_settings({"clear_key": True})["has_key"]
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    assert ai.public_settings()["key_source"] == ".env"
    with pytest.raises(ai.AiError):
        ai.save_settings({"models": []})


def test_list_models_and_errors(gemini):
    ai.save_settings({"api_key": KEY})
    assert [m["name"] for m in ai.list_models()] == ["gemini-2.5-flash"]
    assert gemini.requests[0].headers["x-goog-api-key"] == KEY
    gemini.status = 400
    with pytest.raises(ai.AiError) as e:
        ai.list_models()
    assert e.value.status == 401


def test_parse_json_with_fences(gemini):
    ai.save_settings({"api_key": KEY})
    gemini.reply = '```json\n{"ok": true}\n```'
    assert ai.test_connection() == {"ok": True, "model": "gemini-2.5-flash"}
    body = json.loads(gemini.requests[-1].content)
    assert body["generationConfig"]["responseMimeType"] == "application/json"


def test_expand_pattern():
    loc = {"id": 7, "name": "GT Prambanan", "template_name": "Gerbang Tol"}
    p = ai.expand_pattern("D:/Drone/{bulan}/{dd}.{mm}.{yyyy} {hari}/{simpul}", "2026-12-24", loc, {})
    assert p == r"D:\Drone\Desember\24.12.2026 Kamis\GT Prambanan"
    assert ai.expand_pattern(r"E:\Hasil\{jenis}\{simpul}", "2026-12-24", loc, {"7": "Prambanan"}) == r"E:\Hasil\Gerbang Tol\Prambanan"
    assert ai.expand_pattern("Drone/{simpul}", "2026-12-24", loc, {}) is None          # bukan path absolut
    assert ai.expand_pattern(r"D:\a\{simpul}:x?", "2026-12-24", {"id": 1, "name": 'A/B "C"'}, {}) == r"D:\a\A B C x"


def test_suggest_folders_expands_rules(gemini):
    ai.save_settings({"api_key": KEY})
    gemini.reply = {"download": {"default": r"D:\Drone\{tanggal}\{simpul}", "by_template": {"pelabuhan": r"E:\Pel\{tanggal}\{simpul}"}},
                    "trimmer": {"default": r"D:\Hasil\{tanggal}\{simpul}", "by_location": {"7": r"F:\X\{simpul}"}},
                    "aliases": {"7": "Prambanan"}, "notes": "ok"}
    locs = [{"id": 7, "name": "GT Prambanan"}, {"id": 3, "name": "Pel. Merak", "template_code": "pelabuhan"}]
    for l in locs:
        l.setdefault("template_code", "gerbang_tol")
    r = ai.suggest_folders("unduh ke D:\\Drone", ["2026-12-24", "2026-12-25"], locs, ["download", "trimmer"])
    f = r["folders"]
    assert r["filled"] == 8 and r["notes"] == "ok"
    assert f["2026-12-24"]["7"] == {"download": r"D:\Drone\2026-12-24\Prambanan", "trimmer": r"F:\X\Prambanan"}
    assert f["2026-12-25"]["3"]["download"] == r"E:\Pel\2026-12-25\Pel. Merak"
    prompt = json.loads(gemini.requests[-1].content)["contents"][0]["parts"][0]["text"]
    assert "GT Prambanan" in prompt and "unduh ke D:" in prompt
    gemini.reply = {"download": {"default": ""}, "trimmer": {"default": ""}, "notes": "folder induk tidak disebut"}
    with pytest.raises(ai.AiError, match="folder induk tidak disebut"):
        ai.suggest_folders("rapi saja", ["2026-12-24"], locs, ["download"])


def test_training_advice_filters_params(gemini, tmp_path):
    ai.save_settings({"api_key": KEY})
    f = tmp_path / "Training_KM_57.json"
    f.write_text(json.dumps({
        "template_name": "Tempat Istirahat", "classes": ["1", "2", "3"],
        "points": [{"code": "1", "name": "sebelum"}, {"code": "2", "name": "area"}, {"code": "3", "name": "keluar"}],
        "metrics": {"video_accuracy": 0.76, "per_class_recall": [0.9, 0.5, 0.8], "confusion": [[9, 1, 0], [3, 5, 2], [0, 2, 8]]},
        "videos": [{"location": "RA KM 57", "confidence": c} for c in (0.4, 0.9, 0.7)]}), encoding="utf-8")
    gemini.reply = {"ringkasan": "Titik 2 lemah", "model": [{"file": f.name, "penilaian": "cukup", "temuan": ["recall titik 2 0,5"],
                                                           "saran": ["tambah video"]}],
                    "langkah_training": ["latih ulang"],
                    "parameter_analisis": {"analysis_sample_fps": 3, "analysis_width": 5000, "bogus": 1},
                    "alasan_parameter": "lebih rapat"}
    r = ai.training_advice([{"id": 1, "path": str(f), "enabled": 1}], {"analysis_sample_fps": 2.0}, [])
    assert r["summary"] == "Titik 2 lemah" and r["models"][0]["recommendations"] == ["tambah video"]
    assert r["analysis_params"] == {"analysis_sample_fps": 3.0} and set(r["dropped_params"]) == {"analysis_width", "bogus"}
    sent = json.loads(json.loads(gemini.requests[-1].content)["contents"][0]["parts"][0]["text"])
    t = sent["hasil_training"][0]
    assert t["titik"][1] == {"kode": "2", "nama": "area", "recall": 0.5} and t["video_confidence_terendah"][0]["confidence"] == 0.4
    assert "W" not in json.dumps(sent)                      # bobot model tidak dikirim
