/**
 * Model Builder Assistant — widget monyet hijau mengambang untuk seluruh Drone Video Platform.
 *
 * - Menu utama: selalu tampil (tidur bila Assistant nonaktif).
 * - Halaman lain (Downloader, Trimmer, Compiler, Pengaturan Automasi): tampil hanya saat Assistant
 *   aktif atau masih menyelesaikan proses.
 * - Klik: pop-up status automasi yang sedang berjalan + tombol ke Pengaturan Automasi.
 * Vanilla JS (tanpa React) agar dapat dipasang di halaman mana pun.
 */
const API = "/api/assistant";
const SETTINGS_URL = "/assistant/";

const MONKEY = `
<svg viewBox="0 0 64 64" width="44" height="44" aria-hidden="true">
  <circle class="mba-ear" cx="11" cy="30" r="8"/><circle class="mba-ear-in" cx="11" cy="30" r="4.2"/>
  <circle class="mba-ear" cx="53" cy="30" r="8"/><circle class="mba-ear-in" cx="53" cy="30" r="4.2"/>
  <circle class="mba-head" cx="32" cy="31" r="21"/>
  <path class="mba-face" d="M32 22c-5.5-4.6-14-2.4-14.6 5.2-.5 5.6 2.6 8 2.6 11.2 0 6.6 5.4 11.6 12 11.6s12-5 12-11.6c0-3.2 3.1-5.6 2.6-11.2C46 19.6 37.5 17.4 32 22Z"/>
  <g class="mba-eyes-open"><circle cx="25.5" cy="30" r="3"/><circle cx="38.5" cy="30" r="3"/>
    <circle class="mba-glint" cx="26.5" cy="29" r="1"/><circle class="mba-glint" cx="39.5" cy="29" r="1"/></g>
  <g class="mba-eyes-shut"><path d="M22.5 30.5q3 2.6 6 0"/><path d="M35.5 30.5q3 2.6 6 0"/></g>
  <ellipse class="mba-nose" cx="29.6" cy="37.6" rx="1.2" ry="0.9"/><ellipse class="mba-nose" cx="34.4" cy="37.6" rx="1.2" ry="0.9"/>
  <path class="mba-mouth" d="M26.5 42.5q5.5 4.5 11 0"/>
  <path class="mba-tuft" d="M27 11q5-4 10 0q-3-1-5 1q-2-2-5-1Z"/>
</svg>
<span class="mba-zzz" aria-hidden="true"><i>z</i><i>z</i><i>Z</i></span>
<svg class="mba-ring" viewBox="0 0 60 60" aria-hidden="true"><circle cx="30" cy="30" r="27"/></svg>`;

const CSS = `
#mba-root { position: fixed; right: 20px; bottom: var(--mba-bottom, 84px); z-index: 9998; font-family: -apple-system, BlinkMacSystemFont,
  "SF Pro Text", "Inter", "Segoe UI", system-ui, sans-serif; letter-spacing: -0.01em; }
#mba-root[hidden] { display: none; }
#mba-btn { position: relative; width: 58px; height: 58px; border-radius: 50%; display: grid; place-items: center; cursor: pointer; padding: 0;
  border: 1px solid rgba(255,255,255,.75); background: rgba(255,255,255,.78); -webkit-backdrop-filter: saturate(180%) blur(24px);
  backdrop-filter: saturate(180%) blur(24px); box-shadow: 0 10px 30px rgba(31,45,90,.20), inset 0 1px 0 rgba(255,255,255,.9);
  transition: transform .18s cubic-bezier(.2,.8,.2,1), filter .3s; }
#mba-btn:hover { transform: scale(1.07); }
#mba-btn:active { transform: scale(.94); }
#mba-btn:focus-visible { outline: 3px solid rgba(52,199,89,.5); outline-offset: 3px; }
#mba-btn .mba-ear, #mba-btn .mba-head { fill: #2fa84f; }
#mba-btn .mba-ear-in, #mba-btn .mba-face { fill: #c9f2c0; }
#mba-btn .mba-tuft { fill: #23863e; }
#mba-btn .mba-eyes-open circle { fill: #10331b; } #mba-btn .mba-eyes-open .mba-glint { fill: #fff; }
#mba-btn .mba-eyes-shut path, #mba-btn .mba-mouth { fill: none; stroke: #10331b; stroke-width: 1.8; stroke-linecap: round; }
#mba-btn .mba-nose { fill: #1f5c30; }
#mba-btn .mba-eyes-shut { display: none; }
#mba-btn .mba-zzz { display: none; position: absolute; top: -10px; right: -4px; font-weight: 700; color: #34c759; pointer-events: none; }
#mba-btn .mba-zzz i { position: absolute; font-style: normal; opacity: 0; animation: mba-z 2.6s infinite; }
#mba-btn .mba-zzz i:nth-child(1) { font-size: 10px; left: 0; animation-delay: 0s; }
#mba-btn .mba-zzz i:nth-child(2) { font-size: 12px; left: 6px; animation-delay: .8s; }
#mba-btn .mba-zzz i:nth-child(3) { font-size: 14px; left: 12px; animation-delay: 1.6s; }
@keyframes mba-z { 0% { opacity: 0; transform: translateY(6px); } 30% { opacity: 1; } 100% { opacity: 0; transform: translateY(-14px); } }
#mba-btn .mba-ring { position: absolute; inset: -4px; width: calc(100% + 8px); height: calc(100% + 8px); display: none;
  fill: none; stroke: #34c759; stroke-width: 3; stroke-linecap: round; stroke-dasharray: 40 130; animation: mba-spin 1.4s linear infinite; }
@keyframes mba-spin { to { transform: rotate(360deg); } }
#mba-root.is-sleeping #mba-btn { filter: saturate(.35) brightness(.98); }
#mba-root.is-sleeping .mba-eyes-open, #mba-root.is-sleeping .mba-mouth { display: none; }
#mba-root.is-sleeping .mba-eyes-shut, #mba-root.is-sleeping .mba-zzz { display: block; }
#mba-root.is-active svg:first-child { animation: mba-bob 3s ease-in-out infinite; }
#mba-root.is-busy .mba-ring { display: block; }
@keyframes mba-bob { 0%,100% { transform: translateY(0); } 50% { transform: translateY(-2px); } }
#mba-dot { position: absolute; top: 2px; right: 2px; width: 12px; height: 12px; border-radius: 50%; border: 2px solid #fff; background: #aeaeb2; }
#mba-root.is-active #mba-dot { background: #34c759; }
#mba-root.has-error #mba-dot { background: #ff3b30; }

#mba-pop { position: absolute; right: 0; bottom: 70px; width: min(380px, calc(100vw - 32px)); max-height: min(560px, calc(100vh - 140px));
  overflow: auto; border-radius: 22px; padding: 16px; color: #1c1c1e; background: rgba(255,255,255,.88);
  -webkit-backdrop-filter: saturate(180%) blur(28px); backdrop-filter: saturate(180%) blur(28px);
  border: 1px solid rgba(255,255,255,.8); box-shadow: 0 18px 50px rgba(31,45,90,.25); font-size: 13.5px;
  transform-origin: bottom right; animation: mba-in .18s cubic-bezier(.2,.8,.2,1); }
#mba-pop[hidden] { display: none; }
@keyframes mba-in { from { opacity: 0; transform: scale(.94) translateY(6px); } }
#mba-pop h4 { margin: 0; font-size: 16px; font-weight: 700; letter-spacing: -0.02em; }
#mba-pop .mba-head-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
#mba-pop .mba-pill { font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 999px; background: rgba(118,118,128,.14); white-space: nowrap; }
#mba-pop .mba-pill.on { background: rgba(52,199,89,.16); color: #1d7d38; }
#mba-pop .mba-pill.err { background: rgba(255,59,48,.14); color: #c4271c; }
#mba-pop .mba-sec { margin: 12px 0 6px; font-size: 11.5px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: rgba(60,60,67,.6); }
#mba-pop .mba-kv { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; }
#mba-pop .mba-kv span:nth-child(odd) { color: rgba(60,60,67,.65); }
#mba-pop .mba-act { display: block; padding: 9px 11px; border-radius: 12px; background: rgba(118,118,128,.10); margin-bottom: 6px; color: inherit; text-decoration: none; }
#mba-pop a.mba-act:hover { background: rgba(52,199,89,.12); }
#mba-pop .mba-act b { font-weight: 600; }
#mba-pop .mba-bar { height: 6px; border-radius: 3px; background: rgba(118,118,128,.18); margin-top: 6px; overflow: hidden; }
#mba-pop .mba-bar i { display: block; height: 100%; background: #34c759; border-radius: 3px; transition: width .4s; }
#mba-pop .mba-muted { color: rgba(60,60,67,.65); }
#mba-pop .mba-ev { padding: 5px 0; border-bottom: 1px solid rgba(60,60,67,.10); }
#mba-pop .mba-ev:last-child { border-bottom: none; }
#mba-pop .mba-ev.error { color: #c4271c; }
#mba-pop .mba-ev time { color: rgba(60,60,67,.55); font-size: 12px; margin-right: 6px; }
#mba-pop .mba-btns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
#mba-pop button, #mba-pop .mba-link { border: none; cursor: pointer; font: inherit; font-weight: 600; font-size: 13px; padding: 8px 14px;
  border-radius: 999px; background: rgba(118,118,128,.14); color: inherit; text-decoration: none; }
#mba-pop .mba-primary { background: #34c759; color: #fff; }
#mba-pop .mba-link { background: #007aff; color: #fff; margin-left: auto; }
#mba-pop button:disabled { opacity: .5; cursor: default; }
#mba-pop .mba-msg { margin-top: 8px; font-size: 12.5px; color: #c4271c; }

html[data-theme="dark"] #mba-btn { background: rgba(44,44,46,.82); border-color: rgba(255,255,255,.12); box-shadow: 0 10px 30px rgba(0,0,0,.45); }
html[data-theme="dark"] #mba-dot { border-color: #2c2c2e; }
html[data-theme="dark"] #mba-pop { background: rgba(36,36,38,.92); color: #f2f2f7; border-color: rgba(255,255,255,.10); box-shadow: 0 18px 50px rgba(0,0,0,.55); }
html[data-theme="dark"] #mba-pop .mba-sec, html[data-theme="dark"] #mba-pop .mba-muted,
html[data-theme="dark"] #mba-pop .mba-kv span:nth-child(odd), html[data-theme="dark"] #mba-pop .mba-ev time { color: rgba(235,235,245,.6); }
html[data-theme="dark"] #mba-pop .mba-act { background: rgba(118,118,128,.20); }
html[data-theme="dark"] #mba-pop .mba-ev { border-color: rgba(84,84,88,.5); }
html[data-theme="dark"] #mba-pop .mba-pill.on { color: #30d158; }
@media (prefers-reduced-motion: reduce) { #mba-root *, #mba-root *::before { animation: none !important; } }
@media print { #mba-root { display: none; } }
`;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function fmtTime(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const today = new Date().toDateString() === d.toDateString();
  return today
    ? d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleString("id-ID", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

function dShortSafe(iso) {
  const d = new Date(`${iso}T00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("id-ID", { weekday: "short", day: "numeric", month: "short" });
}

function fmtEta(s) {
  if (!s) return "";
  if (s < 60) return ` · ±${s} dtk lagi`;
  return ` · ±${Math.round(s / 60)} mnt lagi`;
}

const RUN_STATUS = { downloading: "mengunduh", analyzing: "analisis", exporting: "ekspor", nothing: "tidak ada stream baru",
  error: "gagal", done: "selesai", collecting: "mengambil data" };

async function call(path, method = "GET") {
  const r = await fetch(API + path, { method, headers: { Accept: "application/json" } });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

/** Kirim event agar halaman Pengaturan Automasi ikut menyegarkan status. */
function broadcast(st) {
  window.dispatchEvent(new CustomEvent("mba-status", { detail: st }));
}

/**
 * @param {{alwaysShow?: boolean, bottom?: number}} [opts]
 *   alwaysShow: tampil meski Assistant tidur (menu utama). bottom: jarak dari bawah (px).
 */
export function initAssistant(opts = {}) {
  if (document.getElementById("mba-root")) return;
  const { alwaysShow = false, bottom = 84 } = opts;
  const st = document.createElement("style");
  st.id = "mba-style";
  st.textContent = CSS;
  document.head.appendChild(st);

  const root = document.createElement("div");
  root.id = "mba-root";
  root.hidden = true;
  root.style.setProperty("--mba-bottom", `${bottom}px`);
  root.innerHTML = `<div id="mba-pop" role="dialog" aria-label="Model Builder Assistant" hidden></div>
    <button id="mba-btn" type="button" aria-haspopup="dialog" aria-expanded="false">${MONKEY}<span id="mba-dot"></span></button>`;
  document.body.appendChild(root);
  const btn = root.querySelector("#mba-btn");
  const pop = root.querySelector("#mba-pop");

  let status = null;
  let error = null;
  let open = false;
  let timer = null;
  let msg = "";
  let pending = false;

  function setOpen(v) {
    open = v;
    pop.hidden = !v;
    btn.setAttribute("aria-expanded", String(v));
    if (v) { render(); refresh(); }
  }

  function render() {
    const s = status;
    const visible = alwaysShow || (s && (s.enabled || s.busy)) || open;
    root.hidden = !visible;
    root.classList.toggle("is-sleeping", !s || !s.enabled);
    root.classList.toggle("is-active", !!s && s.enabled);
    root.classList.toggle("is-busy", !!s && s.busy);
    root.classList.toggle("has-error", !!error || (s && s.last_run && s.last_run.status === "error"));
    const label = error ? "Model Builder Assistant — backend tidak terhubung"
      : `Model Builder Assistant — ${s ? s.phase_label : "memuat"}`;
    btn.title = label;
    btn.setAttribute("aria-label", label);
    if (!open) return;

    if (error && !s) {
      pop.innerHTML = `<div class="mba-head-row"><h4>Model Builder Assistant</h4><span class="mba-pill err">Offline</span></div>
        <p class="mba-muted">Status automasi belum dapat dimuat: ${esc(error)}</p>
        <div class="mba-btns"><a class="mba-link" href="${SETTINGS_URL}">Pengaturan automasi →</a></div>`;
      return;
    }
    const acts = (s.activities || []).map((a) => {
      const pct = Math.round((a.progress || 0) * 100);
      return `<a class="mba-act" href="${esc(a.link || "#")}"><b>${esc(a.label)}</b>
        <div class="mba-muted">${a.done}/${a.total} selesai${a.failed ? ` · ${a.failed} gagal` : ""} · ${pct}%${fmtEta(a.eta_seconds)}</div>
        <div class="mba-bar"><i style="width:${pct}%"></i></div></a>`;
    }).join("");
    const lr = s.last_run;
    const last = lr ? `data ${esc(lr.data_date ? dShortSafe(lr.data_date) : "–")} · ${esc(RUN_STATUS[lr.status] || lr.status)}${lr.queued ? ` · ${lr.queued} video` : ""}` : "belum pernah";
    const locs = s.locations.length ? s.locations.slice(0, 4).join(", ") + (s.locations.length > 4 ? ` +${s.locations.length - 4}` : "") : "belum dipilih";
    const sched = s.schedule || {};
    const ds = s.days || [];
    const doneN = ds.filter((d) => d.status !== "pending" && d.status !== "error").length;
    const dShort = (iso) => new Date(`${iso}T00:00`).toLocaleDateString("id-ID", { day: "numeric", month: "short" });
    const daysText = ds.length
      ? `${ds.length} hari (${dShort(ds[0].date)}${ds.length > 1 ? `–${dShort(ds[ds.length - 1].date)}` : ""}), ${doneN} diambil`
      : "–";
    const events = (s.events || []).slice(0, 4).map((e) =>
      `<div class="mba-ev ${esc(e.level)}"><time>${esc(fmtTime(e.at))}</time>${esc(e.text)}</div>`).join("");
    const pillCls = s.enabled ? "on" : "";
    pop.innerHTML = `
      <div class="mba-head-row"><h4>Model Builder Assistant</h4><span class="mba-pill ${pillCls}">${esc(s.phase_label)}</span></div>
      <div class="mba-kv">
        <span>Simpul</span><span>${esc(locs)}</span>
        <span>Jadwal</span><span>${esc(daysText)} · ambil ${esc(sched.run_time || "00:01")}</span>
        ${s.enabled ? `<span>Berikutnya</span><span>${esc(fmtTime(s.next_run_at))}</span>` : ""}
        <span>Hasil</span><span>${s.auto_verify ? "verifikasi & ekspor otomatis" : "menunggu review operator"}</span>
        ${s.missing_folders ? `<span>Folder</span><span style="color:#ff9500">${s.missing_folders} belum dipilih</span>` : ""}
        <span>Terakhir</span><span>${last}</span>
        ${s.db_state && s.db_state !== "connected" ? `<span>Database</span><span style="color:#ff3b30">tidak terhubung</span>` : ""}
      </div>
      ${lr && lr.message ? `<div class="mba-muted" style="margin-top:6px">${esc(lr.message)}</div>` : ""}
      <div class="mba-sec">Proses berjalan</div>
      ${acts || `<div class="mba-muted">${s.enabled ? "Tidak ada proses — menunggu jadwal berikutnya." : "Assistant sedang tidur."}</div>`}
      ${events ? `<div class="mba-sec">Aktivitas terakhir</div>${events}` : ""}
      ${msg ? `<div class="mba-msg">${esc(msg)}</div>` : ""}
      <div class="mba-btns">
        ${s.enabled
          ? `<button type="button" data-act="sleep" ${pending ? "disabled" : ""}>Tidurkan</button>`
          : `<button type="button" class="mba-primary" data-act="activate" ${pending ? "disabled" : ""}>Aktifkan</button>`}
        <button type="button" data-act="run" ${pending || s.busy ? "disabled" : ""} title="Ambil hari data tertunda yang sudah lengkap tanpa menunggu jam pengambilan">Jalankan sekarang</button>
        <a class="mba-link" href="${SETTINGS_URL}">Pengaturan automasi →</a>
      </div>`;
  }

  async function refresh() {
    try {
      status = await call("/status");
      error = null;
      broadcast(status);
    } catch (e) {
      error = e.message;
    }
    render();
    schedule();
  }

  function schedule() {
    clearTimeout(timer);
    const fast = open || (status && status.busy);
    timer = setTimeout(refresh, fast ? 4000 : 15000);
  }

  async function act(kind) {
    pending = true;
    msg = "";
    render();
    try {
      if (kind === "activate") status = await call("/activate", "POST");
      else if (kind === "sleep") status = await call("/sleep", "POST");
      else if (kind === "run") status = (await call("/run-now", "POST")).status;
      broadcast(status);
    } catch (e) {
      msg = e.message;
    }
    pending = false;
    refresh();
  }

  btn.addEventListener("click", () => setOpen(!open));
  pop.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-act]");
    if (b) act(b.dataset.act);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && open) { setOpen(false); btn.focus(); } });
  document.addEventListener("pointerdown", (e) => { if (open && !root.contains(e.target)) setOpen(false); });
  window.addEventListener("mba-refresh", refresh);  // halaman pengaturan meminta segarkan
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  refresh();
}
