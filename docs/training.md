# Format File Hasil Training AI (Config AI Pengenalan Titik)

Dokumen ini menjelaskan format file **JSON** hasil training manual yang dapat dimuat di
**Drone Video Trimmer → Model AI → Model pengenalan titik**. File yang tidak sesuai format ini akan
ditolak saat dimuat (lihat [Pesan error](#7-pesan-error-saat-memuat)).

> Model ini **mengenali titik pemantauan** (mis. Jalan akses, Halaman terminal, Jalan keluar) dari
> tampilan visual setiap frame video. Model deteksi objek (kendaraan/orang) memakai format lain:
> file **ONNX** YOLOv8/YOLO11, didaftarkan di kartu *Daftarkan model detektor (ONNX)* (lihat `MODEL_AI.md`).

---

## 1. Ringkasan

| Hal | Nilai |
|---|---|
| Jenis file | JSON (UTF-8), ekstensi `.json` |
| Penanda format | `"format": "dvp-point-classifier"` |
| Fitur per frame | `"dvp-frame-v1"`, **211 angka** (lihat bagian 4) |
| Jenis model | Regresi logistik softmax: `p = softmax(((x − mean) / std) · W + b)` |
| Satu file untuk | **satu jenis simpul** (`template_code`) |
| Model aktif | satu per jenis simpul; memuat file baru otomatis menonaktifkan yang lama untuk jenis simpul yang sama |

---

## 2. Struktur JSON

```jsonc
{
  "format": "dvp-point-classifier",      // WAJIB, persis seperti ini
  "format_version": 1,                   // disarankan
  "kind": "point_classifier",            // disarankan
  "template_code": "terminal",           // WAJIB, kode jenis simpul (bagian 3)
  "template_name": "Terminal",           // opsional, untuk nama tampilan
  "version": 1,                          // opsional, nomor versi model Anda
  "classes": ["1", "2", "3"],            // WAJIB, kode titik (tanpa "H"), urutan = kolom W dan b
  "points": [                            // opsional, informasi saja
    {"code": "1", "name": "Jalan akses terminal"},
    {"code": "2", "name": "Area penyangga / halaman terminal"},
    {"code": "3", "name": "Jalan keluar terminal"}
  ],
  "feature": {"name": "dvp-frame-v1", "dim": 211},   // WAJIB, name persis seperti ini
  "model": {                                          // WAJIB
    "type": "softmax_regression",
    "mean": [ /* 211 angka */ ],
    "std":  [ /* 211 angka, semua > 0 */ ],
    "W":    [ /* 211 baris, tiap baris berisi K angka (K = jumlah classes) */ ],
    "b":    [ /* K angka */ ]
  },
  "metrics": {                                        // opsional
    "video_accuracy": 0.93,              // 0..1, ditampilkan sebagai "Akurasi video" di Model AI
    "frame_accuracy": 0.81
  },
  "trained_at": "2026-12-15T10:00:00",   // opsional
  "video_count": 40                      // opsional (boleh menambah kunci lain, akan diabaikan)
}
```

### Aturan validasi (diperiksa saat file dimuat)

1. `format` = `"dvp-point-classifier"`.
2. `feature.name` = `"dvp-frame-v1"`.
3. `classes` berisi **minimal 2** kode titik.
4. `model.mean` panjangnya **211**.
5. `model.W` berisi **211 baris** dan setiap baris berisi **K** angka (K = jumlah `classes`).
   Jadi `W` berbentuk matriks **211 × K** (baris = fitur, kolom = titik), **bukan** K × 211.
6. `model.std` panjangnya 211 dan **tidak boleh ada 0** (dipakai sebagai pembagi).
7. `model.b` panjangnya K.

Butir 6–7 tidak ditolak saat dimuat, tetapi bila salah analisis akan gagal/menghasilkan nilai rusak.

### Supaya model benar-benar dipakai saat analisis

`classes` harus memuat **semua titik alur** jenis simpul tersebut (kecuali Home Point `H`). Bila ada
titik alur yang tidak ada di `classes`, aplikasi tidak memakai model dan kembali ke estimasi temporal.
Urutan di `classes` bebas, asalkan sama dengan urutan kolom `W` dan `b`.

---

## 3. Kode jenis simpul dan kode titik

| `template_code` | Jenis simpul | `classes` (kode titik) |
|---|---|---|
| `pelabuhan` | Pelabuhan | `1` Alur masuk · `2` Gerbang / buffer zone · `3` Dermaga · `4` Alur keluar |
| `terminal` | Terminal | `1` Jalan akses terminal · `2` Area penyangga / halaman terminal · `3` Jalan keluar terminal |
| `stasiun` | Stasiun | `1` Jalan akses stasiun · `2` Area drop-off dan halaman stasiun · `3` Jalan keluar stasiun |
| `gerbang_tol` | Gerbang Tol | `1` Persimpangan menuju gerbang tol · `2` Area gerbang tol · `3` Simpang susun / interchange · `4` Jalan simpang kiri (±500 m) · `5` Jalan simpang kanan (±500 m) |
| `jalan_tol` | Jalan Tol | `1` Ekor antrean / kemacetan · `2` Kepala antrean / bottleneck |
| `jalan_arteri` | Jalan Arteri | `1` Ekor kemacetan · `2` Kepala kemacetan / persimpangan / pasar |
| `rest_area` | Tempat Istirahat Jalan Tol | `1` ±500 m sebelum pintu masuk · `2` Area tempat istirahat · `3` ±500 m dari akses keluar |

Home Point (`H`) **tidak** dilatih dan tidak dimasukkan ke `classes`.
Sumber kebenaran daftar ini: `backend/app/core/templates_config.py`.

---

## 4. Fitur per frame (`dvp-frame-v1`, 211 angka)

Model hanya akan bekerja bila fitur saat training dihitung **persis sama** dengan saat analisis.
Cara paling aman: panggil langsung fungsi aplikasi `point_model.frame_descriptor(frame_bgr)`
(`backend/app/services/point_model.py`). Ringkasan perhitungannya (OpenCV, frame BGR):

| Urutan | Bagian | Jumlah | Cara |
|---|---|---|---|
| 0 | Resize | – | lebar diubah ke **160 px** (tinggi proporsional, `INTER_AREA`) |
| 1 | Histogram warna HSV | 128 | `calcHist` kanal H,S dengan 16×8 bin (H 0–180, S 0–256), dinormalisasi jumlah = 1 lalu **akar kuadrat** |
| 2 | Tata letak warna Lab | 48 | frame Lab di-resize ke 4×4 (`INTER_AREA`), di-flatten (4×4×3), dibagi 255 |
| 3 | Orientasi tepi | 32 | Sobel 3×3 pada grayscale; magnitudo & orientasi tanpa arah (0–π) ke 8 bin, berbobot magnitudo, untuk 2×2 kuadran; tiap kuadran dinormalisasi jumlah = 1 |
| 4 | Statistik global | 3 | `[proporsi piksel magnitudo > 60, rata-rata gray / 255, std gray / 128]` |

Total 128 + 48 + 32 + 3 = **211**, tipe float32, urutan seperti tabel.

Saat analisis, frame diambil sebanyak *Sampling frame (fps)* di Pengaturan (default 2 fps). Untuk data latih
disarankan mengambil frame dari bagian video yang sudah ditandai per titik (mis. ±40 frame per bagian).

---

## 5. Contoh script training (Python, memakai kode aplikasi)

Jalankan dari folder project dengan Python virtualenv aplikasi
(`backend\.venv\Scripts\python.exe`). Sesuaikan daftar `SECTIONS` dengan data latih Anda:
setiap baris = satu bagian video yang memperlihatkan satu titik.

```python
"""train_titik.py — contoh training manual model pengenalan titik untuk satu jenis simpul."""
import json
import sys
from datetime import datetime

import cv2
import numpy as np

sys.path.insert(0, "backend")
from app.core.templates_config import get_template
from app.services import point_model as PM

TEMPLATE = "terminal"
CLASSES = ["1", "2", "3"]                      # semua titik alur kecuali H
SECTIONS = [                                   # (file video, kode titik, detik awal, detik akhir)
    (r"D:\latih\terminal_A.mp4", "1", 5, 40),
    (r"D:\latih\terminal_A.mp4", "2", 41, 95),
    (r"D:\latih\terminal_A.mp4", "3", 96, 130),
    # ... tambahkan sebanyak mungkin video (disarankan >= 30 video per jenis simpul)
]
FRAMES_PER_SECTION = 40


def section_features(path, t0, t1):
    cap = cv2.VideoCapture(path)
    feats = []
    for t in np.linspace(t0, t1, FRAMES_PER_SECTION):
        cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000)
        ok, frame = cap.read()
        if ok:
            feats.append(PM.frame_descriptor(frame))      # fitur IDENTIK dengan saat analisis
    cap.release()
    return np.stack(feats)


X, y, videos = [], [], []
for path, code, t0, t1 in SECTIONS:
    f = section_features(path, t0, t1)
    X.append(f)
    y.append(np.full(len(f), CLASSES.index(code)))
    videos.append((f, CLASSES.index(code), path))      # untuk validasi silang per video

X, y = np.concatenate(X), np.concatenate(y)
metrics = PM.cross_validate(videos, len(CLASSES)) if len({v[2] for v in videos}) >= 2 else {}
params = PM.train_classifier(X, y, len(CLASSES))

cfg = PM.build_config(params, get_template(TEMPLATE), CLASSES, metrics, {
    "version": 1,
    "trained_at": datetime.now().isoformat(timespec="seconds"),
    "video_count": len({v[2] for v in videos}),
    "frame_count": int(len(X)),
})
out = f"titik_{TEMPLATE}_v1.json"
with open(out, "w", encoding="utf-8") as fh:
    json.dump(cfg, fh, ensure_ascii=False)
PM.PointClassifier.load(out)                           # cek format sebelum dimuat ke web
print("Tersimpan:", out, "| akurasi video:", metrics.get("video_accuracy"))
```

Bila training dilakukan dengan tool lain (scikit-learn, PyTorch, dll.), hasil akhirnya tetap harus berupa
regresi logistik softmax linear dengan input fitur 211 angka di atas, lalu ditulis ke JSON:

* `mean`, `std` = parameter standarisasi fitur (`z = (x − mean) / std`);
* `W` (211 × K) dan `b` (K) = bobot dan bias lapisan linear; probabilitas = `softmax(z · W + b)`.

Contoh dari scikit-learn: `StandardScaler` → `mean = scaler.mean_`, `std = scaler.scale_`;
`LogisticRegression()` (solver `lbfgs`, multinomial) → `W = clf.coef_.T`, `b = clf.intercept_`,
dan `classes` mengikuti urutan `clf.classes_`. Untuk jenis simpul dengan **2 titik**, scikit-learn hanya
menyimpan satu baris bobot (`coef_` berukuran 1 × 211); ubah menjadi dua kolom:
`W = [[-w/2, w/2] for w in coef_[0]]`, `b = [-intercept_[0]/2, intercept_[0]/2]`.

---

## 6. Cara memuat di web

1. Buka **Drone Video Trimmer → Model AI**.
2. Pada kartu **Model pengenalan titik**, klik **Muat file config AI…** lalu pilih file `.json`.
   File divalidasi, disalin ke `data\models\point_classifiers\`, didaftarkan, dan langsung **aktif**.
   (Alternatif: isi path file di kolom bawah lalu klik **Panggil config AI**.)
3. Pastikan statusnya **Aktif** dan kolom *Jenis simpul* sesuai.
4. Video yang dianalisis berikutnya untuk jenis simpul tersebut memakai model ini. Video lama perlu
   **Analisis ulang**. Kandidat dengan keyakinan model ≥ 70% tidak lagi ditandai "perlu verifikasi".

Via API (opsional):

```bash
# unggah file
curl -F "file=@titik_terminal_v1.json" http://127.0.0.1:8000/api/models/point-config/upload
# atau daftarkan dari path lokal
curl -H "Content-Type: application/json" -d "{\"path\": \"D:\\\\model\\\\titik_terminal_v1.json\"}" \
     http://127.0.0.1:8000/api/models/point-config/import
```

---

## 7. Pesan error saat memuat

| Pesan | Penyebab |
|---|---|
| *Bukan file config AI pengenalan titik (format tidak dikenal).* | `format` tidak ada / bukan `dvp-point-classifier`, atau isi file bukan objek JSON |
| *Versi fitur config tidak cocok dengan aplikasi ini.* | `feature.name` bukan `dvp-frame-v1` |
| *Isi config AI rusak atau tidak lengkap.* | `classes` < 2, `mean` bukan 211 angka, atau `W` bukan 211 × K |
| *File config AI kosong.* / *terlalu besar (maks 50 MB)* | file kosong atau > 50 MB |
| Error JSON (mis. *Expecting value*) | file bukan JSON yang valid |

---

## 8. Contoh file minimal untuk uji coba muat

Script berikut membuat file yang **lolos validasi** (bobot acak, **hanya untuk menguji proses muat**,
jangan diaktifkan untuk analisis sungguhan):

```python
import json, random
K, D = 3, 211
cfg = {
    "format": "dvp-point-classifier", "format_version": 1, "kind": "point_classifier",
    "template_code": "terminal", "template_name": "Terminal", "version": 0,
    "classes": ["1", "2", "3"],
    "feature": {"name": "dvp-frame-v1", "dim": D},
    "model": {"type": "softmax_regression",
              "mean": [0.0] * D, "std": [1.0] * D,
              "W": [[random.uniform(-0.1, 0.1) for _ in range(K)] for _ in range(D)],
              "b": [0.0] * K},
    "metrics": {"video_accuracy": None},
}
json.dump(cfg, open("uji_muat_terminal.json", "w", encoding="utf-8"))
```
