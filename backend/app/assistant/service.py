"""Model Builder Assistant — penjadwal harian & siklus automasi.

Siklus untuk satu tanggal data D (berjalan pada D+1 pukul ``run_time``, mis. Jumat 00:01 untuk Kamis):
  1. per simpul terpilih: ambil stream DB livestream tanggal D (00:00–23:59);
  2. buang stream yang sudah pernah diambil atau URL-nya tidak valid;
  3. satu batch Downloader per simpul -> folder unduhan (D, simpul);
  4. unduhan selesai (hook downloader) -> batch Trimmer per simpul dengan profil Assistant -> analisis AI;
  5. analisis selesai -> video hasil dibuat; bila "verifikasi otomatis" aktif: semua kandidat AI
     diverifikasi lalu diekspor ke folder hasil Trimmer (D, simpul).

Hari yang terlewat (komputer mati pada jamnya) dikejar otomatis saat backend menyala lagi.
Setelah semua hari diproses Assistant tidur sendiri; proses yang sudah berjalan tetap diselesaikan.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

from ..core.config import MAX_BATCH_VIDEOS
from ..core.logging_setup import get_logger
from ..database import db
from ..services import batch_service, integration_service
from ..services.timeline_service import NotFound
from .store import (AUTO_PROJECT_NAME, ERROR_RETRY_MINUTES, ConfigError, data_dates, folder_for, iso,
                    missing_folders, model_choice, now, parse_dt, run_at, store)

log = get_logger("assistant")

TICK_SECONDS = 20
_OK = {"success", "skipped"}
_DONE_DAY = {"done", "nothing", "downloading", "analyzing", "exporting"}


def livedb_item_to_entry(item: dict, index: int) -> dict:
    """Satu baris DB livestream -> entri batch Downloader (padanan ``itemToEntry`` di frontend)."""
    notes = [x for x in (item.get("video_title"), f"Petugas: {item['pic']}" if item.get("pic") else None) if x]
    return {
        "id": item.get("id"), "index": index, "location": item.get("location"), "date": item.get("date"),
        "time": item.get("time"), "timezone": None, "weather": item.get("weather"), "wave_height": None,
        "wave_direction": None, "traffic": item.get("traffic"), "traffic_engineering": None, "notes": notes,
        "url_original": item.get("link_live"), "url": item.get("url"), "video_id": item.get("video_id"),
        "filename": item.get("filename") or "", "filename_manual": True, "raw_block": "",
    }


def _loc_name(cfg: dict, loc: int) -> str:
    return cfg["sources"]["location_names"].get(str(loc)) or f"Simpul #{loc}"


class Assistant:
    def __init__(self, downloader_module) -> None:
        self.dl = downloader_module
        self._task: asyncio.Task | None = None
        self._cycle_lock = asyncio.Lock()
        self._fallback_hook = integration_service.auto_batch_from_download

    # ================================================================ siklus hidup
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._loop(), name="model-builder-assistant")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Assistant: tick gagal")
            await asyncio.sleep(TICK_SECONDS)

    # ================================================================ jadwal
    def pending_dates(self, cfg: dict | None = None, due_only: bool = True) -> list[str]:
        """Tanggal data yang belum diproses (dan sudah waktunya bila ``due_only``)."""
        cfg = cfg or store.config()
        days = store.state()["days"]
        t = now()
        out = []
        for d in data_dates(cfg):
            info = days.get(d) or {}
            if info.get("status") in _DONE_DAY:
                continue
            if info.get("status") == "error" and parse_dt(info.get("retry_after")) and t < parse_dt(info["retry_after"]):
                if due_only:
                    continue
            if due_only and t < run_at(cfg, d):
                continue
            out.append(d)
        return out

    def next_run_at(self, cfg: dict | None = None):
        cfg = cfg or store.config()
        days = store.state()["days"]
        times = []
        for d in self.pending_dates(cfg, due_only=False):
            t = run_at(cfg, d)
            retry = parse_dt((days.get(d) or {}).get("retry_after"))
            times.append(max(t, retry) if retry else t)
        return min(times) if times else None

    async def tick(self) -> dict | None:
        """Dipanggil berkala: proses lanjutan setelah analisis + siklus harian yang sudah waktunya."""
        await asyncio.to_thread(self.postprocess)
        cfg = store.config()
        if not cfg["enabled"]:
            return None
        due = self.pending_dates(cfg)
        if not due:
            if not self.pending_dates(cfg, due_only=False):
                self._set_enabled(False)
                store.event("Semua hari automasi sudah diambil — Assistant tidur. Proses berjalan tetap diselesaikan.")
            return None
        if self.busy():
            return None  # satu hari data sekaligus: tunggu unduhan hari sebelumnya selesai
        return await self.run_cycle(due[0], "schedule")

    def _set_enabled(self, on: bool) -> dict:
        cfg = store.config()
        cfg["enabled"] = on
        return store.save_config(cfg)

    def validate_ready(self, cfg: dict, dates: list[str] | None = None) -> None:
        if not cfg["sources"]["location_ids"]:
            raise ConfigError("Pilih minimal satu simpul di Pengaturan Automasi.")
        miss = missing_folders(cfg, dates)
        if miss:
            first = miss[0]
            kind = "unduhan" if first["kind"] == "download" else "hasil Trimmer"
            raise ConfigError(f"{len(miss)} folder belum dipilih (mis. folder {kind} {_loc_name(cfg, first['location_id'])}"
                              f" tanggal {first['date']}). Lengkapi tabel folder per hari & simpul.")

    def activate(self) -> dict:
        cfg = store.config()
        self.validate_ready(cfg)
        if not self.pending_dates(cfg, due_only=False):
            raise ConfigError("Semua hari di jadwal ini sudah diproses. Ubah tanggal mulai / jumlah hari.")
        cfg = self._set_enabled(True)
        nxt = self.next_run_at(cfg)
        store.event(f"Assistant diaktifkan — {cfg['schedule']['days']} hari data, "
                    f"pengambilan berikutnya {nxt.strftime('%d.%m.%Y %H:%M') if nxt else '-'}.")
        return cfg

    def sleep(self) -> dict:
        cfg = self._set_enabled(False)
        store.event("Assistant ditidurkan. Proses yang sudah berjalan tetap diselesaikan.")
        return cfg

    # ================================================================ satu siklus (satu tanggal data)
    def busy(self) -> bool:
        """Masih ada unduhan Assistant yang berjalan."""
        for dl_id in store.state()["dl_batches"]:
            try:
                if not self.dl.jobs.get(dl_id).summary()["finished"]:
                    return True
            except Exception:  # noqa: BLE001 - batch riwayat sudah hilang
                continue
        return False

    def _ensure_db(self) -> None:
        mgr = self.dl.livedb
        if mgr.state == "connected":
            return
        loader = getattr(self.dl, "_config_loader", None)
        try:
            cfg = loader() if loader else mgr.config
            if cfg != mgr.config:
                mgr.update_config(cfg)
            mgr.connect(mgr.config)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"Database livestream tidak terhubung: {e}") from e

    def _collect(self, cfg: dict, data_date: str) -> dict[int, tuple[list[dict], int]]:
        """Per simpul: stream baru tanggal data (terlama dulu) + jumlah URL tidak valid."""
        from ..downloader.livedb.repository import LiveStreamRepository
        self._ensure_db()
        repo = LiveStreamRepository(self.dl.livedb)
        d = date.fromisoformat(data_date)
        seen = set(store.state()["seen_stream_ids"])
        out = {}
        for loc in cfg["sources"]["location_ids"]:
            items, invalid = [], 0
            for it in repo.streams(d, d, int(loc), 2000)["items"]:
                if it["id"] in seen:
                    continue
                if not it.get("url_valid"):
                    invalid += 1
                    continue
                seen.add(it["id"])
                items.append(it)
            items.sort(key=lambda x: (x.get("date") or "", x.get("time") or ""))
            out[int(loc)] = (items, invalid)
        return out

    async def run_now(self) -> dict:
        """Tombol "Jalankan sekarang": proses hari tertunda paling awal yang datanya sudah lengkap."""
        cfg = store.config()
        due = self.pending_dates(cfg)
        if not due:
            # hari yang gagal juga boleh diulang manual tanpa menunggu jeda coba ulang
            t = now()
            due = [d for d in self.pending_dates(cfg, due_only=False) if t >= run_at(cfg, d)]
        if not due:
            nxt = self.next_run_at(cfg)
            raise ConfigError("Tidak ada hari data yang sudah lengkap untuk diambil sekarang."
                              + (f" Pengambilan berikutnya {nxt.strftime('%d.%m.%Y %H:%M')}." if nxt else ""))
        if self.busy():
            raise ConfigError("Unduhan siklus sebelumnya masih berjalan. Tunggu hingga selesai.")
        return await self.run_cycle(due[0], "manual")

    async def run_cycle(self, data_date: str, trigger: str = "manual") -> dict:
        async with self._cycle_lock:
            cfg = store.config()
            run_id = now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
            run: dict[str, Any] = {
                "id": run_id, "trigger": trigger, "data_date": data_date, "started_at": iso(now()),
                "status": "collecting", "found": 0, "queued": 0, "invalid": 0, "groups": [], "message": None,
                "profile": {"trimmer": cfg["trimmer"], "analysis": cfg["analysis"], "models": cfg["models"]},
            }

            def finish(st, status, retry=False):
                run["status"] = status
                st["runs"].insert(0, run)
                st["last_run_at"] = run["started_at"]
                day = {"run_id": run_id, "status": status}
                if retry:
                    day["retry_after"] = iso(now() + timedelta(minutes=ERROR_RETRY_MINUTES))
                st["days"][data_date] = day

            try:
                self.validate_ready(cfg, [data_date])
                found = await asyncio.to_thread(self._collect, cfg, data_date)
                batches = []
                for loc, (items, invalid) in found.items():
                    g = {"location_id": loc, "location_name": _loc_name(cfg, loc), "found": len(items),
                         "invalid": invalid, "queued": 0, "dl_batch_id": None, "trimmer_batch_ids": [],
                         "download_dir": folder_for(cfg, data_date, loc, "download"),
                         "trimmer_dir": folder_for(cfg, data_date, loc, "trimmer"), "error": None}
                    run["groups"].append(g)
                    run["invalid"] += invalid
                    if not items:
                        continue
                    entries = [livedb_item_to_entry(it, i) for i, it in enumerate(items, 1)]
                    try:
                        b = self.dl.jobs.create_batch(
                            entries, output_dir=g["download_dir"], create_dir=True,
                            quality=cfg["download"]["quality"], parallel=cfg["download"]["parallel"],
                            conflict_behavior="skip", report_date=data_date,
                            note=f"Model Builder Assistant · {g['location_name']} · {data_date}")
                    except Exception as e:  # noqa: BLE001 - satu simpul gagal tidak menghentikan simpul lain
                        g["error"] = str(e)
                        continue
                    g.update(queued=len(items), dl_batch_id=b.id)
                    run["found"] += len(items)
                    run["queued"] += len(items)
                    batches.append((b, items, loc))
                errors = [g for g in run["groups"] if g["error"]]
                if errors:
                    run["message"] = "; ".join(f"{g['location_name']}: {g['error']}" for g in errors)
                if not batches:
                    status = "error" if errors else "nothing"
                    store.update_state(lambda st: finish(st, status, retry=bool(errors)))
                    store.event(f"Data {data_date}: " + ("unduhan gagal dibuat — " + run["message"] if errors
                                                         else "tidak ada stream baru untuk simpul terpilih."),
                                "error" if errors else "info", run_id)
                    return run

                def register(st):
                    finish(st, "downloading")
                    for b, items, loc in batches:
                        st["seen_stream_ids"].extend(it["id"] for it in items)
                        st["dl_batches"][b.id] = {"run": run_id, "loc": loc}
                store.update_state(register)
                for b, _, _ in batches:
                    self.dl.jobs.start(b)
                store.event(f"Data {data_date}: mengunduh {run['queued']} video dari {len(batches)} simpul.",
                            "warning" if errors else "info", run_id)
                return run
            except Exception as e:  # noqa: BLE001
                run["message"] = str(e)
                store.update_state(lambda st: finish(st, "error", retry=True))
                store.event(f"Data {data_date}: siklus gagal — {e}", "error", run_id)
                return run

    # ================================================================ unduhan selesai -> Trimmer
    def on_download_finished(self, dl_batch: dict, job_ids: list[str]) -> dict | None:
        """Hook downloader (di thread). Batch milik Assistant -> batch Trimmer dengan profilnya;
        batch lain diteruskan ke automasi Trimmer bawaan (Pengaturan)."""
        st = store.state()
        ref = st["dl_batches"].get(dl_batch.get("id"))
        run = next((r for r in st["runs"] if r["id"] == ref["run"]), None) if ref else None
        if not run:
            return self._fallback_hook(dl_batch, job_ids)
        group = next((g for g in run["groups"] if g["location_id"] == ref["loc"]), None) or {}
        try:
            created = self._trimmer_batches(dl_batch, job_ids, run, ref["loc"], group)
        except Exception as e:
            store.event(f"{group.get('location_name')} {run['data_date']}: batch Trimmer gagal dibuat: {e}",
                        "error", run["id"])
            raise
        ids = [b["id"] for b in created]

        def upd(s):
            for r in s["runs"]:
                if r["id"] != run["id"]:
                    continue
                for g in r["groups"]:
                    if g["location_id"] == ref["loc"]:
                        g["trimmer_batch_ids"] = sorted(set(g.get("trimmer_batch_ids") or []) | set(ids))
                r["status"] = "analyzing" if any(g.get("trimmer_batch_ids") for g in r["groups"]) else "done"
                s["days"].setdefault(r["data_date"], {})["status"] = r["status"]
        store.update_state(upd)
        name = group.get("location_name") or "Simpul"
        if ids:
            n = sum(b["videos"] for b in created)
            store.event(f"{name} {run['data_date']}: {n} video masuk Trimmer"
                        + (" — analisis AI dimulai." if created[0]["started"] else "."), run_id=run["id"])
        else:
            store.event(f"{name} {run['data_date']}: tidak ada video yang berhasil diunduh.", "warning", run["id"])
        return {"batches": created}

    def _project(self, trimmer: dict) -> dict:
        pid = int(trimmer.get("project_id") or 0)
        if pid:
            try:
                return batch_service.get_project(pid)
            except NotFound:
                log.warning("Proyek Assistant #%s tidak ada lagi; memakai proyek bawaan.", pid)
        row = db.query_one("SELECT id FROM projects WHERE name=? ORDER BY id DESC LIMIT 1", (AUTO_PROJECT_NAME,))
        if row:
            return batch_service.get_project(row["id"])
        return batch_service.create_project(AUTO_PROJECT_NAME, "terminal",
                                            "Dibuat otomatis oleh Model Builder Assistant")

    def _trimmer_batches(self, dl_batch: dict, job_ids: list[str], run: dict, loc: int, group: dict) -> list[dict]:
        wanted = set(job_ids)
        vids = []
        for j in dl_batch.get("jobs") or []:
            if j.get("id") in wanted and j.get("status") in _OK and j.get("output_path"):
                v = integration_service._job_entry(dl_batch, j)
                if v["exists"]:
                    vids.append(v)
        if not vids:
            return []
        tr = run["profile"]["trimmer"]
        project = self._project(tr)
        chunks = [vids[i:i + MAX_BATCH_VIDEOS] for i in range(0, len(vids), MAX_BATCH_VIDEOS)]
        label = f"{group.get('location_name') or 'Simpul'} {run['data_date']}"
        created = []
        for n, chunk in enumerate(chunks, 1):
            name = f"Assistant · {label}" + (f" ({n}/{len(chunks)})" if len(chunks) > 1 else "")
            b = batch_service.create_batch(project["id"], name, tr["final_duration"], tr["trip_mode"],
                                           tr["concurrency"], "per_final")
            # daftarkan lebih dulu agar worker langsung memakai profil Assistant
            store.update_state(lambda s, bid=b["id"]: s["trimmer_batches"].__setitem__(
                str(bid), {"run": run["id"], "loc": loc}))
            try:
                integration_service.import_videos(b["id"], [{"path": v["path"], "info": v["info"]} for v in chunk])
            except Exception:
                batch_service.delete_batch_if_empty(b["id"])
                raise
            self._apply_model_template(b["id"], model_choice(run, loc), label)
            started = False
            if tr.get("auto_start", True):
                batch_service.start_batch(b["id"])
                started = True
            created.append({"id": b["id"], "name": name, "project_id": project["id"],
                            "project_name": project["name"], "videos": len(chunk), "started": started,
                            "final_duration": tr["final_duration"]})
        return created

    def _apply_model_template(self, batch_id: int, model_id: int, label: str) -> None:
        """Model titik dipilih per simpul: jenis lokasi video mengikuti jenis model tersebut, karena titik
        pemantauan model harus sama dengan template analisis."""
        if model_id <= 0:
            return
        m = db.get("model_configurations", model_id)
        tcode = ((m or {}).get("params") or {}).get("template_code")
        if not m or m.get("kind") != "point_classifier" or not tcode:
            store.event(f"{label}: model #{model_id} tidak ditemukan — memakai model aktif.", "warning")
            return
        db.execute("UPDATE source_videos SET template_code=? WHERE batch_id=? AND COALESCE(template_code,'')<>?",
                   (tcode, batch_id, tcode))

    # ================================================================ analisis selesai -> hasil & ekspor
    def postprocess(self) -> list[int]:
        """Batch Trimmer Assistant yang analisisnya selesai: buat video hasil (tiap video sumber = 1 hasil);
        bila verifikasi otomatis aktif, verifikasi semua kandidat AI lalu ekspor ke folder hasil."""
        from ..services import export_service, timeline_service
        st = store.state()
        done_ids = []
        for bid_s, ref in st["trimmer_batches"].items():
            bid = int(bid_s)
            if bid in st["postprocessed"]:
                continue
            try:
                b = batch_service.get_batch(bid)
            except Exception:  # noqa: BLE001 - batch dihapus operator
                done_ids.append(bid)
                continue
            s = b["stats"]
            if b["status"] in ("running", "queued", "paused", "draft") or s["waiting"] or s["processing"]:
                continue
            own = store.owner_of_trimmer_batch(bid)
            if not own:
                continue
            run, group = own
            tr = run["profile"]["trimmer"]
            label = f"{group.get('location_name') or 'Simpul'} {run.get('data_date')}"
            finals, exported, errors = 0, 0, []
            if b["status"] not in ("failed", "cancelled"):
                for it in batch_service.list_items(bid):
                    if it.get("status") not in ("review", "done") or not it.get("duration"):
                        continue
                    try:
                        if tr.get("auto_verify"):
                            timeline_service.verify_all(it["video_id"])
                        f = timeline_service.create_video_output(it["video_id"], tr["final_duration"])
                        finals += 1
                        if tr.get("auto_verify"):
                            export_service.start_export(f["id"], "final")
                            exported += 1
                    except Exception as e:  # noqa: BLE001 - satu video gagal tidak menghentikan yang lain
                        errors.append(f"{it.get('filename')}: {e}")
            done_ids.append(bid)
            if tr.get("auto_verify"):
                msg = f"{label}: {exported} video diverifikasi otomatis & diekspor ke {group.get('trimmer_dir')}."
            else:
                msg = f"{label}: analisis selesai, {finals} video hasil menunggu review operator di Trimmer."
            if errors:
                msg += f" {len(errors)} gagal: " + "; ".join(errors[:3])
            store.event(msg, "warning" if errors else "info", run["id"])
        if done_ids:
            def upd(s):
                s["postprocessed"] = sorted(set(s["postprocessed"]) | set(done_ids))
                for r in s["runs"]:
                    bids = [b for g in r.get("groups") or [] for b in g.get("trimmer_batch_ids") or []]
                    if bids and all(b in s["postprocessed"] for b in bids) and r["status"] == "analyzing":
                        r["status"] = "exporting" if r["profile"]["trimmer"].get("auto_verify") else "done"
                        s["days"].setdefault(r["data_date"], {})["status"] = r["status"]
            store.update_state(upd)
        return done_ids

    # ================================================================ status untuk widget
    def _export_counts(self, bid: int) -> dict:
        rows = db.query("""SELECT e.status FROM export_jobs e JOIN final_videos f ON f.id = e.final_video_id
                           WHERE f.batch_id=? AND e.kind='final'""", (bid,))
        c = {"total": len(rows), "done": 0, "failed": 0, "active": 0}
        for r in rows:
            if r["status"] == "done":
                c["done"] += 1
            elif r["status"] == "failed":
                c["failed"] += 1
            else:
                c["active"] += 1
        return c

    def status(self) -> dict:
        cfg, st = store.config(), store.state()
        activities = []
        downloading = analyzing = exporting = False
        for run in st["runs"][:10]:
            for g in run.get("groups") or []:
                name = f"{g['location_name']} · {run.get('data_date')}"
                if g.get("dl_batch_id"):
                    try:
                        s = self.dl.jobs.get(g["dl_batch_id"]).summary()
                        if not s["finished"]:
                            downloading = True
                            fin = s["success"] + s["skipped"] + s["failed"] + s["cancelled"]
                            activities.append({
                                "kind": "download", "run_id": run["id"], "label": f"Unduh — {name}",
                                "done": s["success"] + s["skipped"], "failed": s["failed"], "total": s["total"],
                                "progress": round(fin / max(1, s["total"]), 3), "link": "/downloader/"})
                    except Exception:  # noqa: BLE001
                        pass
                for bid in g.get("trimmer_batch_ids") or []:
                    try:
                        b = batch_service.get_batch(int(bid))
                    except Exception:  # noqa: BLE001 - batch dihapus operator
                        continue
                    link = f"/trimmer/#/batches/{b['id']}"
                    if b["status"] in ("running", "queued", "paused"):
                        analyzing = analyzing or b["status"] != "paused"
                        s = b["stats"]
                        activities.append({
                            "kind": "analysis", "run_id": run["id"], "batch_id": b["id"],
                            "label": f"Analisis AI — {name}" + (" (dijeda)" if b["status"] == "paused" else ""),
                            "done": s["completed"], "failed": s["failed"], "total": s["total"],
                            "progress": s["progress"], "eta_seconds": s.get("eta_seconds"), "link": link})
                    elif int(bid) in st["postprocessed"]:
                        e = self._export_counts(int(bid))
                        if e["active"]:
                            exporting = True
                            fin = e["done"] + e["failed"]
                            activities.append({
                                "kind": "export", "run_id": run["id"], "batch_id": b["id"],
                                "label": f"Ekspor hasil — {name}", "done": e["done"], "failed": e["failed"],
                                "total": e["total"], "progress": round(fin / max(1, e["total"]), 3), "link": link})
        busy = downloading or analyzing or exporting
        nxt = self.next_run_at(cfg) if cfg["enabled"] else None
        if not cfg["enabled"]:
            phase, label = "sleeping", "Tidur — menyelesaikan proses berjalan" if busy else "Tidur"
        elif downloading:
            phase, label = "downloading", "Mengunduh video"
        elif analyzing:
            phase, label = "analyzing", "Menganalisis video"
        elif exporting:
            phase, label = "exporting", "Mengekspor hasil"
        else:
            phase, label = "waiting", "Menunggu jadwal berikutnya"
        dates = data_dates(cfg)
        days = [{"date": d, "run_at": iso(run_at(cfg, d)), **(st["days"].get(d) or {"status": "pending"})}
                for d in dates]
        last = st["runs"][0] if st["runs"] else None
        return {
            "enabled": cfg["enabled"], "phase": phase, "phase_label": label, "busy": busy,
            "next_run_at": iso(nxt), "last_run_at": st.get("last_run_at"),
            "schedule": cfg["schedule"], "days": days,
            "auto_verify": cfg["trimmer"]["auto_verify"],
            "locations": [_loc_name(cfg, i) for i in cfg["sources"]["location_ids"]],
            "activities": activities,
            "last_run": {k: last.get(k) for k in ("id", "trigger", "data_date", "started_at", "status", "found",
                                                   "queued", "message")} if last else None,
            "events": st["events"][:12],
            "db_state": getattr(self.dl.livedb, "state", None),
            "missing_folders": len(missing_folders(cfg)),
        }

    def reset_seen(self) -> int:
        n = len(store.state()["seen_stream_ids"])
        store.update_state(lambda s: s.update(seen_stream_ids=[]))
        store.event(f"Daftar stream yang sudah diambil dikosongkan ({n} stream).")
        return n

    def reset_day(self, data_date: str) -> None:
        """Izinkan satu hari data diambil ulang (stream yang sudah diunduh tetap dilewati)."""
        store.update_state(lambda s: s["days"].pop(data_date, None))
        store.event(f"Data {data_date} ditandai untuk diambil ulang.")
