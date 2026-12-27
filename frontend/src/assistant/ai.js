/**
 * Bantuan AI (Gemini) di halaman Pengaturan Automasi:
 *   - pengaturan API key & daftar model
 *   - ✨ analisis hasil training + saran parameter analisis
 * Halaman utama (main.js) memberikan akses ke state lewat `ctx`.
 */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const API = "/api/assistant/ai";

async function api(path, init = {}) {
  const r = await fetch(API + path, { headers: { "Content-Type": "application/json", Accept: "application/json" }, ...init });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

let ai = { has_key: false, models: [], default_model: "", temperature: 0.2 };
let models = [];

function msg(el, text, warn = false) {
  el.className = warn ? "warn" : "muted-sm";
  el.textContent = text;
}

function busy(btn, on, label) {
  if (on) { btn.dataset.label = btn.textContent; btn.textContent = label; btn.disabled = true; }
  else { btn.textContent = btn.dataset.label || btn.textContent; btn.disabled = false; }
}

// ------------------------------------------------------------------ pengaturan
function renderSettings() {
  $("ai-key").value = "";
  $("ai-key-status").innerHTML = ai.has_key
    ? `Kunci tersimpan <code>${esc(ai.key_hint || "")}</code>${ai.key_source === ".env" ? " (dari backend/.env)" : ""} — isi kolom ini hanya untuk mengganti.`
    : "Belum ada kunci. Buat di Google AI Studio (aistudio.google.com/apikey). Kunci disimpan di komputer ini saja.";
  $("ai-key-clear").hidden = !ai.has_key || ai.key_source !== "pengaturan";
  renderModelChips();
  $("ai-temp").value = ai.temperature;
  $("ai-temp-out").textContent = Number(ai.temperature).toFixed(2);
}

function renderModelChips() {
  $("ai-models").innerHTML = models.length ? models.map((m) => `<span class="mchip">${esc(m)}
    <button type="button" data-rm="${esc(m)}" aria-label="Hapus ${esc(m)}" title="Hapus dari daftar">×</button></span>`).join("")
    : `<span class="warn">Daftar model kosong.</span>`;
  const def = models.includes(ai.default_model) ? ai.default_model : models[0];
  $("ai-default").innerHTML = models.map((m) => `<option ${m === def ? "selected" : ""}>${esc(m)}</option>`).join("");
  for (const sel of document.querySelectorAll(".ai-model-select")) {
    const cur = sel.value || def;
    sel.innerHTML = models.map((m) => `<option ${m === cur ? "selected" : ""}>${esc(m)}</option>`).join("");
  }
}

async function loadSettings() {
  ai = await api("/settings");
  models = [...ai.models];
  renderSettings();
}

async function saveSettings() {
  const body = { models, default_model: $("ai-default").value, temperature: Number($("ai-temp").value) };
  const key = $("ai-key").value.trim();
  if (key) body.api_key = key;
  ai = await api("/settings", { method: "PUT", body: JSON.stringify(body) });
  models = [...ai.models];
  renderSettings();
}

function needKey() {
  if (ai.has_key) return false;
  document.getElementById("ai-settings").scrollIntoView({ behavior: "smooth", block: "center" });
  msg($("ai-msg"), "Isi API key Gemini dan simpan terlebih dahulu.", true);
  $("ai-key").focus();
  return true;
}

// ------------------------------------------------------------------ dialog
function openDialog(id) {
  const d = $(id);
  renderModelChips();
  d.showModal();
}

document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-close]");
  if (c) c.closest("dialog").close();
});

function list(items) {
  return items && items.length ? `<ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
}

export function initAi(ctx) {
  // ---------------- pengaturan
  $("ai-models").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-rm]");
    if (!b) return;
    models = models.filter((m) => m !== b.dataset.rm);
    renderModelChips();
  });
  $("ai-model-add").addEventListener("click", () => {
    const v = $("ai-model-new").value.trim().replace(/^models\//, "");
    if (!v) return;
    if (!models.includes(v)) models.push(v);
    $("ai-model-new").value = "";
    renderModelChips();
  });
  $("ai-model-new").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("ai-model-add").click(); } });
  $("ai-temp").addEventListener("input", () => { $("ai-temp-out").textContent = Number($("ai-temp").value).toFixed(2); });
  $("ai-model-fetch").addEventListener("click", async (e) => {
    const b = e.currentTarget;
    busy(b, true, "Mengambil…");
    try {
      if ($("ai-key").value.trim()) await saveSettings();
      const { models: avail } = await api("/models");
      $("ai-model-list").innerHTML = avail.map((m) => `<option value="${esc(m.name)}">${esc(m.display_name || "")}</option>`).join("");
      msg($("ai-msg"), `${avail.length} model tersedia — ketik/pilih di kolom "nama model" lalu Tambah.`);
      $("ai-model-new").focus();
    } catch (err) {
      msg($("ai-msg"), err.message, true);
    } finally { busy(b, false); }
  });
  $("ai-save").addEventListener("click", async () => {
    try { await saveSettings(); msg($("ai-msg"), "Pengaturan AI tersimpan."); } catch (err) { msg($("ai-msg"), err.message, true); }
  });
  $("ai-key-clear").addEventListener("click", async () => {
    if (!confirm("Hapus API key Gemini dari komputer ini?")) return;
    try { ai = await api("/settings", { method: "PUT", body: JSON.stringify({ clear_key: true }) }); renderSettings(); msg($("ai-msg"), "Kunci dihapus."); }
    catch (err) { msg($("ai-msg"), err.message, true); }
  });
  $("ai-test").addEventListener("click", async (e) => {
    const b = e.currentTarget;
    busy(b, true, "Menguji…");
    try {
      if ($("ai-key").value.trim() || models.join() !== ai.models.join()) await saveSettings();
      const r = await api("/test", { method: "POST", body: JSON.stringify({ model: $("ai-default").value }) });
      msg($("ai-msg"), r.ok ? `Terhubung ke Gemini (${r.model}).` : `Gemini menjawab, tetapi tidak sesuai (${r.model}).`, !r.ok);
    } catch (err) {
      msg($("ai-msg"), err.message, true);
    } finally { busy(b, false); }
  });

  // ---------------- ✨ analisis hasil training
  let lastParams = null;
  $("btn-ai-training").addEventListener("click", () => {
    if (needKey()) return;
    const all = ctx.options().models || [];
    const used = new Set(Object.values(ctx.modelChoice()).filter((v) => v > 0));
    const pre = used.size ? used : new Set(all.filter((m) => m.enabled).map((m) => m.id));
    $("ait-files").innerHTML = all.length ? all.map((m) => `<label class="check sm"><input type="checkbox" value="${m.id}" ${pre.has(m.id) ? "checked" : ""} ${m.exists ? "" : "disabled"} />
        ${esc(m.name)} <em class="muted-sm">${esc(m.template_name || "")}${m.accuracy != null ? ` · akurasi ${Math.round(m.accuracy * 100)}%` : ""}${m.exists ? "" : " · file hilang"}</em></label>`).join("")
      : `<p class="warn">Belum ada file hasil training di Trimmer → Model AI.</p>`;
    $("ait-result").innerHTML = "";
    $("ait-apply").hidden = true;
    openDialog("dlg-ai-training");
  });
  $("ait-run").addEventListener("click", async (e) => {
    const b = e.currentTarget;
    const ids = [...$("ait-files").querySelectorAll("input:checked")].map((x) => Number(x.value));
    if (!ids.length) { msg($("ait-result"), "Pilih minimal satu file hasil training.", true); return; }
    busy(b, true, "Gemini menganalisis…");
    $("ait-apply").hidden = true;
    try {
      const r = await api("/training-advice", { method: "POST", body: JSON.stringify({
        model_ids: ids, question: $("ait-q").value, analysis: ctx.analysis(), model: $("ait-model").value }) });
      lastParams = r.analysis_params;
      const nParams = Object.keys(r.analysis_params || {}).length;
      $("ait-result").innerHTML = `
        ${r.summary ? `<p class="ai-summary">${esc(r.summary)}</p>` : ""}
        ${r.models.map((m) => `<div class="ai-model"><div><b>${esc(m.file)}</b> <span class="tag ${/baik/i.test(m.assessment) && !/perlu/i.test(m.assessment) ? "done" : /perlu/i.test(m.assessment) ? "error" : ""}">${esc(m.assessment)}</span></div>
          ${m.findings.length ? `<div class="muted-sm">Temuan</div>${list(m.findings)}` : ""}
          ${m.recommendations.length ? `<div class="muted-sm">Saran</div>${list(m.recommendations)}` : ""}</div>`).join("")}
        ${r.training_steps.length ? `<div class="ai-model"><b>Langkah training berikutnya</b>${list(r.training_steps)}</div>` : ""}
        ${nParams ? `<div class="ai-model"><b>Saran parameter analisis</b><ul>${Object.entries(r.analysis_params).map(([k, v]) =>
          `<li><code>${esc(k)}</code>: ${esc(ctx.analysis()[k])} → <b>${esc(v)}</b></li>`).join("")}</ul>
          ${r.params_reason ? `<p class="muted-sm">${esc(r.params_reason)}</p>` : ""}</div>` : ""}
        <p class="muted-sm">Model ${esc(r.model)} · saran AI perlu diverifikasi operator.</p>`;
      $("ait-apply").hidden = !nParams;
    } catch (err) {
      msg($("ait-result"), err.message, true);
    } finally { busy(b, false); }
  });
  $("ait-apply").addEventListener("click", () => {
    if (!lastParams) return;
    ctx.applyAnalysis(lastParams);
    $("ait-apply").hidden = true;
    ctx.showMsg("Saran parameter analisis diterapkan ke bagian 5. Periksa lalu simpan.");
    $("dlg-ai-training").close();
  });

  loadSettings().catch((err) => msg($("ai-msg"), `Pengaturan AI belum dapat dimuat: ${err.message}`, true));
}
