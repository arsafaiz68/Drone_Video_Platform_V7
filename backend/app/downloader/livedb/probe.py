"""Preview / cek stream: membaca metadata & daftar resolusi video YouTube tanpa mengunduh."""
from __future__ import annotations

import logging
from typing import Any, Callable

from ..urls import check_youtube_url
from ..ytdlp import _YtLogger, js_runtimes, translate_error

log = logging.getLogger("app.downloader.livedb.probe")

Prober = Callable[[str], dict]


def summarize_formats(formats: list[dict] | None) -> list[dict]:
    """Satu baris per resolusi (tertinggi dulu): tinggi, fps, ext, codec, perkiraan ukuran."""
    best: dict[int, dict] = {}
    for f in formats or []:
        h = f.get("height")
        if not h or (f.get("vcodec") in (None, "none")):
            continue
        size = f.get("filesize") or f.get("filesize_approx")
        cur = best.get(h)
        score = (f.get("ext") == "mp4", f.get("fps") or 0, size or 0)
        if cur is None or score > cur["_score"]:
            best[h] = {"height": h, "fps": f.get("fps"), "ext": f.get("ext"),
                       "vcodec": (f.get("vcodec") or "").split(".")[0] or None,
                       "filesize": size, "_score": score}
    out = sorted(best.values(), key=lambda x: x["height"], reverse=True)
    for o in out:
        o.pop("_score")
    return out


def _classify(info: dict) -> tuple[str, bool, str]:
    live = info.get("live_status")
    if info.get("is_live") or live == "is_live":
        return "live", False, "Siaran masih berlangsung — unduh setelah siaran selesai (rekaman tersedia)."
    if live == "is_upcoming":
        return "upcoming", False, "Siaran langsung belum dimulai."
    if live == "post_live":
        return ("processing", True, "Siaran baru selesai; rekaman masih diproses YouTube. Tetap bisa diunduh — "
                "bila belum siap, aplikasi menunggu dan mencoba lagi otomatis.")
    return "ready", True, "Rekaman tersedia dan siap diunduh."


def probe_stream(url: str, socket_timeout: int = 15) -> dict:
    check = check_youtube_url(url)
    if not check.valid:
        return {"url": url, "status": "invalid", "downloadable": False, "message": check.error}
    try:
        import yt_dlp  # type: ignore
    except ImportError:  # pragma: no cover
        return {"url": url, "status": "error", "downloadable": False, "message": "yt-dlp belum terpasang."}

    opts: dict[str, Any] = {
        "quiet": True, "no_warnings": True, "noprogress": True, "skip_download": True,
        "noplaylist": True, "socket_timeout": socket_timeout, "logger": _YtLogger(),
        "js_runtimes": js_runtimes(), "color": {"stdout": "no_color", "stderr": "no_color"},
    }
    base = {"url": check.normalized, "video_id": check.video_id}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(check.normalized, download=False) or {}
    except Exception as exc:  # DownloadError: privat, dihapus, dibatasi, jaringan, dst.
        msg, retryable = translate_error(str(exc))
        log.info("Cek stream %s gagal: %s", check.video_id, msg)
        return {**base, "status": "error" if retryable else "unavailable", "downloadable": False,
                "retryable": retryable, "message": msg}

    status, downloadable, message = _classify(info)
    formats = summarize_formats(info.get("formats"))
    return {
        **base,
        "status": status,
        "downloadable": downloadable and bool(formats),
        "message": message if formats or not downloadable else "Tidak ada format video yang dapat diunduh.",
        "title": info.get("title"),
        "channel": info.get("channel") or info.get("uploader"),
        "duration": info.get("duration"),
        "live_status": info.get("live_status"),
        "availability": info.get("availability"),
        "thumbnail": info.get("thumbnail"),
        "max_height": formats[0]["height"] if formats else None,
        "formats": formats,
    }
