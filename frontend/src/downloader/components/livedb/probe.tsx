import type { Entry, LiveStreamItem, ProbeResult, ProbeStatus } from "../../types";

const LABEL: Record<ProbeStatus, [string, string]> = {
  ready: ["Siap", "bg-emerald-50 text-emerald-700"],
  live: ["Masih live", "bg-amber-50 text-amber-700"],
  upcoming: ["Belum mulai", "bg-amber-50 text-amber-700"],
  processing: ["Diproses YouTube", "bg-amber-50 text-amber-700"],
  unavailable: ["Tidak tersedia", "bg-red-50 text-red-700"],
  error: ["Gagal cek", "bg-red-50 text-red-700"],
  invalid: ["URL tidak valid", "bg-red-50 text-red-700"],
};

export function ProbeBadge({ result }: { result: ProbeResult }) {
  const [label, cls] = LABEL[result.status] ?? ["?", "bg-slate-100 text-slate-600"];
  return (
    <span className={`badge ${cls}`} title={result.message ?? ""}>
      {label}
      {result.status === "ready" && result.max_height ? ` · ${result.max_height}p` : ""}
    </span>
  );
}

/** Item database → Entry untuk engine batch downloader yang sudah ada (nama file dikunci/manual). */
export function itemToEntry(item: LiveStreamItem, index: number): Entry {
  return {
    id: item.id,
    index,
    location: item.location,
    date: item.date,
    time: item.time,
    timezone: null,
    weather: item.weather,
    wave_height: null,
    wave_direction: null,
    traffic: item.traffic,
    traffic_engineering: null,
    notes: [item.video_title, item.pic ? `Petugas: ${item.pic}` : null].filter((x): x is string => !!x),
    url_original: item.link_live,
    url: item.url,
    video_id: item.video_id,
    url_valid: item.url_valid,
    url_error: item.url_error,
    filename: item.filename,
    filename_manual: true,
    warnings: [],
    raw_block: "",
  };
}

/** Menjalankan `fn` untuk setiap item dengan batas konkurensi. */
export async function mapLimit<T>(items: T[], limit: number, fn: (x: T) => Promise<void>): Promise<void> {
  const queue = [...items];
  const workers = Array.from({ length: Math.min(limit, queue.length) }, async () => {
    while (queue.length) await fn(queue.shift() as T);
  });
  await Promise.all(workers);
}
