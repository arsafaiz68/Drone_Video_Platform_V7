# Panduan: Unduh Video dari Database Live Streaming (Strategi)

Menu **Drone Video Downloader → tab "Database Live Streaming"** membaca daftar link live streaming
YouTube dari PostgreSQL (`public.mst_live_streaming`), lalu mengunduh video terpilih (satu, beberapa,
atau semua) lewat engine batch yt-dlp + FFmpeg yang sama dengan mode Laporan WhatsApp.

## 1. Pemasangan

1. Salin `backend\.env.example` menjadi `backend\.env` (bila belum ada), lalu isi:

   ```ini
   DB_HOST_STRATEGI=192.168.59.128
   DB_PORT_STRATEGI=5432
   DB_DATABASE_STRATEGI=nama_database
   DB_USERNAME_STRATEGI=user_readonly
   DB_PASSWORD_STRATEGI=********
   # opsional (detik)
   # DB_CONNECT_TIMEOUT_STRATEGI=5
   # DB_QUERY_TIMEOUT_STRATEGI=20
   ```

   Variabel yang sama juga dibaca dari `.env` di folder utama platform (yang di `backend\.env` diutamakan).
2. Jalankan `start.bat` — dependensi baru (`pg8000`, driver PostgreSQL pure-Python) terpasang otomatis
   dari `backend\requirements.txt`. Tidak perlu libpq / PostgreSQL client.
3. Buka `http://127.0.0.1:8000/downloader/` → tab **Database Live Streaming**.

## 2. Pemakaian

1. **Koneksi Database** — diatur **hanya** lewat `backend\.env` (lihat bagian Pemasangan) karena memuat
   password rahasia. Tidak ada form pengaturan di UI dan password tidak pernah dikirim ke browser.
   Koneksi tersambung otomatis saat aplikasi dibuka; `.env` dibaca ulang setiap *Sambungkan ulang*, jadi
   perubahan `.env` tidak perlu restart. Halaman utama hanya menampilkan status (*Database ✓/✗*), dan di
   Downloader tampil status koneksi + tombol *Sambungkan ulang*.
2. **Pilih Video** — filter *Tempat/Lokasi* (dari `mst_lokasi_livestreaming`, urut `order_simpul`) dan
   *Start/End Date*, lalu *Tampilkan*. Centang baris atau *Select All*. Tombol **Cek** / *Cek Stream Terpilih*
   memeriksa ketersediaan & resolusi di YouTube tanpa mengunduh.
3. **Folder Tujuan** dan **Pengaturan Download** → *Mulai Batch*.

Nama file: `YYYY-MM-DD_HH-MM_Nama_Lokasi_videoId.mp4`, mis. `2025-03-27_14-00_Pel_Merak_oI_vvooixFU.mp4`
(nama ganda otomatis diberi `_2`, `_3`). Metadata (lokasi, tanggal, jam, cuaca, lalin) ikut dicatat di
`_info_video_drone.json` sehingga Drone Video Trimmer tetap dapat membacanya.

Video yang masih **live**, **belum mulai**, **privat**, atau **dihapus** ditandai *Gagal* dengan alasan
yang jelas; antrean video lain tetap berjalan. Video yang gagal karena jaringan dicoba ulang otomatis,
dan semua yang gagal bisa diulang dengan tombol *Ulangi*.

## 3. Keamanan & ketahanan

| Aspek | Perilaku |
|---|---|
| Read-only | Sesi diset `TRANSACTION READ ONLY` (server menolak penulisan) + backend hanya menerima `SELECT`/`WITH`. |
| Server/VPN mati | Koneksi gagal paling lama `DB_CONNECT_TIMEOUT_STRATEGI` (5 dtk) dengan pesan spesifik: timeout/VPN, port ditolak, DNS, password salah, pg_hba, database tidak ada. |
| Query lambat | `statement_timeout` server (20 dtk) + timeout socket. |
| UI tidak freeze | Semua query berjalan di threadpool backend; pool maksimal 4 koneksi. |
| Koneksi putus di tengah jalan | Status berubah ke *Error*; klik *Connect* untuk menyambung ulang. |
| Akses | Endpoint hanya melayani `127.0.0.1` (sama seperti modul downloader lainnya). |

## 4. Query SQL

```sql
-- Dropdown lokasi
SELECT l.id, l.nama_lokasi, l.kategori, l.order_simpul
FROM public.mst_lokasi_livestreaming AS l
ORDER BY l.order_simpul ASC NULLS LAST, l.nama_lokasi ASC;

-- Daftar video (kondisi tanggal/lokasi hanya ditambahkan bila filternya diisi)
SELECT s.id::text AS id, s.tanggal, s.jam, s.link_live, s.video_id, s.video_title,
       s.lokasi, s.id_lokasi_livestreaming AS id_lokasi, l.nama_lokasi, l.kategori,
       s.kondisi_cuaca, s.kondisi_lalu_lintas, s.person_in_charge
FROM public.mst_live_streaming AS s
LEFT JOIN public.mst_lokasi_livestreaming AS l ON l.id = s.id_lokasi_livestreaming
WHERE s.deleted_at IS NULL
  AND s.tanggal >= :start            -- 00:00 tanggal mulai
  AND s.tanggal <  :end_excl         -- 00:00 sehari SETELAH tanggal akhir
  AND s.id_lokasi_livestreaming = :lokasi
ORDER BY s.tanggal DESC, s.jam DESC NULLS LAST, l.order_simpul ASC NULLS LAST
LIMIT :limit;
```

- `LEFT JOIN` agar baris tanpa `id_lokasi_livestreaming` tetap tampil (nama diambil dari kolom `lokasi`).
- Rentang setengah-terbuka pada `tanggal` (bukan `tanggal::date BETWEEN`) menjaga index tetap terpakai.
- Rekomendasi index untuk admin database (modul ini sendiri tidak menulis ke DB):

  ```sql
  CREATE INDEX IF NOT EXISTS idx_mls_aktif_tanggal_lokasi
      ON public.mst_live_streaming (tanggal, id_lokasi_livestreaming)
      WHERE deleted_at IS NULL;
  ```

## 5. Endpoint API (`/api/downloader/livedb`)

| Metode | Path | Fungsi |
|---|---|---|
| GET | `/status` | Status koneksi + konfigurasi (tanpa password) |
| POST | `/test` | Test Connection (body: host, port, database, username, password?) |
| POST | `/connect` · `/disconnect` | Buka / tutup pool koneksi |
| PUT | `/config` | Simpan konfigurasi (tanpa password) tanpa connect |
| GET | `/locations` | Daftar lokasi (urut `order_simpul`) |
| GET | `/streams?start=&end=&location_id=&limit=` | Daftar video + nama file + validasi URL |
| POST | `/probe` | Preview / cek stream (status live, resolusi, ukuran) |

Unduhan memakai endpoint yang sudah ada: `POST /api/downloader/batches`.

## 6. Kode

- Backend: `backend/app/downloader/livedb/` — `config.py`, `connection.py` (pool, read-only, terjemahan error),
  `repository.py` (SQL), `naming.py`, `probe.py`, `router.py`.
- Frontend: `frontend/src/downloader/components/livedb/` — `DbConnectionPanel.tsx`, `LiveStreamBrowser.tsx`,
  `StreamProbeDialog.tsx`, `probe.tsx`.
- Pengujian: `tests/downloader/test_livedb.py` (tanpa server PostgreSQL; memakai koneksi tiruan).
