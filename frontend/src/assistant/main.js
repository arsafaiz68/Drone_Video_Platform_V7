import "../menu/menu.css";
import "./assistant.css";
import { initTheme } from "../shared/theme.js";
import { initAssistant } from "../shared/assistant.js";
import { initAi } from "./ai.js";

initTheme();
initAssistant({ alwaysShow: true });

const $ = (id) => document.getElementById(id);
const form = $("form");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let config = null;
let defaults = null;
let options = null;
let selected = new Set();
let names = {};
let folders = {};
let dirty = false;

async function api(path, init = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json", Accept: "application/json" }, ...init });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
function set(obj, path, v) {
  const ks = path.split(".");
  const last = ks.pop();
  ks.reduce((o, k) => (o[k] ??= {}), obj)[last] = v;
}

function fmtTime(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso
    : d.toLocaleString("id-ID", { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

const pad = (n) => String(n).padStart(2, "0");
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseDate = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const dayLabel = (s, opts = { weekday: "long", day: "numeric", month: "short", year: "numeric" }) =>
  parseDate(s).toLocaleDateString("id-ID", opts);

function opt(value, label, cur) {
  return `<option value="${esc(value)}" ${String(value) === String(cur) ? "selected" : ""}>${esc(label)}</option>`;
}

/** Tanggal data dari isian jadwal (kosong = kemarin), sama dengan backend. */
function scheduleDates() {
  const start = form.elements["schedule.start_date"].value;
  const n = Math.max(1, Math.min(Number(form.elements["schedule.days"].value) || 1, options?.max_days || 31));
  const base = start ? parseDate(start) : (() => { const d = new Date(); d.setDate(d.getDate() - 1); return d; })();
  return Array.from({ length: n }, (_, i) => { const d = new Date(base); d.setDate(d.getDate() + i); return isoDate(d); });
}

function runLabel(dateStr) {
  const d = parseDate(dateStr);
  d.setDate(d.getDate() + 1);
  return `${d.toLocaleDateString("id-ID", { weekday: "long", day: "numeric", month: "short" })} ${form.elements["schedule.run_time"].value || "00:01"}`;
}

const locName = (id) => names[String(id)] || `Simpul #${id}`;
const safeName = (s) => String(s).replace(/[<>:"/\\|?*\x00-\x1f]+/g, " ").replace(/\s+/g, " ").trim().replace(/[. ]+$/, "") || "Simpul";

// ------------------------------------------------------------------ isi form
function fillSelects() {
  const o = options;
  $("sel-parallel").innerHTML = Array.from({ length: o.max_parallel || 3 }, (_, i) => opt(i + 1, `${i + 1} video`, config.download.parallel)).join("");
  $("sel-conc").innerHTML = o.concurrency_options.map((c) => opt(c, `${c} video`, config.trimmer.concurrency)).join("");
  const hasAuto = o.projects.some((p) => p.name === o.auto_project_name);
  $("sel-project").innerHTML = opt(0, `${o.auto_project_name}${hasAuto ? "" : " (dibuat otomatis)"}`, config.trimmer.project_id)
    + o.projects.filter((p) => p.name !== o.auto_project_name || p.id === config.trimmer.project_id)
      .map((p) => opt(p.id, p.name, config.trimmer.project_id)).join("");
  const r = $("dur-range");
  r.min = Math.min(...o.durations);
  r.max = Math.max(...o.durations);
}

function fillForm() {
  for (const el of form.elements) {
    if (!el.name || !el.name.includes(".")) continue;
    const v = get(config, el.name);
    if (el.type === "checkbox") el.checked = !!v;
    else el.value = v ?? "";
  }
  selected = new Set(config.sources.location_ids);
  names = { ...names, ...config.sources.location_names };
  folders = structuredClone(config.folders || {});
  modelChoice = { ...(config.models || {}) };
  $("models").innerHTML = "";
  renderLocations();
  renderModels();
  renderSchedule();
  renderDuration();
  dirty = false;
  $("save-msg").textContent = "";
}

function renderDuration() {
  $("dur-out").textContent = `${$("dur-range").value} detik`;
  const on = form.elements["trimmer.auto_verify"].checked;
  $("verify-hint").textContent = on
    ? "Setelah analisis selesai, semua kandidat AI diterima dan setiap video langsung diekspor ke folder hasil Trimmer hari & simpulnya."
    : "Setelah analisis selesai, video hasil dibuat dan menunggu review operator di Trimmer. Ekspor manual tetap masuk ke folder hasil Trimmer hari & simpulnya.";
}

function renderSchedule() {
  const dates = scheduleDates();
  const first = dates[0];
  const last = dates[dates.length - 1];
  $("day-preview").innerHTML = `<b>${dates.length} hari data</b>: ${esc(dayLabel(first))}${dates.length > 1 ? ` s.d. ${esc(dayLabel(last))}` : ""}.
    Data ${esc(dayLabel(first, { weekday: "long", day: "numeric", month: "short" }))} diambil ${esc(runLabel(first))}.`;
  renderFolders();
}

function renderLocations() {
  const box = $("loc-list");
  const q = $("loc-search").value.trim().toLowerCase();
  let locs = options.locations || [];
  for (const l of locs) names[String(l.id)] = l.name;
  if (!locs.length) locs = [...selected].map((id) => ({ id, name: locName(id), category: null }));
  const shown = locs.filter((l) => !q || `${l.name} ${l.category || ""}`.toLowerCase().includes(q));
  const err = options.locations_error
    ? `<p class="warn">Daftar simpul dari database belum dapat dimuat: ${esc(options.locations_error)}</p>` : "";
  box.innerHTML = err + (shown.length ? shown.map((l) => `
    <label class="loc ${selected.has(l.id) ? "on" : ""}">
      <input type="checkbox" value="${l.id}" ${selected.has(l.id) ? "checked" : ""} />
      <span>${esc(l.name)}</span>${l.category ? `<em>${esc(l.category)}</em>` : ""}
    </label>`).join("") : `<p class="muted-sm">Tidak ada simpul${q ? " yang cocok" : ""}.</p>`);
  box.dataset.shown = shown.map((l) => l.id).join(",");
  $("loc-count").textContent = `${selected.size} simpul dipilih`;
}

function cell(date, loc) {
  return (folders[date] ??= {})[String(loc)] ??= { download: "", trimmer: "" };
}

function renderFolders() {
  const box = $("folders");
  const dates = scheduleDates();
  const locs = [...selected].sort((a, b) => locName(a).localeCompare(locName(b)));
  if (!locs.length) {
    box.innerHTML = `<p class="muted-sm">Pilih simpul terlebih dahulu.</p>`;
    $("folder-count").textContent = "";
    return;
  }
  let missing = 0;
  box.innerHTML = dates.map((d) => `
    <div class="fday">
      <div class="fday-head"><b>Data ${esc(dayLabel(d))}</b><span class="muted-sm">diambil ${esc(runLabel(d))}</span></div>
      <table><thead><tr><th>Simpul</th><th>Folder unduhan</th><th>Folder hasil Trimmer</th></tr></thead><tbody>
      ${locs.map((loc) => {
        const c = (folders[d] || {})[String(loc)] || {};
        return `<tr><td class="fname">${esc(locName(loc))}</td>${["download", "trimmer"].map((k) => {
          if (!c[k]) missing += 1;
          return `<td><span class="pick"><input type="text" data-date="${d}" data-loc="${loc}" data-kind="${k}"
            value="${esc(c[k] || "")}" placeholder="belum dipilih" class="${c[k] ? "" : "empty"}" aria-label="Folder ${k === "download" ? "unduhan" : "hasil Trimmer"} ${esc(locName(loc))} ${d}" />
            <button type="button" class="btn sm" data-pick="${k}" data-date="${d}" data-loc="${loc}">Pilih…</button></span></td>`;
        }).join("")}</tr>`;
      }).join("")}
      </tbody></table>
    </div>`).join("");
  const total = dates.length * locs.length * 2;
  $("folder-count").innerHTML = missing
    ? `<span class="warn">${missing} dari ${total} folder belum dipilih.</span>`
    : `Semua ${total} folder sudah dipilih.`;
}

/** Pilihan model per simpul (disimpan saat daftar simpul berubah agar tidak hilang). */
let modelChoice = {};

function captureModels() {
  for (const s of $("models").querySelectorAll("select[data-model]")) modelChoice[s.dataset.model] = Number(s.value);
}

function renderModels() {
  captureModels();
  const box = $("models");
  const locs = [...selected].sort((a, b) => locName(a).localeCompare(locName(b)));
  if (!locs.length) { box.innerHTML = `<p class="muted-sm">Pilih simpul terlebih dahulu.</p>`; return; }
  const models = options.models || [];
  const byTpl = {};
  for (const m of models) (byTpl[m.template_name || "Jenis tidak diketahui"] ??= []).push(m);
  const label = (m) => `${m.name}${m.accuracy != null ? ` · akurasi ${Math.round(m.accuracy * 100)}%` : ""}`
    + `${m.enabled ? " · aktif" : ""}${m.exists ? "" : " · FILE HILANG"}`;
  const loc = (id) => (options.locations || []).find((l) => l.id === id) || {};
  box.innerHTML = locs.map((id) => {
    const info = loc(id);
    const cur = modelChoice[String(id)] ?? 0;
    const active = models.find((m) => m.enabled && m.template_code === info.template_code);
    const groups = Object.entries(byTpl).map(([tpl, ms]) =>
      `<optgroup label="${esc(tpl)}">${ms.map((m) => opt(m.id, label(m), cur)).join("")}</optgroup>`).join("");
    const chosen = models.find((m) => m.id === cur);
    const note = chosen
      ? (chosen.template_code !== info.template_code
        ? `Jenis lokasi video mengikuti model: <b>${esc(chosen.template_name || "?")}</b>${info.template_name ? ` (nama simpul terdeteksi ${esc(info.template_name)})` : ""}.`
        : `Jenis lokasi: ${esc(chosen.template_name || "?")}.`)
      : `Jenis lokasi terdeteksi: ${esc(info.template_name || "tidak dikenali — memakai jenis proyek")}.`;
    return `<div class="mrow"><div class="mname"><b>${esc(locName(id))}</b><small>${note}</small></div>
      <select data-model="${id}" aria-label="Model AI ${esc(locName(id))}">
        ${opt(0, `Ikuti model aktif${active ? ` (${active.name})` : info.template_name ? " (belum ada untuk jenis ini)" : ""}`, cur)}
        ${opt(-1, "Tanpa model titik (estimasi urutan template)", cur)}
        ${groups}
      </select></div>`;
  }).join("");
}

function readForm() {
  const c = structuredClone(config);
  for (const el of form.elements) {
    if (!el.name || !el.name.includes(".")) continue;
    const def = get(defaults, el.name);
    let v;
    if (el.type === "checkbox") v = el.checked;
    else if (el.type === "date" || el.type === "time") v = el.value || (def ?? null);
    else if (typeof def === "number" || el.type === "number" || el.type === "range") v = el.value === "" ? def : Number(el.value);
    else v = el.value;
    set(c, el.name, v);
  }
  c.sources.location_ids = [...selected];
  c.sources.location_names = Object.fromEntries([...selected].map((id) => [String(id), locName(id)]));
  const dates = new Set(scheduleDates());
  c.folders = {};
  for (const [d, row] of Object.entries(folders)) {
    if (!dates.has(d)) continue;
    for (const [loc, v] of Object.entries(row)) {
      if (selected.has(Number(loc)) && (v.download || v.trimmer)) (c.folders[d] ??= {})[loc] = { ...v };
    }
  }
  captureModels();
  c.models = Object.fromEntries([...selected].map((id) => [String(id), modelChoice[String(id)] ?? 0]));
  return c;
}

function markDirty() {
  dirty = true;
  $("save-msg").className = "muted-sm";
  $("save-msg").textContent = "Ada perubahan yang belum disimpan.";
}

// ------------------------------------------------------------------ status
const DAY_STATUS = { pending: "menunggu", downloading: "mengunduh", analyzing: "analisis", exporting: "ekspor",
  done: "selesai", nothing: "tidak ada stream", error: "gagal" };

function renderStatus(s) {
  if (!s) return;
  $("hero-status").innerHTML = `<span class="dot ${s.enabled ? "ok" : ""}"></span>${esc(s.phase_label)}`;
  $("ctl-text").innerHTML = s.enabled
    ? `<b>Assistant aktif</b> — ${esc(s.phase_label.toLowerCase())}`
    : `<b>Assistant tidur</b>${s.busy ? " — menyelesaikan proses yang sudah berjalan" : ""}`;
  const parts = [];
  if (s.enabled && s.next_run_at) parts.push(`Pengambilan berikutnya ${fmtTime(s.next_run_at)}`);
  if (s.last_run_at) parts.push(`terakhir ${fmtTime(s.last_run_at)}`);
  if (s.missing_folders) parts.push(`${s.missing_folders} folder belum dipilih`);
  if (s.db_state && s.db_state !== "connected") parts.push("database livestream tidak terhubung");
  $("ctl-sub").textContent = parts.join(" · ");
  $("day-status").innerHTML = (s.days || []).map((d) => {
    const again = ["done", "nothing", "error", "exporting"].includes(d.status)
      ? ` <button type="button" class="link" data-reset-day="${d.date}" title="Ambil ulang data hari ini (stream yang sudah diunduh tetap dilewati)">ambil ulang</button>` : "";
    return `<span class="chip ${esc(d.status)}" title="Diambil ${esc(fmtTime(d.run_at))}">${esc(dayLabel(d.date, { weekday: "short", day: "numeric", month: "short" }))}
      · ${esc(DAY_STATUS[d.status] || d.status)}${again}</span>`;
  }).join("");
  const t = $("btn-toggle");
  t.textContent = s.enabled ? "Tidurkan" : "Aktifkan";
  t.classList.toggle("primary", !s.enabled);
  $("btn-run").disabled = s.phase === "downloading";
}

async function loadRuns() {
  try {
    const { runs } = await api("/api/assistant/runs");
    const label = { downloading: "Mengunduh", analyzing: "Analisis AI", exporting: "Ekspor", nothing: "Tidak ada stream baru",
      error: "Gagal", done: "Selesai", collecting: "Mengambil data" };
    $("runs").innerHTML = runs.length ? `<table><thead><tr><th>Data</th><th>Diambil</th><th>Status</th><th>Simpul · video</th>
      <th>Batch Trimmer</th><th>Keterangan</th></tr></thead><tbody>${runs.map((r) => {
        const groups = (r.groups || []).map((g) => `${esc(g.location_name)} · ${g.queued || 0}`).join("<br>");
        const bids = (r.groups || []).flatMap((g) => g.trimmer_batch_ids || []);
        return `<tr>
        <td>${r.data_date ? esc(dayLabel(r.data_date, { weekday: "short", day: "numeric", month: "short" })) : "–"}</td>
        <td>${esc(fmtTime(r.started_at))}<div class="muted-sm">${r.trigger === "manual" ? "manual" : "jadwal"}</div></td>
        <td><span class="tag ${esc(r.status)}">${esc(label[r.status] || r.status)}</span></td>
        <td>${groups || "–"}</td>
        <td>${bids.map((b) => `<a href="/trimmer/#/batches/${b}">#${b}</a>`).join(" ") || "–"}</td>
        <td class="wrap">${esc(r.message || "")}</td></tr>`;
      }).join("")}</tbody></table>`
      : `<p class="muted-sm">Belum ada siklus.</p>`;
  } catch (e) {
    $("runs").innerHTML = `<p class="warn">${esc(e.message)}</p>`;
  }
}

function showMsg(text, warn = false) {
  $("save-msg").className = warn ? "warn" : "muted-sm";
  $("save-msg").textContent = text;
}

// ------------------------------------------------------------------ aksi
async function load() {
  const [c, o] = await Promise.all([api("/api/assistant/config"), api("/api/assistant/options")]);
  config = c.config;
  defaults = c.defaults;
  options = o;
  fillSelects();
  fillForm();
}

async function save() {
  showMsg("Menyimpan…");
  try {
    const r = await api("/api/assistant/config", { method: "PUT", body: JSON.stringify({ config: readForm() }) });
    config = r.config;
    fillForm();
    showMsg(r.missing_folders.length ? `Tersimpan — ${r.missing_folders.length} folder belum dipilih.` : "Pengaturan tersimpan.",
      r.missing_folders.length > 0);
    window.dispatchEvent(new Event("mba-refresh"));
    return true;
  } catch (e) {
    showMsg(e.message, true);
    return false;
  }
}

async function pickFolder(initial) {
  const { path } = await api("/api/downloader/local/pick", { method: "POST", body: JSON.stringify({ initial: initial || null }) });
  return path;
}

form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
form.addEventListener("input", (e) => {
  const t = e.target;
  if (t.dataset.kind) {
    cell(t.dataset.date, t.dataset.loc)[t.dataset.kind] = t.value.trim();
    t.classList.toggle("empty", !t.value.trim());
  } else if (t.name?.startsWith("schedule.")) {
    renderSchedule();
  } else if (t.name === "trimmer.final_duration" || t.name === "trimmer.auto_verify") {
    renderDuration();
  }
  if (t.id !== "loc-search") markDirty();
});
form.addEventListener("change", (e) => {
  if (e.target.name === "trimmer.auto_verify") renderDuration();
  if (e.target.dataset.model) renderModels();  // perbarui keterangan jenis lokasi
});

$("loc-list").addEventListener("change", (e) => {
  if (e.target.type !== "checkbox") return;
  const id = Number(e.target.value);
  e.target.checked ? selected.add(id) : selected.delete(id);
  e.target.closest(".loc").classList.toggle("on", e.target.checked);
  $("loc-count").textContent = `${selected.size} simpul dipilih`;
  renderFolders();
  renderModels();
});
$("loc-search").addEventListener("input", renderLocations);
$("loc-all").addEventListener("click", () => {
  for (const id of ($("loc-list").dataset.shown || "").split(",").filter(Boolean)) selected.add(Number(id));
  renderLocations();
  renderFolders();
  renderModels();
  markDirty();
});
$("loc-none").addEventListener("click", () => { selected.clear(); renderLocations(); renderFolders(); renderModels(); markDirty(); });
$("btn-reset").addEventListener("click", () => load().catch((e) => showMsg(e.message, true)));

$("folders").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-pick]");
  if (!b) return;
  const c = cell(b.dataset.date, b.dataset.loc);
  try {
    b.disabled = true;
    const path = await pickFolder(c[b.dataset.pick]);
    if (path) { c[b.dataset.pick] = path; renderFolders(); markDirty(); }
  } catch (err) {
    showMsg(err.message, true);
  } finally {
    b.disabled = false;
  }
});

document.querySelectorAll("button[data-fill]").forEach((b) => b.addEventListener("click", async () => {
  const kind = b.dataset.fill;
  if (!selected.size) { showMsg("Pilih simpul terlebih dahulu.", true); return; }
  try {
    const base = await pickFolder(kind === "download" ? options.default_output_dir : null);
    if (!base) return;
    const sep = base.includes("\\") ? "\\" : "/";
    const root = base.replace(/[\\/]+$/, "");
    const overwrite = $("fill-overwrite").checked;
    let n = 0;
    for (const d of scheduleDates()) {
      for (const loc of selected) {
        const c = cell(d, loc);
        if (c[kind] && !overwrite) continue;
        c[kind] = [root, d, safeName(locName(loc))].join(sep);
        n += 1;
      }
    }
    renderFolders();
    markDirty();
    showMsg(`${n} folder ${kind === "download" ? "unduhan" : "hasil Trimmer"} diisi dari ${root}. Simpan untuk menerapkan.`);
  } catch (err) {
    showMsg(err.message, true);
  }
}));

$("btn-trimmer-defaults").addEventListener("click", async () => {
  try {
    const { values } = await api("/api/settings");
    for (const k of Object.keys(defaults.analysis)) {
      const el = form.elements[`analysis.${k}`];
      if (!el || values[k] === undefined) continue;
      if (el.type === "checkbox") el.checked = !!values[k];
      else el.value = values[k];
    }
    markDirty();
  } catch (e) {
    showMsg(e.message, true);
  }
});

$("btn-toggle").addEventListener("click", async () => {
  const on = $("btn-toggle").textContent === "Aktifkan";
  if (on && dirty && !(await save())) return;
  try {
    renderStatus(await api(`/api/assistant/${on ? "activate" : "sleep"}`, { method: "POST" }));
    window.dispatchEvent(new Event("mba-refresh"));
  } catch (e) {
    showMsg(e.message, true);
  }
});

$("btn-run").addEventListener("click", async () => {
  if (dirty && !(await save())) return;
  $("btn-run").disabled = true;
  try {
    const { run, status } = await api("/api/assistant/run-now", { method: "POST" });
    renderStatus(status);
    const day = dayLabel(run.data_date, { weekday: "long", day: "numeric", month: "short" });
    showMsg(run.status === "error" ? run.message
      : run.status === "nothing" ? `Data ${day}: tidak ada stream baru.` : `Data ${day}: mengunduh ${run.queued} video…`,
    run.status === "error");
    loadRuns();
    window.dispatchEvent(new Event("mba-refresh"));
  } catch (e) {
    showMsg(e.message, true);
    $("btn-run").disabled = false;
  }
});

$("day-status").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-reset-day]");
  if (!b) return;
  if (!confirm(`Ambil ulang data ${dayLabel(b.dataset.resetDay)}? Stream yang sudah diunduh tetap dilewati.`)) return;
  try {
    renderStatus(await api(`/api/assistant/days/${b.dataset.resetDay}/reset`, { method: "POST" }));
    window.dispatchEvent(new Event("mba-refresh"));
  } catch (err) {
    showMsg(err.message, true);
  }
});

$("btn-reset-seen").addEventListener("click", async () => {
  if (!confirm("Stream yang sudah pernah diambil Assistant akan dianggap baru dan dapat diunduh lagi. Lanjutkan?")) return;
  const { cleared } = await api("/api/assistant/reset-seen", { method: "POST" });
  showMsg(`${cleared} stream dilupakan.`);
});

window.addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });
// status dari widget monyet (polling di sana) -> perbarui kontrol & riwayat di halaman ini
let lastKey = null;
window.addEventListener("mba-status", (e) => {
  renderStatus(e.detail);
  const key = JSON.stringify([e.detail.last_run_at, e.detail.last_run?.status, e.detail.activities?.length,
    (e.detail.days || []).map((d) => d.status)]);
  if (key !== lastKey) { lastKey = key; loadRuns(); }
});

// ------------------------------------------------------------------ bantuan AI (Gemini)
function analysisValues() {
  const out = {};
  for (const k of Object.keys(defaults?.analysis || {})) {
    const el = form.elements[`analysis.${k}`];
    if (el) out[k] = el.type === "checkbox" ? el.checked : Number(el.value);
  }
  return out;
}

initAi({
  selected: () => selected,
  dates: scheduleDates,
  location: (id) => (options?.locations || []).find((l) => l.id === Number(id)) || {},
  locName,
  cell,
  renderFolders,
  markDirty,
  showMsg,
  options: () => options || {},
  modelChoice: () => { captureModels(); return modelChoice; },
  analysis: analysisValues,
  applyAnalysis: (params) => {
    for (const [k, v] of Object.entries(params)) {
      const el = form.elements[`analysis.${k}`];
      if (!el) continue;
      if (el.type === "checkbox") el.checked = !!v;
      else el.value = v;
    }
    markDirty();
  },
});

load().catch((e) => showMsg(`Pengaturan belum dapat dimuat: ${e.message}`, true));
loadRuns();
