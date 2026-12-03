"""Nama file untuk video dari database: ``YYYY-MM-DD_HH-MM_Nama_Lokasi_videoId``.

Contoh: tanggal 2025-03-27, jam 14:00, lokasi "Pel. Merak", video ``oI_vvooixFU``
→ ``2025-03-27_14-00_Pel_Merak_oI_vvooixFU`` (ekstensi .mp4/.mkv ditambahkan engine downloader).
"""
from __future__ import annotations

import re

from ..naming import clean_component, sanitize_filename
from ..urls import VIDEO_ID_RE

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^(\d{1,2})[:.](\d{2})")


def build_livedb_basename(date_iso: str | None, time_hhmm: str | None, location: str | None,
                          video_id: str | None) -> str:
    date_part = date_iso if date_iso and _DATE_RE.match(date_iso) else "0000-00-00"
    m = _TIME_RE.match(time_hhmm or "")
    time_part = f"{int(m.group(1)):02d}-{m.group(2)}" if m else "00-00"
    loc = re.sub(r"\s+", "_", clean_component(location)) or "TanpaLokasi"
    vid = video_id if video_id and VIDEO_ID_RE.match(video_id) else "TanpaID"
    return sanitize_filename(f"{date_part}_{time_part}_{loc}_{vid}")
