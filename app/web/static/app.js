"use strict";
// All DOM is built with textContent (never innerHTML with data) to prevent XSS.
const $ = (s, r = document) => r.querySelector(s);
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v; // CSSOM: allowed under a strict CSP
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined) e.append(k instanceof Node ? k : String(k));
  return e;
}
function cookie(n) { const m = document.cookie.match(new RegExp("(?:^|; )" + n + "=([^;]*)")); return m ? decodeURIComponent(m[1]) : ""; }
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 4000); }
async function api(path, opts = {}) {
  const o = { method: opts.method || "GET", headers: { "x-csrf-token": cookie("aeo_csrf") }, credentials: "same-origin" };
  if (opts.body !== undefined) { o.headers["content-type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && document.body.dataset.page !== "login.html") { location.href = "/login"; throw new Error("auth"); }
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    let d = data.detail;
    if (Array.isArray(d)) d = d.map(x => (x.loc ? x.loc.slice(-1)[0] + ": " : "") + x.msg).join("; ");
    throw new Error(d || ("Request failed (" + r.status + ")"));
  }
  return data;
}
const lines = s => s.split("\n").map(x => x.trim()).filter(Boolean);
const pct = v => (v === null || v === undefined) ? "–" : v.toFixed(0) + "%";
let ME = null, PROVIDERS = [];

async function boot() {
  const page = document.body.dataset.page;
  if (page === "login.html") return initLogin();
  try { ME = await api("/api/auth/me"); } catch (e) { return; }
  $("#nav").hidden = false;
  $("#who").textContent = ME.email + " · " + ME.tenant;
  $("#logout").onclick = async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); location.href = "/login"; };
  const isAdmin = ME.role !== "member";
  ({ "dashboard.html": initDashboard, "settings.html": initSettings, "prompts.html": initPrompts, "runs.html": initRuns }[page] || (() => {}))(isAdmin);
}

function formData(f) { return Object.fromEntries(new FormData(f).entries()); }
function initLogin() {
  const go = (form, path) => form.addEventListener("submit", async ev => {
    ev.preventDefault(); const b = form.querySelector("button"); b.disabled = true;
    try { await api(path, { method: "POST", body: formData(form) }); location.href = "/"; }
    catch (e) { toast(e.message); } finally { b.disabled = false; }
  });
  go($("#login-form"), "/api/auth/login"); go($("#register-form"), "/api/auth/register");
}

// ------------------------------------------------------------- dashboard
async function initDashboard() {
  const [metrics, cites, gaps] = await Promise.all([api("/api/metrics"), api("/api/metrics/top-citations"), api("/api/metrics/gaps")]);
  $("#dash-title").textContent = "AI visibility · " + ME.brand_name;
  if (!metrics.length) { $("#empty").hidden = false; return; }
  $("#dash").hidden = false;
  const platforms = [...new Set(metrics.map(m => m.platform))].filter(p => p !== "all");
  const sel = $("#platform-filter");
  platforms.forEach(p => sel.append(el("option", { value: p }, p)));
  const render = () => {
    const plat = sel.value;
    const rows = metrics.filter(m => m.platform === plat);
    const latest = rows[rows.length - 1];
    const a = $("#alert"); a.hidden = !latest.alert; a.textContent = latest.alert || "";
    const k = $("#kpis"); k.replaceChildren(
      kpi("Unprompted mention", pct(latest.unprompted_mention_rate), "of " + latest.unprompted_answers + " non-brand answers"),
      kpi("Mention rate", pct(latest.mention_rate), "of " + latest.answers + " answers"),
      kpi("Share of voice", pct(latest.share_of_voice), "of all brand mentions"),
      kpi("Avg position", latest.avg_position == null ? "–" : latest.avg_position.toFixed(1), "when named"),
      kpi("Recommended", pct(latest.recommendation_rate), "of " + latest.answers + " answers"),
      kpi("Citation share", pct(latest.citation_share), "links to your site"));
    const intents = Object.entries(latest.by_intent || {});
    $("#intents").replaceChildren(el("table", {}, el("tr", {}, el("th", {}, "Question type"), el("th", {}, "Answers"), el("th", {}, "Mention rate")),
      intents.map(([i, v]) => el("tr", {}, el("td", {}, i), el("td", {}, v.answers), el("td", {}, pct(v.mention_rate))))));
  };
  sel.onchange = render; render();
  drawTrend(metrics, ["all", ...platforms]);
  const max = Math.max(1, ...cites.items.map(c => c.count));
  $("#cites").replaceChildren(...(cites.items.length ? cites.items.map(c => el("div", { class: "bar" },
    el("span", { title: c.domain }, c.domain), el("div", { class: "track" }, el("div", { class: "fill" + (c.own ? " own" : ""), style: "width:" + (100 * c.count / max) + "%" })), el("span", {}, c.count)))
    : [el("p", { class: "muted" }, "No citations recorded.")]));
  $("#gaps").replaceChildren(...(gaps.length ? gaps.map(g => el("li", {}, g.code + " " + g.text)) : [el("li", { class: "muted" }, "None this run.")]));
}
function kpi(l, v, n) { return el("div", { class: "kpi" }, el("div", { class: "l" }, l), el("div", { class: "v" }, v), el("div", { class: "n" }, n)); }
function drawTrend(metrics, series) {
  const NS = "http://www.w3.org/2000/svg", W = 600, H = 220, P = 30;
  const labels = [...new Set(metrics.map(m => m.run_id))];
  const svg = document.createElementNS(NS, "svg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Unprompted mention rate per run");
  const x = i => P + (labels.length < 2 ? (W - 2 * P) / 2 : i * (W - 2 * P) / (labels.length - 1));
  const y = v => H - P - (v / 100) * (H - 2 * P);
  const mk = (t, a) => { const e = document.createElementNS(NS, t); for (const k in a) { if (k === "fill" || k === "stroke") e.style[k] = a[k]; else e.setAttribute(k, a[k]); } return e; };
  [0, 50, 100].forEach(v => { svg.append(mk("line", { x1: P, x2: W - P, y1: y(v), y2: y(v), stroke: "currentColor", "stroke-opacity": .12 })); const t = mk("text", { x: 2, y: y(v) + 4 }); t.textContent = v + "%"; svg.append(t); });
  const colors = ["var(--ink)", "var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];
  const legend = $("#legend"); legend.replaceChildren();
  series.forEach((s, si) => {
    const pts = labels.map((rid, i) => { const m = metrics.find(m => m.run_id === rid && m.platform === s); return m ? [x(i), y(m.unprompted_mention_rate), m] : null; }).filter(Boolean);
    if (!pts.length) return;
    svg.append(mk("polyline", { points: pts.map(p => p[0] + "," + p[1]).join(" "), fill: "none", stroke: colors[si % 5], "stroke-width": s === "all" ? 2.5 : 2 }));
    pts.forEach(p => { const c = mk("circle", { cx: p[0], cy: p[1], r: 3.5, fill: colors[si % 5] }); const t = mk("title", {}); t.textContent = `${s} · ${p[2].run_label}: ${pct(p[2].unprompted_mention_rate)}`; c.append(t); svg.append(c); });
    legend.append(el("span", {}, el("i", { style: "background:" + colors[si % 5] }), s));
  });
  labels.forEach((rid, i) => { if (labels.length > 8 && i % Math.ceil(labels.length / 8)) return; const m = metrics.find(m => m.run_id === rid); const t = mk("text", { x: x(i), y: H - 8, "text-anchor": "middle" }); t.textContent = m.run_label.slice(5); svg.append(t); });
  $("#trend").replaceChildren(svg);
}

// ------------------------------------------------------------- settings
async function initSettings(isAdmin) {
  PROVIDERS = await api("/api/providers");
  const [s, keys] = await Promise.all([api("/api/settings"), api("/api/keys")]);
  renderKeys(keys, isAdmin);
  const f = $("#settings-form");
  for (const [k, v] of Object.entries(s)) {
    const i = f.elements[k]; if (!i) continue;
    if (i.type === "checkbox") i.checked = !!v; else i.value = Array.isArray(v) ? v.join("\n") : (v ?? "");
  }
  // Live model lists for every provider with a saved key (providers retire models often).
  const live = {};
  await Promise.all(keys.map(async k => { try { live[k.provider] = await api(`/api/keys/${k.provider}/models`); } catch (e) { /* member or offline */ } }));
  const modelsFor = p => (live[p.id] && live[p.id].models.length) ? live[p.id].models : p.models;
  const modelNote = (p, cur) => {
    const L = live[p.id]; if (!L) return "";
    if (L.error) return "Could not load models: " + L.error;
    if (L.live && cur && !L.models.includes(cur)) return "⚠ \"" + cur + "\" is not available to your key. Pick one from the list.";
    return L.live ? L.models.length + " models available to your key" : "";
  };
  const pl = $("#platforms"); pl.replaceChildren();
  PROVIDERS.filter(p => p.can_search).forEach(p => {
    const cur = s.platforms.find(x => x.provider === p.id);
    const dl = "m-" + p.id, ms = modelsFor(p);
    const val = cur ? cur.model : (p.default_model || ms[0] || "");
    pl.append(el("div", { class: "platrow" },
      el("label", { class: "check" }, el("input", { type: "checkbox", "data-plat": p.id, checked: !!cur }), p.label),
      el("div", {}, el("input", { "data-model": p.id, value: val, list: dl, placeholder: "model name", "aria-label": p.label + " model" }),
        el("datalist", { id: dl }, ms.map(m => el("option", { value: m }))),
        el("small", { class: "muted" }, modelNote(p, cur && cur.model)))));
  });
  const rp = $("#reader-provider");
  rp.replaceChildren(el("option", { value: "" }, "— choose —"), ...PROVIDERS.filter(p => p.can_read).map(p => el("option", { value: p.id }, p.label)));
  rp.value = s.reader_provider || "";
  const syncReader = () => { const p = PROVIDERS.find(x => x.id === rp.value); const ms = p ? modelsFor(p) : []; $("#reader-models").replaceChildren(...ms.map(m => el("option", { value: m }))); if (p && !$("#reader-model").value) $("#reader-model").value = p.default_model || ms[0] || ""; $("#reader-note").textContent = p ? modelNote(p, $("#reader-model").value) : ""; };
  rp.onchange = () => { $("#reader-model").value = ""; syncReader(); }; syncReader();
  if (!isAdmin) [...f.elements].forEach(e => e.disabled = true);
  f.addEventListener("submit", async ev => {
    ev.preventDefault();
    const d = formData(f);
    const body = {
      brand_name: d.brand_name, brand_domain: d.brand_domain, brand_aliases: lines(d.brand_aliases || ""), competitors: lines(d.competitors || ""),
      platforms: [...document.querySelectorAll("[data-plat]")].filter(c => c.checked).map(c => ({ provider: c.dataset.plat, model: $(`[data-model="${c.dataset.plat}"]`).value.trim() })),
      reader_provider: d.reader_provider, reader_model: d.reader_model.trim(), samples_per_prompt: +d.samples_per_prompt, max_calls_per_run: +d.max_calls_per_run,
      alert_threshold_pts: +d.alert_threshold_pts, schedule_enabled: f.elements.schedule_enabled.checked, schedule_weekday: +d.schedule_weekday, schedule_hour_utc: +d.schedule_hour_utc,
    };
    try { await api("/api/settings", { method: "PUT", body }); toast("Settings saved"); } catch (e) { toast(e.message); }
  });
}
function renderKeys(keys, isAdmin) {
  const box = $("#keys"); box.replaceChildren();
  PROVIDERS.forEach(p => {
    const k = keys.find(x => x.provider === p.id);
    const input = el("input", { type: "password", autocomplete: "off", placeholder: k ? "•••• " + k.last4 + " (enter a new key to replace)" : "Paste API key", "aria-label": p.label + " API key", disabled: !isAdmin });
    const status = k ? el("span", { class: "pill " + k.status, title: k.last_error || "" }, k.status) : el("span", { class: "pill" }, "not set");
    const save = el("button", { disabled: !isAdmin, onclick: async () => {
      if (!input.value.trim()) return toast("Paste a key first");
      save.disabled = true;
      try { await api("/api/keys/" + p.id, { method: "PUT", body: { api_key: input.value } }); input.value = ""; toast(p.label + " key saved"); renderKeys(await api("/api/keys"), isAdmin); }
      catch (e) { toast(e.message); } finally { save.disabled = false; }
    } }, "Save");
    const actions = el("div", { class: "row" }, save,
      k && el("button", { class: "secondary", disabled: !isAdmin, onclick: async () => { try { const r = await api(`/api/keys/${p.id}/test`, { method: "POST" }); toast("Status: " + r.status + (r.last_error ? " — " + r.last_error : "")); renderKeys(await api("/api/keys"), isAdmin); } catch (e) { toast(e.message); } } }, "Test"),
      k && el("button", { class: "danger", disabled: !isAdmin, onclick: async () => { if (!confirm("Remove the " + p.label + " key?")) return; await api("/api/keys/" + p.id, { method: "DELETE" }); renderKeys(await api("/api/keys"), isAdmin); } }, "Remove"));
    box.append(el("div", { class: "keyrow" }, el("div", {}, el("strong", {}, p.label), " ", status, el("small", { class: "muted" }, p.key_hint)), input, actions));
  });
}

// ------------------------------------------------------------- prompts
async function initPrompts(isAdmin) {
  const render = async () => {
    const ps = await api("/api/prompts");
    $("#prompt-count").textContent = ps.filter(p => p.active).length + " active of " + ps.length + " prompts";
    $("#prompt-list").replaceChildren(el("table", {}, el("tr", {}, ["Code", "Question", "Intent", "Active", ""].map(h => el("th", {}, h))),
      ps.map(p => el("tr", {}, el("td", {}, p.code), el("td", {}, p.text), el("td", {}, p.intent),
        el("td", {}, el("input", { type: "checkbox", checked: p.active, disabled: !isAdmin, "aria-label": "active " + p.code, onchange: async e => { try { await api("/api/prompts/" + p.id, { method: "PUT", body: { ...p, active: e.target.checked } }); render(); } catch (er) { toast(er.message); } } })),
        el("td", {}, el("button", { class: "danger", disabled: !isAdmin, onclick: async () => { if (confirm("Delete " + p.code + "?")) { await api("/api/prompts/" + p.id, { method: "DELETE" }); render(); } } }, "Delete"))))));
  };
  $("#prompt-form").addEventListener("submit", async ev => {
    ev.preventDefault();
    try { await api("/api/prompts", { method: "POST", body: { ...formData(ev.target), active: true } }); ev.target.reset(); render(); } catch (e) { toast(e.message); }
  });
  $("#csv-import").onclick = async () => {
    const file = $("#csv-file").files[0]; if (!file) return toast("Choose a CSV file");
    try { const r = await api("/api/prompts/import", { method: "POST", body: { csv: await file.text() } }); toast(`Added ${r.added}, updated ${r.updated}` + (r.errors.length ? `, ${r.errors.length} rows skipped: ` + r.errors[0] : "")); render(); } catch (e) { toast(e.message); }
  };
  if (!isAdmin) document.querySelectorAll("#prompt-form *, #csv-import").forEach(e => e.disabled = true);
  render();
}

// ------------------------------------------------------------- runs
async function initRuns(isAdmin) {
  let timer = null;
  const render = async () => {
    const runs = await api("/api/runs");
    $("#run-list").replaceChildren(runs.length ? el("table", {}, el("tr", {}, ["#", "Run", "Status", "Progress", "Trigger", ""].map(h => el("th", {}, h))),
      runs.map(r => el("tr", {}, el("td", {}, r.id), el("td", {}, r.label), el("td", {}, r.status + (r.stage && r.status === "running" ? " (" + r.stage + ")" : "")),
        el("td", {}, `${r.done_calls}/${r.planned_calls}` + (r.failed_calls ? ` · ${r.failed_calls} failed` : "")), el("td", {}, r.triggered_by),
        el("td", {}, el("button", { class: "link", onclick: () => showRun(r.id) }, "Details"))))) : el("p", { class: "muted" }, "No runs yet."));
    clearTimeout(timer);
    if (runs.some(r => r.status === "queued" || r.status === "running")) timer = setTimeout(render, 4000);
  };
  $("#start-run").disabled = !isAdmin;
  $("#start-run").onclick = async () => {
    try { const r = await api("/api/runs", { method: "POST" }); toast(`Run queued: ${r.planned_calls} AI calls`); render(); } catch (e) { toast(e.message); }
  };
  render();
}
async function showRun(id) {
  const r = await api("/api/runs/" + id); const ans = await api(`/api/runs/${id}/answers?limit=20`);
  $("#run-detail").hidden = false; $("#rd-title").textContent = `Run #${r.id} · ${r.label} · ${r.status}`;
  $("#rd-body").replaceChildren(
    r.error ? el("p", { class: "alert" }, r.error) : "",
    r.errors.length ? el("details", {}, el("summary", {}, r.errors.length + " sample errors"), el("ul", {}, r.errors.map(e => el("li", {}, e.platform + ": " + e.error)))) : "",
    el("h2", {}, "First answers"),
    ...ans.map(a => el("div", {}, el("strong", {}, `${a.platform} · try ${a.sample_no} · ${a.status}`), el("pre", { class: "answer" }, a.answer_text || a.error), el("small", { class: "muted" }, (a.citations || []).join("  ")))));
  $("#run-detail").scrollIntoView({ behavior: "smooth" });
}

document.addEventListener("DOMContentLoaded", boot);
