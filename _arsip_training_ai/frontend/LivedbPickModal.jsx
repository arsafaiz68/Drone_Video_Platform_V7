import { useEffect, useMemo, useState } from "react";
import { api } from "../services/api.js";
import { ErrorBox, Loading, Modal, Notice, Tag, useAction } from "./ui.jsx";

/** Pilih video latih dari database video live streaming (sumber yang sama dengan Drone Downloader). */
export default function LivedbPickModal({ open, onClose, templateCode, templateName, onAdded }) {
  const [f, setF] = useState({ start: "", end: "", location_id: "", only_match: true, hide_added: true });
  const [locs, setLocs] = useState(null);
  const [locErr, setLocErr] = useState(null);
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [loading, setLoading] = useState(false);
  const [sel, setSel] = useState(new Set());
  const [run, busy] = useAction();

  const load = async () => {
    setLoading(true);
    setErr(null);
    try {
      // lokasi dipilih eksplisit → tampilkan semua videonya walau kategorinya tidak terbaca
      const q = f.location_id ? { ...f, only_match: false } : f;
      const r = await api.trainingLivedbStreams(templateCode, q);
      setData(r);
      if (r.connection?.state === "connected" && !locs?.length) loadLocs();
    } catch (e) {
      setErr(e);
    } finally {
      setLoading(false);
    }
  };
  const loadLocs = async () => {
    setLocErr(null);
    try {
      setLocs((await api.trainingLivedbLocations(templateCode)).locations || []);
    } catch (e) {
      setLocErr(e.message || String(e));
    }
  };
  useEffect(() => { if (open) { setSel(new Set()); load(); } /* eslint-disable-next-line */ }, [open, templateCode, f.only_match, f.location_id]);
  useEffect(() => { setLocs(null); setF((x) => ({ ...x, location_id: "" })); }, [templateCode]);
  // semua lokasi dari database; yang terbaca sesuai jenis simpul ditaruh di atas
  const matchLocs = (locs || []).filter((l) => l.matches);
  const otherLocs = (locs || []).filter((l) => !l.matches);

  const items = useMemo(() => (data?.items || []).filter((x) => !(f.hide_added && x.added)), [data, f.hide_added]);
  const selectable = items.filter((x) => x.url_valid && !x.added);
  const toggle = (id) => setSel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const allOn = selectable.length > 0 && selectable.every((x) => sel.has(x.id));
  const connect = async () => { if (await run(() => api.livedbConnect())) load(); };
  const submit = async () => {
    const chosen = items.filter((x) => sel.has(x.id));
    const r = await run(() => api.trainingAddYoutube(templateCode, chosen.map((x) => ({
      url: x.url, source_ref: x.id, title: x.video_title || [x.category, x.date, x.time].filter(Boolean).join(" · "),
    }))), `${chosen.length} video dari database ditambahkan — diunduh di latar belakang, bisa langsung ditandai`);
    if (r) { onAdded && onAdded(r); onClose(); }
  };
  const conn = data?.connection;
  const connected = conn?.state === "connected";

  return (
    <Modal open={open} wide title={`Ambil video latih dari database video — ${templateName}`} onClose={onClose} footer={<>
      <span className="small muted" style={{ marginRight: "auto" }}>{sel.size} video dipilih</span>
      <button className="btn" onClick={onClose}>Batal</button>
      <button className="btn btn-primary" disabled={!sel.size || busy} onClick={submit}>Tambahkan ({sel.size})</button>
    </>}>
      <p className="small muted" style={{ marginTop: 0 }}>Sumber yang sama dengan menu <b>Database Live Streaming</b> di Drone Downloader (koneksi diatur di halaman utama).
        Video yang dipilih langsung bisa diputar dari YouTube untuk menandai bagian setiap titik; file-nya diunduh (480p) di latar belakang untuk ekstraksi fitur.</p>
      {data && !connected && (
        <Notice tone="warn" title="Database video belum terhubung">
          {conn?.message || "Koneksi database diatur di halaman utama dan dipakai bersama semua modul."}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn btn-sm btn-primary" disabled={busy} onClick={connect}>Hubungkan dengan pengaturan tersimpan</button>
            <a className="btn btn-sm" href="/#db-title" target="_blank" rel="noreferrer">Atur koneksi di halaman utama</a>
          </div>
        </Notice>
      )}
      <div className="row" style={{ flexWrap: "wrap", gap: 8, marginBottom: 8 }}>
        <label className="small">Dari <input type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></label>
        <label className="small">Sampai <input type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></label>
        <label className="small">Lokasi <select value={f.location_id} onChange={(e) => setF({ ...f, location_id: e.target.value })}>
          <option value="">{locs == null ? "Memuat lokasi…" : `Semua lokasi${f.only_match ? ` ${templateName}` : ""} (${locs.length} lokasi di database)`}</option>
          {matchLocs.length > 0 && <optgroup label={`Jenis simpul ${templateName}`}>
            {matchLocs.map((l) => <option key={l.id} value={l.id}>{l.name}{l.category ? ` (${l.category})` : ""}</option>)}</optgroup>}
          {otherLocs.length > 0 && <optgroup label={matchLocs.length ? "Lokasi lain di database" : "Lokasi di database"}>
            {otherLocs.map((l) => <option key={l.id} value={l.id}>{l.name}{l.category ? ` (${l.category})` : ""}</option>)}</optgroup>}
        </select></label>
        {locErr && <span className="small text-err">Daftar lokasi gagal dimuat: {locErr} <button className="btn btn-sm btn-ghost" onClick={loadLocs}>Coba lagi</button></span>}
        <button className="btn btn-sm" onClick={load} disabled={loading}>Tampilkan</button>
        <label className="check small"><input type="checkbox" checked={f.only_match} onChange={(e) => setF({ ...f, only_match: e.target.checked })} /> Hanya jenis simpul {templateName}</label>
        <label className="check small"><input type="checkbox" checked={f.hide_added} onChange={(e) => setF({ ...f, hide_added: e.target.checked })} /> Sembunyikan yang sudah ditambahkan</label>
      </div>
      <ErrorBox error={err} onRetry={load} />
      {loading ? <Loading /> : connected && (
        items.length ? (
          <div className="table-wrap" style={{ maxHeight: "50vh", overflow: "auto" }}>
            <table className="table table-compact">
              <thead><tr>
                <th><input type="checkbox" checked={allOn} disabled={!selectable.length}
                  onChange={() => setSel(allOn ? new Set() : new Set(selectable.map((x) => x.id)))} /></th>
                <th>Tanggal</th><th>Lokasi / kategori</th><th>Judul video</th><th>YouTube</th><th>Status</th>
              </tr></thead>
              <tbody>{items.map((x) => {
                const can = x.url_valid && !x.added;
                return (
                  <tr key={x.id} className={can ? "clickable" : ""} onClick={() => can && toggle(x.id)}>
                    <td><input type="checkbox" disabled={!can} checked={sel.has(x.id)} onChange={() => toggle(x.id)} onClick={(e) => e.stopPropagation()} /></td>
                    <td className="nowrap mono">{x.date}{x.time ? ` ${x.time}` : ""}</td>
                    <td className="small">{x.location || "–"}{x.category && <div className="muted">{x.category}</div>}</td>
                    <td className="small wrap-any">{x.video_title || "–"}</td>
                    <td onClick={(e) => e.stopPropagation()}>{x.url_valid
                      ? <a className="small" href={x.url} target="_blank" rel="noreferrer">Buka ↗</a>
                      : <span className="small text-err" title={x.url_error}>link tidak valid</span>}</td>
                    <td>{x.added ? <Tag tone="ok">Sudah ditambahkan</Tag>
                      : !x.matches ? <Tag tone="warn" title="Jenis simpul tidak dikenali / berbeda">Jenis lain?</Tag> : null}</td>
                  </tr>);
              })}</tbody>
            </table>
          </div>
        ) : <Notice tone="info">Tidak ada video{f.location_id ? " di lokasi ini" : f.only_match ? ` untuk ${templateName}` : ""} pada rentang ini.
          {f.only_match && !f.location_id && data?.total ? ` (${data.total} video lain tersedia — hilangkan centang "Hanya jenis simpul" bila kategorinya tidak terbaca.)` : ""}</Notice>
      )}
      {data?.truncated && <p className="small muted">Daftar dibatasi {data.total} video terbaru — persempit rentang tanggal untuk melihat lainnya.</p>}
    </Modal>
  );
}
