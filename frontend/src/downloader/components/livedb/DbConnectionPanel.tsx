import { CheckCircle2, Database, Loader2, Plug, PlugZap, ShieldCheck, Unplug, XCircle } from "lucide-react";
import { useEffect, useState, type InputHTMLAttributes } from "react";
import { api } from "../../services/api";
import type { DbConfigInput, DbStatus, DbTestResult } from "../../types";

interface Props {
  status: DbStatus | null;
  onStatus: (s: DbStatus) => void;
  onError: (e: unknown) => void;
}

type Busy = null | "test" | "connect" | "disconnect";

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

export default function DbConnectionPanel({ status, onStatus, onError }: Props) {
  const [form, setForm] = useState({ host: "", port: "5432", database: "", username: "" });
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<Busy>(null);
  const [testResult, setTestResult] = useState<DbTestResult | null>(null);

  // Isi form dari konfigurasi server (default .env) saat pertama dimuat.
  const cfg = status?.config;
  useEffect(() => {
    if (!cfg) return;
    setForm({ host: cfg.host, port: String(cfg.port), database: cfg.database, username: cfg.username });
  }, [cfg?.host, cfg?.port, cfg?.database, cfg?.username]);

  const input = (): DbConfigInput => ({
    host: form.host.trim(),
    port: Number(form.port) || 5432,
    database: form.database.trim(),
    username: form.username.trim(),
    password: password === "" ? null : password,
  });

  async function run(kind: Exclude<Busy, null>) {
    setBusy(kind);
    if (kind !== "disconnect") setTestResult(null);
    try {
      if (kind === "test") setTestResult(await api.livedb.test(input()));
      if (kind === "connect") onStatus(await api.livedb.connect(input()));
      if (kind === "disconnect") onStatus(await api.livedb.disconnect());
    } catch (e) {
      onError(e);
    } finally {
      setBusy(null);
    }
  }

  const connected = status?.state === "connected";
  const field = (key: keyof typeof form, label: string, props: InputHTMLAttributes<HTMLInputElement> = {}) => (
    <label className="block">
      <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
      <input
        className="input"
        value={form[key]}
        disabled={busy !== null}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
        {...props}
      />
    </label>
  );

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

      <div className="grid gap-4 p-5 md:grid-cols-2 xl:grid-cols-5">
        {field("host", "Host", { placeholder: "192.168.59.128", spellCheck: false })}
        {field("port", "Port", { inputMode: "numeric", placeholder: "5432" })}
        {field("database", "Database", { spellCheck: false })}
        {field("username", "Username", { autoComplete: "off", spellCheck: false })}
        <label className="block">
          <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Password</span>
          <input
            className="input"
            type="password"
            autoComplete="new-password"
            value={password}
            disabled={busy !== null}
            placeholder={cfg?.password_set ? "•••••• (tersimpan di .env)" : "Password"}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
      </div>

      {(status?.state === "error" || status?.message) && (
        <div
          className={`mx-5 mb-4 flex items-start gap-2 rounded-xl border p-3 text-sm ${
            status.state === "error"
              ? "border-red-200 bg-red-50 text-red-700"
              : "border-amber-200 bg-amber-50 text-amber-800"
          }`}
        >
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>{status.message}</p>
        </div>
      )}
      {testResult && (
        <div
          className={`mx-5 mb-4 flex items-start gap-2 rounded-xl border p-3 text-sm ${
            testResult.ok ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-red-200 bg-red-50 text-red-700"
          }`}
        >
          {testResult.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0" />}
          <div>
            <p className="font-medium">{testResult.ok ? "Test Connection berhasil" : "Test Connection gagal"}</p>
            <p>{testResult.message}</p>
            {testResult.ok && testResult.server_version && (
              <p className="text-xs opacity-80">
                {testResult.server_version} · sesi read-only: {testResult.read_only ? "ya" : "tidak"}
              </p>
            )}
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-5 py-4">
        <p className="text-xs text-slate-500">
          {connected ? (
            <>
              Terhubung ke <b>{cfg?.host}:{cfg?.port}/{cfg?.database}</b>
              {status?.server_version ? ` · ${status.server_version}` : ""}
            </>
          ) : (
            <>Nilai awal dibaca dari <code>.env</code> (DB_*_STRATEGI). Batas waktu koneksi {cfg?.connect_timeout ?? 5} detik.</>
          )}
        </p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-secondary" onClick={() => run("test")} disabled={busy !== null}>
            {busy === "test" ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlugZap className="h-4 w-4" />}
            Test Connection
          </button>
          <button type="button" className="btn-primary" onClick={() => run("connect")} disabled={busy !== null}>
            {busy === "connect" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plug className="h-4 w-4" />}
            {connected ? "Reconnect" : "Connect"}
          </button>
          <button
            type="button"
            className="btn-danger"
            onClick={() => run("disconnect")}
            disabled={busy !== null || status?.state === "disconnected"}
          >
            {busy === "disconnect" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Unplug className="h-4 w-4" />}
            Disconnect
          </button>
        </div>
      </div>
    </section>
  );
}
