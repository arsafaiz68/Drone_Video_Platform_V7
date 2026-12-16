# Menambahkan Model AI Lokal

## Yang berjalan tanpa model (aktif sekarang)

| Fitur | Teknik |
|---|---|
| Sampling frame | OpenCV `VideoCapture` (akselerasi HW bila tersedia), fallback pipe FFmpeg |
| Ketajaman / buram | varians Laplacian (peringkat persentil per video) |
| Eksposur & kontras | rata-rata dan simpangan intensitas |
| Kestabilan & arah gerak kamera | `cv2.phaseCorrelate` antarframe (dx, dy, respons) + jitter |
| Perubahan adegan & kemiripan | histogram HSV (jarak Bhattacharyya) |
| Aktivitas objek (heuristik) | gerak residual setelah kompensasi gerak kamera + kepadatan tepi Canny |
| Putar balik | kemiripan "cermin" frame sebelum/sesudah + pembalikan vektor gerak kamera |
| Estimasi titik | pembagian temporal sesuai urutan & bobot zona template, dirapikan ke batas perubahan adegan |

Hasil ini **kandidat awal**: keyakinan label titik sengaja rendah (±35%) dan setiap kandidat bertanda
"perlu verifikasi operator". Kondisi lalu lintas default **Tidak Teridentifikasi**.

## Pengenalan titik pemantauan — config AI (menu **Model AI**)

Training model pengenalan titik dilakukan **manual di luar aplikasi**. Hasilnya berupa file config AI (JSON) yang
dimuat di **Model AI → Model pengenalan titik**:

* **Muat file config AI…** — pilih file `.json` dari komputer; file disalin ke `data\models\point_classifiers\`,
  divalidasi, didaftarkan, dan langsung diaktifkan; atau
* isi **path file config AI** yang sudah ada di komputer ini lalu klik **Panggil config AI**.

Satu config aktif per jenis simpul; config lain untuk jenis simpul yang sama otomatis dinonaktifkan.

Format file yang diterima (`point_model.validate_config`):

```json
{
  "format": "dvp-point-classifier", "format_version": 1, "kind": "point_classifier",
  "template_code": "terminal", "template_name": "Terminal",
  "classes": ["1", "2", "3"],
  "feature": {"name": "dvp-frame-v1", "dim": 211},
  "model": {"type": "softmax_regression", "mean": [...211], "std": [...211], "W": [[...3] x 211], "b": [...3]},
  "metrics": {"video_accuracy": 0.92},
  "version": 1
}
```

Fitur per frame harus dihitung dengan `point_model.frame_descriptor()` (frame diperkecil ke lebar 160 px) agar sama
persis dengan yang dipakai saat analisis; `point_model.train_classifier()` dan `build_config()` dapat dipakai untuk
membuat file ini dari data latih. `classes` = kode titik alur (tanpa Home Point) sesuai urutan template.

Analisis video untuk jenis simpul tersebut lalu memakai model: setiap frame diberi probabilitas titik, zona titik
disusun berurutan sesuai lintasan (dynamic programming), termasuk titik putar balik pada mode pergi & kembali.
Keyakinan kandidat = rata-rata probabilitas model; kandidat ≥ 70% tidak lagi ditandai "perlu verifikasi".
Video lama perlu **Analisis ulang**. Model detektor objek dimuat terpisah sebagai file ONNX (bagian berikut).

## Detektor objek (kendaraan, bus, orang)

Aplikasi memuat model **YOLOv8 / YOLO11 format ONNX** melalui OpenCV DNN (target CUDA bila OpenCV dibangun
dengan CUDA, selain itu CPU). Kelas COCO yang dipakai: person, bicycle, car, motorcycle, bus, truck.

Langkah (dilakukan sekali di komputer yang terhubung internet, lalu salin filenya):

```bash
pip install ultralytics
yolo export model=yolov8n.pt format=onnx imgsz=640 opset=12
```

1. Salin `yolov8n.onnx` ke `data\models\`.
2. Buka **Model AI** → model otomatis terdeteksi; atau daftarkan path & ambang keyakinan di form, lalu aktifkan.
3. Analisis ulang video. Skor aktivitas kini dari jumlah objek; saran kondisi lalu lintas muncul dengan tanda `*`
   (belum tervalidasi). Operator tetap menetapkan kondisi akhir.

**YOLOX (OpenCV Zoo)** juga didukung: file ONNX yang namanya mengandung `yolox` (atau params `"format": "yolox"`)
dibaca dengan decoder YOLOX (input RGB letterbox 640, keluaran mentah `(1, 8400, 85)` di-decode per grid stride 8/16/32).
Terpasang: `data\models\yolox_s_coco_2022nov.onnx` — YOLOX-S COCO dari katalog
`DVP_AI_Training_Export_Patch50_HF30.json` (`opencv_zoo_yolox_s`, SHA-256
`c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063`, lisensi Apache-2.0). Model umum COCO,
**belum divalidasi untuk footage drone**.

Model kustom (mis. dilatih khusus footage drone/top-down) dapat dipakai selama keluaran ONNX berformat
`(1, 4+C, N)` gaya YOLOv8 dengan indeks kelas COCO di atas; ubah `COCO_RELEVANT`/`VEHICLE_IDS` di
`backend/app/services/ai_service.py` bila indeks kelas berbeda.

Untuk mengaktifkan CUDA pada OpenCV DNN diperlukan build OpenCV dengan CUDA (paket pip standar `opencv-python`
hanya CPU). Encoding NVENC di FFmpeg tetap berfungsi tanpa itu. Status ditampilkan di Pengaturan → Perangkat.

## Antarmuka integrasi untuk model lain

* `ai_service.Detector` — kelas dasar `detect(frame_bgr) -> [(class_id, conf)]`. Buat subkelas (mis. ONNX Runtime,
  TensorRT, PyTorch) lalu kembalikan dari `load_detector()`.
* **Pengenalan titik/landmark**: `point_model.py` (fitur, model, format config), `point_config_service.py` (muat/aktifkan config) dan `ai_service.model_zones()` /
  `model_turnaround()`. Tanpa model aktif, titik diestimasi temporal di `split_leg()`.
* **Klasifikasi lalu lintas**: ganti `suggest_traffic()` dengan model terlatih dan tandai `validated=1`
  pada konfigurasi model setelah diuji.

## Dataset dari koreksi operator

Tabel `operator_feedback` merekam setiap verifikasi, koreksi timestamp/titik/arah, penolakan kandidat, pemilihan
kandidat ke video final, dan penetapan kondisi lalu lintas, lengkap dengan: template, titik, arah, timestamp awal
& akhir, label putar balik, fitur visual (kualitas, kecerahan, porsi buram), proyek & video sumber, label kualitas,
label lalu lintas. Ekspor melalui **Model AI → Ekspor dataset (JSONL)** ke `data\models\dataset\`.

Alur yang disarankan: kumpulkan ≥ beberapa ratus segmen terverifikasi per template → ekstrak frame dari
`video_path` + timestamp → latih klasifikator titik/scene dan klasifikator kepadatan → ekspor ONNX → validasi
pada data uji terpisah → daftarkan dengan centang "sudah divalidasi".
