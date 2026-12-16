import { Database, Loader2, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { useState } from "react";
import { api } from "../../services/api";
import type { DbStatus } from "../../types";

interface Props {
  status: DbStatus | null;
  onStatus: (s: DbStatus) => void;
  onError: (e: unknown) => void;
}

function StatusPill({ status }: { status: DbStatus | null }) {
  if (!status) return <span className="badge bg-slate-100 text-slate-500">Memuat…</span>;
  if (status.state === "connected")
    return (
      <span className="badge bg-emerald-50 text-emerald-700">
        <span className="h-2 w-2 rounded-full bg-emerald-500" /> Connected
      </span>
    );
  if (status.state === "error")
    return (
      <span className="badge bg-red-50 text-red-700">
        <span className="h-2 w-2 rounded-full bg-red-600" /> Error
      </span>
    );
  return (
    <span className="badge bg-slate-100 text-slate-600">
      <span className="h-2 w-2 rounded-full bg-slate-400" /> Disconnected
    </span>
  );
}

/**
 * Status koneksi database live streaming. Pengaturan koneksi (host, user, password) diatur di
 * berkas .env backend (rahasia) — tidak ada form di UI; panel ini hanya menampilkan status.
 */
export default function DbConnectionPanel({ status, onStatus, onError }: Props) {
  const [busy, setBusy] = useState(false);
  const cfg = status?.config;
  const connected = status?.state === "connected";

  async function refresh(connect: boolean) {
    setBusy(true);
    try {
      onStatus(connect ? await api.livedb.connect({}) : await api.livedb.status());
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">
          <Database className="h-5 w-5 text-navy-600" />
          1. Koneksi Database Live Streaming
        </h2>
        <div className="flex items-center gap-2 text-xs">
          <span className="badge bg-navy-50 text-navy-700" title="Sesi diset READ ONLY; hanya query SELECT">
            <ShieldCheck className="h-3.5 w-3.5" /> Read-only
          </span>
          <StatusPill status={status} />
        </div>
      </div>

      {status?.state === "error" && status.message && (
        <div className="mx-5 mt-4 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>{status.message}</p>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <p className="text-sm text-slate-600">
          {connected ? (
            <>
              Terhubung ke <b>{cfg?.host}:{cfg?.port}/{cfg?.database}</b>
              {status?.server_version ? ` · ${status.server_version}` : ""}
            </>
          ) : (
            <>Koneksi database diatur oleh admin di berkas <code>.env</code> (backend) dan dipakai bersama oleh semua modul.</>
          )}
        </p>
        <div className="flex flex-wrap gap-2">
          {!connected && (
            <button type="button" className="btn-secondary" onClick={() => refresh(true)} disabled={busy}
              title="Sambungkan dengan pengaturan dari .env">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
              Sambungkan ulang
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
