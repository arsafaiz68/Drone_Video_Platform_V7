import { AlertTriangle, ExternalLink, ListVideo, Loader2, MonitorPlay, RefreshCw, Search, X, XCircle } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../services/api";
import type { DbLocation, LiveStreamItem, ProbeResult, StreamFilter } from "../../types";
import { ProbeBadge, mapLimit } from "./probe";
import StreamProbeDialog from "./StreamProbeDialog";

interface Props {
  connected: boolean;
  selected: LiveStreamItem[];
  onSelectedChange: (items: LiveStreamItem[]) => void;
  onError: (e: unknown) => void;
  /** Dipanggil setelah query gagal agar indikator status koneksi ikut diperbarui (mis. VPN putus). */
  onStatusRefresh?: () => void;
  disabled?: boolean;
}

const LS_FILTER = "byd-livedb-filter-v1";

function localIso(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function loadFilter(): StreamFilter {
  const today = new Date();
  const weekAgo = new Date(today.getTime() - 6 * 86400000);
  const def: StreamFilter = { locationId: null, start: localIso(weekAgo), end: localIso(today) };
  try {
    return { ...def, ...(JSON.parse(localStorage.getItem(LS_FILTER) ?? "{}") as Partial<StreamFilter>) };
  } catch {
    return def;
  }
}

function formatDate(iso: string | null): string {
  if (!iso) return "-";
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "numeric" });
}

/** Huruf kecil tanpa diakritik, agar pencarian tidak peka huruf besar/aksen. */
function norm(s: string): string {
  return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function haystack(it: LiveStreamItem): string {
  return norm(
    [
      it.date,
      formatDate(it.date),
      it.time,
      it.location,
      it.location_text,
      it.category,
      it.video_title,
      it.video_id,
      it.filename,
      it.traffic,
      it.weather,
      it.pic,
      it.link_live,
    ]
      .filter(Boolean)
      .join(" "),
  );
}

export default function LiveStreamBrowser({
  connected,
  selected,
  onSelectedChange,
  onError,
  onStatusRefresh,
  disabled,
}: Props) {
  const [locations, setLocations] = useState<DbLocation[]>([]);
  const [filter, setFilter] = useState<StreamFilter>(loadFilter);
  const [items, setItems] = useState<LiveStreamItem[]>([]);
  const [meta, setMeta] = useState<{ truncated: boolean; limit: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [probes, setProbes] = useState<Record<string, ProbeResult | "loading">>({});
  const [bulkChecking, setBulkChecking] = useState(false);
  const [dialogItem, setDialogItem] = useState<LiveStreamItem | null>(null);
  const [query, setQuery] = useState("");
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const refreshRef = useRef(onStatusRefresh);
  refreshRef.current = onStatusRefresh;

  useEffect(() => {
    try {
      localStorage.setItem(LS_FILTER, JSON.stringify(filter));
    } catch {
      /* abaikan */
    }
  }, [filter]);

  const search = useCallback(async (f: StreamFilter) => {
    setLoading(true);
    setError(null);
    try {
      const r = await api.livedb.streams(f);
      setItems(r.items);
      setMeta({ truncated: r.truncated, limit: r.limit });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setItems([]);
      setMeta(null);
      refreshRef.current?.();
    } finally {
      setLoading(false);
    }
  }, []);

  // Saat terhubung: muat daftar lokasi (urut order_simpul) lalu tampilkan data sesuai filter terakhir.
  useEffect(() => {
    if (!connected) {
      setLocations([]);
      return;
    }
    let alive = true;
    api.livedb
      .locations()
      .then((r) => alive && setLocations(r.locations))
      .catch((e) => {
        if (!alive) return;
        onErrorRef.current(e);
        refreshRef.current?.();
      });
    void search(loadFilter());
    return () => {
      alive = false;
    };
  }, [connected, search]);

  const selectedIds = useMemo(() => new Set(selected.map((s) => s.id)), [selected]);
  // Pencarian di sisi klien: semua kata harus cocok (lokasi, judul, petugas, lalin, cuaca, jam, ID video...).
  const index = useMemo(() => new Map(items.map((it) => [it.id, haystack(it)])), [items]);
  const visible = useMemo(() => {
    const words = norm(query).split(/\s+/).filter(Boolean);
    if (words.length === 0) return items;
    return items.filter((it) => {
      const h = index.get(it.id) ?? "";
      return words.every((w) => h.includes(w));
    });
  }, [items, index, query]);
  const filtering = query.trim() !== "";
  const selectable = visible.filter((i) => i.url_valid);
  const allSelected = selectable.length > 0 && selectable.every((i) => selectedIds.has(i.id));

  function toggle(item: LiveStreamItem) {
    if (selectedIds.has(item.id)) onSelectedChange(selected.filter((s) => s.id !== item.id));
    else onSelectedChange([...selected, item]);
  }

  function toggleAll() {
    if (allSelected) {
      const visible = new Set(selectable.map((i) => i.id));
      onSelectedChange(selected.filter((s) => !visible.has(s.id)));
    } else {
      onSelectedChange([...selected, ...selectable.filter((i) => !selectedIds.has(i.id))]);
    }
  }

  async function probeOne(item: LiveStreamItem) {
    setProbes((p) => ({ ...p, [item.id]: "loading" }));
    try {
      const r = await api.livedb.probe(item.link_live);
      setProbes((p) => ({ ...p, [item.id]: r }));
    } catch (e) {
      setProbes((p) => ({
        ...p,
        [item.id]: { url: item.link_live, status: "error", downloadable: false, message: e instanceof Error ? e.message : String(e) },
      }));
    }
  }

  async function probeSelected() {
    setBulkChecking(true);
    try {
      await mapLimit(selected, 2, probeOne);
    } finally {
      setBulkChecking(false);
    }
  }

  const notDownloadable = selected.filter((s) => {
    const p = probes[s.id];
    return p && p !== "loading" && !p.downloadable;
  });

  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">
          <ListVideo className="h-5 w-5 text-navy-600" />
          2. Pilih Video Live Streaming
          {loading && <Loader2 className="h-4 w-4 animate-spin text-slate-400" />}
        </h2>
        <div className="flex items-center gap-2 text-xs">
          <span className="badge bg-slate-100 text-slate-600">
            {filtering ? `${visible.length} dari ${items.length}` : items.length} baris
          </span>
          <span className="badge bg-navy-50 text-navy-700">{selected.length} dipilih</span>
        </div>
      </div>

      {/* ---------------------------------------------------------- filter */}
      <form
        className="grid items-end gap-4 p-5 md:grid-cols-[2fr_1fr_1fr_auto]"
        onSubmit={(e) => {
          e.preventDefault();
          void search(filter);
        }}
      >
        <label className="block">
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Tempat / Lokasi</span>
          <select
            className="input"
            value={filter.locationId ?? ""}
            disabled={!connected}
            onChange={(e) => setFilter({ ...filter, locationId: e.target.value === "" ? null : Number(e.target.value) })}
          >
            <option value="">Semua Lokasi</option>
            {locations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
                {l.category ? ` — ${l.category}` : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Start Date</span>
          <input
            type="date"
            className="input"
            value={filter.start}
            max={filter.end || undefined}
            disabled={!connected}
            onChange={(e) => setFilter({ ...filter, start: e.target.value })}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">End Date</span>
          <input
            type="date"
            className="input"
            value={filter.end}
            min={filter.start || undefined}
            disabled={!connected}
            onChange={(e) => setFilter({ ...filter, end: e.target.value })}
          />
        </label>
        <button type="submit" className="btn-primary" disabled={!connected || loading}>
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          Tampilkan
        </button>
      </form>

      {!connected && (
        <p className="px-5 pb-5 text-sm text-slate-500">Hubungkan database terlebih dahulu (Connect) untuk menampilkan data.</p>
      )}
      {error && (
        <div className="mx-5 mb-4 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" /> {error}
        </div>
      )}
      {meta?.truncated && (
        <div className="mx-5 mb-4 flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          <AlertTriangle className="h-4 w-4" /> Hanya {meta.limit} baris terbaru yang ditampilkan — persempit rentang tanggal / lokasi.
        </div>
      )}

      {/* ---------------------------------------------------------- toolbar seleksi */}
      {connected && (items.length > 0 || selected.length > 0) && (
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 px-5 py-3 text-sm">
          <div className="relative w-full sm:w-80">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              className="input pl-9 pr-9"
              placeholder="Cari lokasi, judul, petugas, lalin, jam…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setQuery("");
              }}
              aria-label="Cari di daftar live streaming"
            />
            {filtering && (
              <button
                type="button"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-slate-400 hover:text-slate-600"
                onClick={() => setQuery("")}
                title="Hapus pencarian"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
          <button type="button" className="btn-secondary" onClick={toggleAll} disabled={disabled || selectable.length === 0}>
            {allSelected
              ? filtering
                ? "Batalkan Pilih Hasil Cari"
                : "Batalkan Pilih Semua"
              : filtering
                ? `Pilih ${selectable.length} Hasil Cari`
                : "Select All"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={probeSelected}
            disabled={disabled || bulkChecking || selected.length === 0}
          >
            {bulkChecking ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
            Cek Stream Terpilih
          </button>
          {selected.length > 0 && (
            <button type="button" className="btn-ghost" onClick={() => onSelectedChange([])} disabled={disabled}>
              Kosongkan pilihan
            </button>
          )}
          {notDownloadable.length > 0 && (
            <span className="flex items-center gap-2 text-amber-700">
              <AlertTriangle className="h-4 w-4" />
              {notDownloadable.length} video terpilih belum/tidak dapat diunduh (live/privat/dihapus) — akan ditandai gagal
              tanpa menghentikan batch.
              <button
                type="button"
                className="btn-ghost"
                onClick={() => onSelectedChange(selected.filter((s) => !notDownloadable.includes(s)))}
              >
                Keluarkan dari pilihan
              </button>
            </span>
          )}
        </div>
      )}

      {/* ---------------------------------------------------------- tabel */}
      {connected && !loading && items.length === 0 && !error && (
        <p className="px-5 pb-5 text-sm text-slate-500">Tidak ada data live streaming untuk filter ini.</p>
      )}
      {items.length > 0 && visible.length === 0 && (
        <p className="border-t border-slate-100 px-5 py-5 text-sm text-slate-500">
          Tidak ada baris yang cocok dengan pencarian “{query.trim()}”.{" "}
          <button type="button" className="text-navy-700 hover:underline" onClick={() => setQuery("")}>
            Hapus pencarian
          </button>
        </p>
      )}
      {visible.length > 0 && (
        <div className="max-h-[560px] overflow-auto border-t border-slate-100">
          <table className="w-full min-w-[1100px] text-left text-sm">
            <thead className="sticky top-0 z-10 bg-white/90 text-xs uppercase tracking-wide text-slate-500 backdrop-blur">
              <tr>
                <th className="w-10 px-3 py-2.5">
                  <input
                    type="checkbox"
                    checked={allSelected}
                    onChange={toggleAll}
                    disabled={disabled || selectable.length === 0}
                    aria-label="Pilih semua"
                  />
                </th>
                <th className="px-2 py-2.5">Tanggal &amp; Jam</th>
                <th className="px-2 py-2.5">Lokasi</th>
                <th className="px-2 py-2.5">Judul Video</th>
                <th className="px-2 py-2.5">Lalu Lintas &amp; Cuaca</th>
                <th className="px-2 py-2.5">Petugas</th>
                <th className="px-2 py-2.5">Link Live</th>
                <th className="px-2 py-2.5">Stream</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((it) => {
                const p = probes[it.id];
                const checked = selectedIds.has(it.id);
                return (
                  <tr
                    key={it.id}
                    className={`border-t border-slate-100 align-top ${checked ? "bg-navy-50/60" : "hover:bg-slate-50/60"}`}
                  >
                    <td className="px-3 py-2.5">
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={disabled || !it.url_valid}
                        onChange={() => toggle(it)}
                        aria-label={`Pilih ${it.video_title ?? it.id}`}
                      />
                    </td>
                    <td className="whitespace-nowrap px-2 py-2.5">
                      <div className="font-medium text-navy-900">{formatDate(it.date)}</div>
                      <div className="text-xs text-slate-500">{it.time ?? "--:--"}</div>
                    </td>
                    <td className="px-2 py-2.5">
                      <div className="font-medium">{it.location ?? "-"}</div>
                      {it.category && <div className="text-xs text-slate-500">{it.category}</div>}
                    </td>
                    <td className="max-w-[280px] px-2 py-2.5">
                      <div className="line-clamp-2">{it.video_title ?? <span className="text-slate-400">(tanpa judul)</span>}</div>
                      <div className="truncate font-mono text-[11px] text-slate-400" title={`${it.filename}.mp4`}>
                        {it.filename}.mp4
                      </div>
                    </td>
                    <td className="px-2 py-2.5 text-xs">
                      <div>
                        <span className="text-slate-500">Lalin:</span> {it.traffic ?? "-"}
                      </div>
                      <div>
                        <span className="text-slate-500">Cuaca:</span> {it.weather ?? "-"}
                      </div>
                    </td>
                    <td className="px-2 py-2.5 text-xs">{it.pic ?? "-"}</td>
                    <td className="max-w-[220px] px-2 py-2.5">
                      {it.url_valid ? (
                        <a
                          href={it.url ?? it.link_live}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 font-mono text-xs text-navy-700 hover:underline"
                          title={it.link_live}
                        >
                          {it.video_id} <ExternalLink className="h-3 w-3" />
                        </a>
                      ) : (
                        <span className="text-xs text-red-600" title={it.link_live}>
                          {it.url_error ?? "URL tidak valid"}
                        </span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-2 py-2.5">
                      <div className="flex items-center gap-1.5">
                        {p === "loading" ? (
                          <Loader2 className="h-4 w-4 animate-spin text-slate-400" />
                        ) : p ? (
                          <ProbeBadge result={p} />
                        ) : null}
                        <button
                          type="button"
                          className="btn-ghost"
                          disabled={!it.url_valid}
                          title="Preview / Cek Stream"
                          onClick={() => {
                            setDialogItem(it);
                            if (!p) void probeOne(it);
                          }}
                        >
                          <MonitorPlay className="h-4 w-4" /> Cek
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {dialogItem && (
        <StreamProbeDialog
          item={dialogItem}
          result={probes[dialogItem.id]}
          onRecheck={() => void probeOne(dialogItem)}
          onClose={() => setDialogItem(null)}
        />
      )}
    </section>
  );
}
