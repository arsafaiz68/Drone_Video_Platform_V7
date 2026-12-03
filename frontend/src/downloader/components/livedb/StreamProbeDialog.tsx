import { ExternalLink, Loader2, MonitorPlay, X } from "lucide-react";
import type { LiveStreamItem, ProbeResult } from "../../types";
import { formatBytes, formatEta } from "../../utils/format";
import { ProbeBadge } from "./probe";

interface Props {
  item: LiveStreamItem;
  result: ProbeResult | "loading" | undefined;
  onRecheck: () => void;
  onClose: () => void;
}

export default function StreamProbeDialog({ item, result, onRecheck, onClose }: Props) {
  const r = result && result !== "loading" ? result : null;
  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/25 p-4" onClick={onClose}>
      <div className="card w-full max-w-2xl" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="card-header">
          <h3 className="card-title">
            <MonitorPlay className="h-5 w-5 text-navy-600" /> Preview / Cek Stream
          </h3>
          <button type="button" className="btn-ghost" onClick={onClose} aria-label="Tutup">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5 text-sm">
          <div className="flex gap-4">
            {r?.thumbnail && (
              <img src={r.thumbnail} alt="" className="h-24 w-40 shrink-0 rounded-xl object-cover" loading="lazy" />
            )}
            <div className="min-w-0 space-y-1">
              <p className="font-semibold text-navy-900">{r?.title ?? item.video_title ?? "(tanpa judul)"}</p>
              <p className="text-slate-500">
                {item.location ?? "-"} · {item.date ?? "-"} {item.time ?? ""}
                {r?.channel ? ` · ${r.channel}` : ""}
              </p>
              <a
                href={item.url ?? item.link_live}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-mono text-xs text-navy-700 hover:underline"
              >
                {item.link_live} <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          </div>

          {result === "loading" || result === undefined ? (
            <p className="flex items-center gap-2 text-slate-500">
              <Loader2 className="h-4 w-4 animate-spin" /> Memeriksa ketersediaan & format video di YouTube…
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <ProbeBadge result={result} />
                <span className="text-slate-600">{result.message}</span>
                {result.duration ? <span className="text-slate-500">· durasi {formatEta(result.duration)}</span> : null}
              </div>
              {result.formats && result.formats.length > 0 && (
                <div className="overflow-hidden rounded-xl border border-slate-200">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-500">
                      <tr>
                        <th className="px-3 py-2">Resolusi</th>
                        <th className="px-3 py-2">FPS</th>
                        <th className="px-3 py-2">Format</th>
                        <th className="px-3 py-2">Codec</th>
                        <th className="px-3 py-2">Perkiraan ukuran (video)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.formats.map((f) => (
                        <tr key={f.height} className="border-t border-slate-100">
                          <td className="px-3 py-1.5 font-semibold">{f.height}p</td>
                          <td className="px-3 py-1.5">{f.fps ?? "-"}</td>
                          <td className="px-3 py-1.5">{f.ext ?? "-"}</td>
                          <td className="px-3 py-1.5">{f.vcodec ?? "-"}</td>
                          <td className="px-3 py-1.5">{f.filesize ? formatBytes(f.filesize) : "-"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          <p className="text-xs text-slate-500">
            Nama file: <code className="rounded bg-slate-100 px-1">{item.filename}.mp4</code>
          </p>
        </div>

        <div className="flex justify-end gap-2 border-t border-slate-100 px-5 py-4">
          <button type="button" className="btn-secondary" onClick={onRecheck} disabled={result === "loading"}>
            Cek ulang
          </button>
          <button type="button" className="btn-primary" onClick={onClose}>
            Tutup
          </button>
        </div>
      </div>
    </div>
  );
}
