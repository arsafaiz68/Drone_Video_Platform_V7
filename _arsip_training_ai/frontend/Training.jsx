import { useEffect, useRef, useState } from "react";
import LivedbPickModal from "../components/LivedbPickModal.jsx";
import VideoPlayer from "../components/VideoPlayer.jsx";
import YouTubePlayer from "../components/YouTubePlayer.jsx";
import { Card, Empty, ErrorBox, Loading, Modal, Notice, ProgressBar, Segmented, Stat, StatusBadge, Tag,
  useAction, useConfirm } from "../components/ui.jsx";
import { navigate, useLoad, usePolling } from "../hooks/useApi.js";
import { api, fmtDate, fmtSec, parseTime } from "../services/api.js";

const pct = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);
const sec = (v) => (v === "" || v == null ? null : parseTime(v));
const show = (v) => (v == null ? "" : Number(v).toFixed(1));

/** Satu baris titik: tandai awal/akhir dari posisi pemutar, putar bagian, simpan. */
function SectionRow({ video, point, section, playerRef, run, onChanged }) {
  const [f, setF] = useState({ start: show(section?.t_start), end: show(section?.t_end) });
  useEffect(() => setF({ start: show(section?.t_start), end: show(section?.t_end) }), [section?.t_start, section?.t_end]);
  const now = () => (playerRef.current ? playerRef.current.currentTime().toFixed(1) : "");
  const dirty = f.start !== show(section?.t_start) || f.end !== show(section?.t_end);
  const save = () => run(async () => {
    const a = sec(f.start), b = sec(f.end);
    if (a == null || b == null || Number.isNaN(a) || Number.isNaN(b)) throw new Error("Isi awal dan akhir (detik atau m:ss).");
    return api.trainingSetSection(video.id, point.code, { t_start: a, t_end: b });
  }, `Bagian titik ${point.code} disimpan`).then((r) => r && onChanged(r));
  return (
    <tr className={section ? "" : "row-missing"}>
      <td className="nowrap"><span className={`pt-dot pt-${point.code}`} /> <b>T{point.code}</b></td>
      <td className="small">{point.name}</td>
      <td><div className="time-input"><input className="mono" value={f.start} placeholder="awal" onChange={(e) => setF({ ...f, start: e.target.value })} />
        <button title="Ambil posisi pemutar sebagai awal" onClick={() => setF({ ...f, start: now() })}>⌖</button></div></td>
      <td><div className="time-input"><input className="mono" value={f.end} placeholder="akhir" onChange={(e) => setF({ ...f, end: e.target.value })} />
        <button title="Ambil posisi pemutar sebagai akhir" onClick={() => setF({ ...f, end: now() })}>⌖</button></div></td>
      <td className="mono">{section ? fmtSec(section.t_end - section.t_start) : "–"}</td>
      <td>{section ? <StatusBadge status={section.status} label={section.status_label} /> : <Tag tone="warn">Belum ditandai</Tag>}
        {section?.error && <div className="small text-err">{section.error}</div>}</td>
      <td className="nowrap">
        <button className="btn btn-sm" disabled={sec(f.start) == null || sec(f.end) == null}
          onClick={() => playerRef.current?.playRange(sec(f.start), sec(f.end))} title="Putar bagian ini">▶</button>
        <button className="btn btn-sm btn-primary" disabled={!dirty} onClick={save}>Simpan</button>
        {section && <button className="btn btn-sm btn-ghost" onClick={() => run(() => api.trainingDeleteSection(video.id, point.code), "Bagian dihapus").then((r) => r && onChanged(r))}>Hapus</button>}
      </td>
    </tr>
  );
}

/** Editor penandaan bagian setiap titik pada satu video latih. */
function SectionEditor({ videoId, points, onChanged, onNext }) {
  const v = useLoad(() => api.trainingVideo(videoId), [videoId]);
  const playerRef = useRef(null);
  const [run] = useAction();
  const [source, setSource] = useState("youtube");
  const [ytDur, setYtDur] = useState(null);
  const video = v.data;
  const busy = video && (["queued", "downloading", "probing"].includes(video.status) || video.sections.some((s) => ["queued", "extracting"].includes(s.status)));
  usePolling(v.reload, 1500, !!busy);
  if (!video) return v.error ? <ErrorBox error={v.error} onRetry={v.reload} /> : <Loading />;
  const byPoint = Object.fromEntries(video.sections.map((s) => [s.point_code, s]));
  const changed = (r) => { v.setData(r); onChanged(); };
  const isYt = !!video.youtube_id;
  const useYt = isYt && (source === "youtube" || video.status !== "ready");
  const canMark = video.status === "ready" || isYt;
  const markers = video.sections.map((s) => ({ start: s.t_start, end: s.t_end, className: `pt-bg-${s.point_code}`, title: `Titik ${s.point_code}` }));
  return (
    <Card title={`Tandai titik — ${video.filename}`} actions={<div className="row">
      {video.complete ? <Tag tone="ok">Lengkap</Tag> : <Tag tone="warn">{video.points_marked}/{video.points_total} titik ditandai</Tag>}
      <button className="btn btn-sm" onClick={onNext}>Video berikutnya yang belum lengkap →</button>
    </div>}>
      {isYt && <div className="row" style={{ marginBottom: 8, flexWrap: "wrap" }}>
        <Segmented value={useYt ? "youtube" : "file"} onChange={setSource}
          options={[{ value: "youtube", label: "Putar dari YouTube" }, { value: "file", label: "File unduhan", disabled: video.status !== "ready" }]} />
        <a className="small" href={video.source_url} target="_blank" rel="noreferrer">Buka di YouTube ↗</a>
        {video.status === "downloading" && <div style={{ flex: 1, minWidth: 200 }}><ProgressBar small value={video.progress || 0}
          label={`Mengunduh untuk ekstraksi fitur ${Math.round((video.progress || 0) * 100)}%`} /></div>}
        {["queued", "probing"].includes(video.status) && <span className="small muted">{video.status_label}…</span>}
      </div>}
      {video.status === "failed" && <Notice tone="err" title={isYt ? "Unduhan gagal" : "Video tidak dapat dibaca"}>{video.error}
        {isYt && <div className="small">Penandaan tetap bisa dilakukan lewat YouTube; klik "Coba lagi" di daftar video untuk mengunduh ulang. Fitur baru diekstrak setelah unduhan berhasil.</div>}</Notice>}
      {!canMark ? (
        video.status !== "failed" && <Loading text="Membaca video & menyiapkan preview…" />
      ) : <>
        {useYt
          ? <YouTubePlayer key={video.youtube_id} ref={playerRef} videoId={video.youtube_id} duration={video.duration} onDuration={setYtDur} markers={markers} />
          : <VideoPlayer ref={playerRef} src={api.trainingStreamUrl(video.id)} duration={video.duration} markers={markers} />}
        {isYt && video.status !== "ready" && <p className="small muted">Tanda titik disimpan sekarang; fitur diekstrak otomatis setelah unduhan selesai.
          {ytDur ? ` Durasi video ${fmtSec(ytDur)}.` : ""}</p>}
        <p className="small muted">Putar video, lalu untuk setiap titik klik ⌖ saat titik mulai terlihat (awal) dan saat titik selesai (akhir), kemudian Simpan.
          Setiap detik video hanya boleh milik satu titik. Home Point tidak perlu ditandai.</p>
        <table className="table table-compact">
          <thead><tr><th>Titik</th><th>Nama</th><th>Awal (dtk)</th><th>Akhir (dtk)</th><th>Durasi</th><th>Status</th><th /></tr></thead>
          <tbody>{points.map((p) => <SectionRow key={p.code} video={video} point={p} section={byPoint[p.code]} playerRef={playerRef} run={run} onChanged={changed} />)}</tbody>
        </table>
      </>}
    </Card>
  );
}

function ModelResult({ m }) {
  const met = m.metrics || {};
  const codes = Object.keys(m.counts || {});
  return (
    <div>
      <div className="stats">
        <Stat label="Ketepatan titik (validasi silang)" value={pct(met.video_accuracy)} tone={met.video_accuracy >= 0.8 ? "ok" : "err"} />
        <Stat label="Ketepatan per frame" value={pct(met.frame_accuracy)} />
        <Stat label="Video latih" value={m.sample_count} />
        <Stat label="Frame dipelajari" value={m.frame_count} />
      </div>
      {met.video_accuracy != null && met.video_accuracy < 0.8 && <Notice tone="warn" title="Ketepatan masih rendah">
        Tambah video yang lebih beragam (waktu, cuaca, ketinggian, lokasi berbeda) atau periksa bagian titik yang salah tandai, lalu latih ulang.</Notice>}
      {met.confusion && <table className="table table-compact">
        <thead><tr><th>Titik sebenarnya ↓ / dikenali sebagai →</th>{codes.map((c) => <th key={c} className="center">T{c}</th>)}<th>Ketepatan</th></tr></thead>
        <tbody>{met.confusion.map((row, i) => (
          <tr key={codes[i]}><td>T{codes[i]} · {m.point_names?.[codes[i]]}</td>
            {row.map((x, j) => <td key={j} className="center mono" style={i === j ? { fontWeight: 700 } : x ? { color: "#b91c1c" } : undefined}>{x}</td>)}
            <td className="mono">{pct(met.per_class_recall?.[i])}</td></tr>))}</tbody>
      </table>}
    </div>
  );
}

export default function Training({ query }) {
  const tmpls = useLoad(() => api.templates(), []);
  const templateCode = query.template || "pelabuhan";
  const videoId = query.video ? Number(query.video) : null;
  const ov = useLoad(() => api.trainingOverview(templateCode), [templateCode]);
  const vids = useLoad(() => api.trainingVideos(templateCode), [templateCode]);
  const [prog, setProg] = useState(null);
  const [pathsOpen, setPathsOpen] = useState(false);
  const [pathsText, setPathsText] = useState("");
  const [dbOpen, setDbOpen] = useState(false);
  const fileRef = useRef(null);
  const [run, busy] = useAction();
  const confirm = useConfirm();
  const d = ov.data;
  const list = vids.data || [];
  const refresh = () => Promise.all([ov.reload(), vids.reload()]);
  usePolling(refresh, 2000, !!d?.pending);

  const go = (q) => navigate(`/training?${new URLSearchParams({ template: templateCode, ...q }).toString()}`);
  const setTemplate = (code) => navigate(`/training?template=${code}`);
  const nextIncomplete = () => {
    const i = list.findIndex((x) => x.id === videoId);
    const nxt = [...list.slice(i + 1), ...list.slice(0, Math.max(0, i))].find((x) => !x.complete && x.status !== "failed");
    if (nxt) go({ video: nxt.id }); else run(async () => true, "Semua video sudah lengkap ditandai");
  };
  const pick = async (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setProg(0);
    const r = await run(() => api.trainingUpload(templateCode, files, setProg), `${files.length} video latih ditambahkan`);
    setProg(null);
    if (r) { refresh(); if (!videoId && r.length) go({ video: r[0].id }); }
  };
  const addPaths = async () => {
    const lines = pathsText.split(/\r?\n/).map((s) => s.trim().replace(/^"|"$/g, "")).filter(Boolean);
    const r = await run(() => api.trainingAddPaths(templateCode, lines), `${lines.length} video latih ditambahkan`);
    if (r) { setPathsOpen(false); setPathsText(""); refresh(); }
  };
  const train = async () => { if (await run(() => api.trainingTrain(templateCode), "Training selesai")) ov.reload(); };
  const exportModel = async (m) => {
    if (await run(() => api.trainingExport(m.id, true), `Model v${m.version} diekspor ke config AI dan diaktifkan`)) ov.reload();
  };
  const latest = d?.models?.[0];
  const points = d?.points || [];

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Training AI — Pengenalan Titik Pemantauan</h1>
          <p className="muted">Tambahkan video penerbangan per jenis simpul (unggah, path lokal, atau langsung dari database video YouTube), tandai bagian setiap titik alur di dalam video, lalu latih AI.
            Minimal {d?.min_videos ?? 30} video per jenis simpul. Hasil training diekspor menjadi config AI dan langsung dipakai analisis.</p>
        </div>
      </header>

      <Card title="1. Pilih jenis simpul">
        {tmpls.data ? <Segmented value={templateCode} onChange={setTemplate}
          options={tmpls.data.map((t) => ({ value: t.code, label: t.name }))} /> : <Loading />}
        {d && <p className="small" style={{ marginBottom: 0 }}>Titik alur yang ditandai: {points.map((p) => `T${p.code} ${p.name}`).join(" → ")} (Home Point tidak dilatih).</p>}
        {d?.active_model && <p className="small" style={{ marginBottom: 0 }}><Tag tone="ok">Model aktif</Tag> {d.active_model.name}</p>}
      </Card>

      <ErrorBox error={ov.error} onRetry={ov.reload} />
      {!d ? <Loading /> : <>
        <Card title={`2. Video latih ${d.template.name} — ${d.videos_complete}/${d.min_videos} lengkap`}
          actions={<div className="row">
            <input ref={fileRef} type="file" multiple accept="video/*,.mp4,.mov,.mkv,.avi,.m4v,.mts,.ts" hidden onChange={pick} />
            <button className="btn btn-sm btn-primary" onClick={() => fileRef.current.click()}>Unggah video</button>
            <button className="btn btn-sm" title="Ambil dari database video live streaming (sumber Drone Downloader) — langsung ditandai lewat YouTube"
              onClick={() => setDbOpen(true)}>Dari database video</button>
            <button className="btn btn-sm" onClick={() => setPathsOpen(true)}>Tambah dari path lokal</button>
            <button className="btn btn-sm" title="Pakai video yang kandidatnya sudah diverifikasi di Review; bagian titik terisi otomatis dari kandidat"
              onClick={async () => { const r = await run(() => api.trainingFromCandidates(templateCode)); if (r) { run(async () => r, `${r.added} video dari kandidat terverifikasi ditambahkan${r.skipped ? ` (${r.skipped} dilewati)` : ""}`); refresh(); } }}>
              Impor dari kandidat terverifikasi</button>
          </div>}>
          <ProgressBar value={Math.min(1, d.videos_complete / d.min_videos)} tone={d.videos_complete >= d.min_videos ? "ok" : "info"}
            label={`${d.videos_complete} video lengkap dari minimal ${d.min_videos}${d.needed ? ` — kurang ${d.needed}` : ""} · ${d.videos_total} video diunggah`} />
          {prog != null && <ProgressBar value={prog} label={`Mengunggah ${Math.round(prog * 100)}%`} />}
          <div className="stats" style={{ marginTop: 10 }}>
            {points.map((p) => <Stat key={p.code} label={`T${p.code} · ${p.name}`} value={`${p.ready}`} hint="bagian siap" />)}
          </div>
          {list.length ? (
            <div className="table-wrap">
              <table className="table table-compact">
                <thead><tr><th>No.</th><th>Nama video</th><th>Durasi</th><th>Titik ditandai</th><th>Status</th><th /></tr></thead>
                <tbody>{list.map((x, i) => {
                  const marked = Object.fromEntries(x.sections.map((s) => [s.point_code, s]));
                  return (
                    <tr key={x.id} className={`clickable ${videoId === x.id ? "row-sel" : ""}`} onClick={() => go({ video: x.id })}>
                      <td>{i + 1}</td>
                      <td className="wrap-any"><b>{x.filename}</b>{x.origin === "candidate" && <div className="small muted">dari kandidat terverifikasi</div>}
                        {x.origin === "livedb" && <div className="small muted">dari database video · <a href={x.source_url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>YouTube ↗</a></div>}
                        {x.error && <div className="small text-err">{x.error}</div>}</td>
                      <td className="mono">{x.duration ? fmtSec(x.duration) : "–"}</td>
                      <td className="nowrap">{points.map((p) => {
                        const s = marked[p.code];
                        const tone = !s ? "muted" : s.status === "ready" ? "ok" : s.status === "failed" ? "err" : "info";
                        return <span key={p.code} style={{ marginRight: 4 }}><Tag tone={tone} title={s ? `${fmtSec(s.t_start)}–${fmtSec(s.t_end)} · ${s.status_label}` : "belum ditandai"}>T{p.code}</Tag></span>;
                      })}</td>
                      <td>{x.status === "downloading" ? <ProgressBar small value={x.progress || 0} label={`Unduh ${Math.round((x.progress || 0) * 100)}%`} />
                        : x.status !== "ready" ? <StatusBadge status={x.status} label={x.status_label} />
                        : x.complete ? <Tag tone="ok">Lengkap</Tag> : <Tag tone="warn">{x.points_marked}/{x.points_total}</Tag>}</td>
                      <td className="nowrap" onClick={(e) => e.stopPropagation()}>
                        <button className="btn btn-sm" onClick={() => go({ video: x.id })}>Tandai titik</button>
                        {(x.status === "failed" || x.sections.some((s) => s.status === "failed")) &&
                          <button className="btn btn-sm btn-ghost" onClick={() => run(() => api.trainingRetryVideo(x.id), "Diproses ulang").then(refresh)}>Coba lagi</button>}
                        <button className="btn btn-sm btn-ghost" onClick={async () => {
                          if (await confirm({ title: "Hapus video latih?", message: `${x.filename} dan seluruh tanda titiknya dihapus dari data latih. File asli di path lokal tidak dihapus.`, danger: true, confirmText: "Hapus" })) {
                            await run(() => api.trainingDeleteVideo(x.id), "Video latih dihapus");
                            if (videoId === x.id) go({});
                            refresh();
                          }
                        }}>Hapus</button>
                      </td>
                    </tr>);
                })}</tbody>
              </table>
            </div>
          ) : <Empty>Belum ada video latih. Unggah minimal {d.min_videos} video penerbangan {d.template.name} (lokasi mana pun).</Empty>}
        </Card>

        {videoId && <SectionEditor key={videoId} videoId={videoId} points={points} onChanged={refresh} onNext={nextIncomplete} />}

        <Card title="3. Latih model">
          {d.ready_to_train
            ? <Notice tone="ok" title="Data latih cukup">{d.videos_complete} video sudah lengkap ditandai.</Notice>
            : <Notice tone="warn" title={`Belum dapat dilatih — minimal ${d.min_videos} video lengkap`}>{d.blockers.map((b) => <div key={b}>• {b}</div>)}</Notice>}
          <div className="row">
            <button className="btn btn-primary" disabled={!d.ready_to_train || busy || d.processing} onClick={train}>{busy ? "Melatih…" : "Latih model"}</button>
            {d.processing && <span className="small muted">Tunggu ekstraksi bagian titik selesai.</span>}
            {!d.processing && d.downloading > 0 && <span className="small muted">{d.downloading} video masih diunduh — bagiannya ikut dilatih setelah selesai (latih ulang).</span>}
          </div>
          {latest && <div style={{ marginTop: 16 }}><h4>Hasil training terakhir — v{latest.version} ({fmtDate(latest.created_at)})</h4><ModelResult m={latest} /></div>}
        </Card>

        <Card title="4. Ekspor ke config AI">
          <p className="small muted" style={{ marginTop: 0 }}>Ekspor menulis file config AI, mendaftarkannya di <a href="#/models">Model AI</a>, dan mengaktifkannya
            untuk {d.template.name}. Video yang dianalisis setelahnya langsung memakai hasil training (jalankan Analisis ulang untuk video lama).</p>
          {d.models.length ? (
            <table className="table table-compact">
              <thead><tr><th>Versi</th><th>Dilatih</th><th>Video</th><th>Ketepatan</th><th>Status</th><th /></tr></thead>
              <tbody>{d.models.map((m) => (
                <tr key={m.id}>
                  <td>v{m.version}</td><td>{fmtDate(m.created_at)}</td><td>{m.sample_count}</td>
                  <td className="mono">{pct(m.metrics?.video_accuracy)}</td>
                  <td>{m.active ? <Tag tone="ok">Aktif di Model AI</Tag> : m.exported ? <Tag tone="info">Diekspor</Tag> : <Tag>Belum diekspor</Tag>}</td>
                  <td className="nowrap">
                    <button className="btn btn-sm btn-primary" disabled={m.active} onClick={() => exportModel(m)}>{m.exported ? "Aktifkan lagi" : "Ekspor ke config AI"}</button>
                    <a className="btn btn-sm" href={api.trainingConfigUrl(m.id)} download>Unduh config</a>
                    <button className="btn btn-sm btn-ghost" disabled={m.active} onClick={async () => {
                      if (await confirm({ title: `Hapus model v${m.version}?`, message: "Hasil training versi ini dihapus. Video latih tetap tersimpan.", danger: true, confirmText: "Hapus" }))
                        run(() => api.trainingDeleteModel(m.id), "Model dihapus").then(ov.reload);
                    }}>Hapus</button>
                  </td>
                </tr>))}</tbody>
            </table>
          ) : <Empty>Belum ada model terlatih untuk {d.template.name}.</Empty>}
        </Card>
      </>}

      {d && <LivedbPickModal open={dbOpen} onClose={() => setDbOpen(false)} templateCode={templateCode} templateName={d.template.name}
        onAdded={(r) => { refresh(); if (r.added?.length) go({ video: r.added[0].id }); }} />}

      <Modal open={pathsOpen} title="Tambah video latih dari path lokal" onClose={() => setPathsOpen(false)} footer={<>
        <button className="btn" onClick={() => setPathsOpen(false)}>Batal</button>
        <button className="btn btn-primary" onClick={addPaths}>Tambahkan</button>
      </>}>
        <p className="small muted">Satu path per baris, mis. <span className="mono">D:\Drone\DJI_0001.MP4</span>. File tidak disalin dan tidak diubah.</p>
        <textarea rows={8} className="mono" value={pathsText} onChange={(e) => setPathsText(e.target.value)} />
      </Modal>
    </div>
  );
}
