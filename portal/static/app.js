/* harvest — command center terminal */

const $ = (id) => document.getElementById(id);
let actionsSeries = [], errorsSeries = [], procSeries = [];
let networks = [];
let stoppingRequested = false;
let exportAllowed = false, exportBusy = false;
// HTTP-опрос при обрыве /ws (live-кадры идут каждые WS_PUSH_S=3с с бэка).
// Таблицы (история, кошельки) тяжёлые — опрашиваем в 3 раза реже.
const refreshMs = 4000;
const tablesRefreshMs = refreshMs * 3;

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
}
function metricNumber(value) {
  if (typeof value !== "number" &&
      (typeof value !== "string" || !value.trim())) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}
function fmt(n) {
  n = metricNumber(n);
  if (n === null) return "—";
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return String(Math.round(n * 100) / 100);
}

async function j(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => ({}));
  if (r.status === 401) { location.href = "/login"; throw new Error("unauth"); }
  if (!r.ok) throw new Error(body.error || "HTTP " + r.status);
  return body;
}

/* ── MOUSE GLOW ─────────────────────────────────────────────── */
const glowEl = $("mouseGlow");
document.addEventListener("mousemove", e => {
  if (glowEl) {
    glowEl.style.left = e.clientX + "px";
    glowEl.style.top = e.clientY + "px";
  }
});

/* ── NAV ────────────────────────────────────────────────────── */
function _closeSidebar() {
  const sb = $("sidebar"), burger = $("navBurger"), scrim = $("sidebarScrim");
  if (sb) sb.classList.remove("open");
  if (burger) burger.setAttribute("aria-expanded", "false");
  if (scrim) scrim.hidden = true;
}
function _openSidebar() {
  const sb = $("sidebar"), burger = $("navBurger"), scrim = $("sidebarScrim");
  if (sb) sb.classList.add("open");
  if (burger) burger.setAttribute("aria-expanded", "true");
  if (scrim) scrim.hidden = false;
}
function nav(name) {
  document.querySelectorAll(".nav-item[data-nav]").forEach(el => {
    const on = el.getAttribute("data-nav") === name;
    el.classList.toggle("active", on);
    if (el.tagName === "BUTTON") {
      if (on) el.setAttribute("aria-current", "page");
      else el.removeAttribute("aria-current");
    }
  });
  document.querySelectorAll(".section").forEach(s =>
    s.classList.toggle("active", s.id === "sec-" + name));
  _closeSidebar();
  if (name === "history") loadQaRuns();
  if (name === "scheduler") loadScheduler();
  if (name === "groups") loadGroups();
  if (name === "rpc") loadRpcHealth();
  if (name === "alerts") loadBalanceAlerts();
}
document.addEventListener("DOMContentLoaded", () => {
  const burger = $("navBurger");
  if (burger) burger.addEventListener("click", () => {
    const sb = $("sidebar");
    if (sb && sb.classList.contains("open")) _closeSidebar();
    else _openSidebar();
  });
  const scrim = $("sidebarScrim");
  if (scrim) scrim.addEventListener("click", _closeSidebar);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") _closeSidebar();
  });
  document.querySelectorAll(".nav-item[data-nav]").forEach(el => {
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        nav(el.getAttribute("data-nav"));
      }
    });
    el.addEventListener("click", () => nav(el.getAttribute("data-nav")));
  });
  window.addEventListener("offline", () => {
    const b = $("offlineBanner");
    if (b) b.hidden = false;
  });
  window.addEventListener("online", () => {
    const b = $("offlineBanner");
    if (b) b.hidden = true;
    tick();
  });
});

/* ── NETWORKS ───────────────────────────────────────────────── */
function netMeta(n) {
  return `chain ${n.chain_id} · ${esc(n.currency)}` +
    (n.faucet ? ` · <a href="${esc(n.faucet)}" target="_blank" rel="noopener">кран</a>` : "");
}

let netActionBusy = false;
function netCard(n) {
  const tag = n.running
    ? '<span class="badge badge-running">в работе</span>'
    : n.current ? '<span class="badge badge-current">текущая</span>' : "";
  const btn = n.running
    ? `<button class="btn btn-danger btn-sm" data-net-stop="${esc(n.slug)}" ${netActionBusy ? "disabled" : ""}><i class="ti ti-player-stop"></i> Стоп</button>`
    : `<button class="btn btn-primary btn-sm" data-net-start="${esc(n.slug)}" ${netActionBusy ? "disabled" : ""}><i class="ti ti-player-play"></i> Запустить</button>`;
  const acts = (n.activities || []).map(a =>
    `<li><i class="ti ti-check"></i>${esc(a)}</li>`).join("");
  return `<div class="net-card">
    <div class="net-card-header">
      <div>
        <div class="net-card-name">${esc(n.name)}</div>
        <div class="net-card-meta">${netMeta(n)}</div>
      </div>
      ${tag}
    </div>
    <div class="net-card-tagline">${esc(n.tagline || "")}</div>
    <div class="net-card-desc">${esc(n.description || "")}</div>
    <div class="net-card-rewards">
      <div class="label">Награды</div>
      ${esc(n.rewards || "—")}
    </div>
    ${acts ? `<ul class="net-card-activities">${acts}</ul>` : ""}
    <div class="net-card-footer">${btn}</div>
  </div>`;
}

async function loadNetworks() {
  try {
    const d = await j("/api/networks");
    networks = d.networks || [];
    const sel = $("netSelect");
    sel.innerHTML = networks.map(n =>
      `<option value="${n.slug}" ${n.current ? "selected" : ""}>${esc(n.name)}</option>`).join("");
    $("netCards").innerHTML = networks.map(netCard).join("");
    document.querySelectorAll("[data-net-start]").forEach(b =>
      b.onclick = () => netAction(b.dataset.netStart, "start"));
    document.querySelectorAll("[data-net-stop]").forEach(b =>
      b.onclick = () => netAction(b.dataset.netStop, "stop"));
    renderNetMeta();
  } catch (e) { if (e.message !== "unauth") toast("Сети: " + e.message); }
}

function selectedNet() { return networks.find(n => n.slug === $("netSelect").value) || null; }

function renderNetMeta() {
  const n = selectedNet();
  if (!n) return;
  $("netMeta").innerHTML = netMeta(n);
  const d = $("netDesc");
  if (d) d.innerHTML = `<span style="color:var(--text-0);font-weight:600">${esc(n.name)}</span> — ${esc(n.tagline || "")}. ${esc(n.description || "")} <span style="color:var(--text-3)">(${esc(n.rewards || "")})</span>`;
}

async function netAction(slug, action) {
  if (netActionBusy) return;
  netActionBusy = true;
  const selector = "[data-net-start], [data-net-stop]";
  document.querySelectorAll(selector).forEach(b => { b.disabled = true; });
  try {
    const result = await j(`/api/farm/network/${encodeURIComponent(slug)}/${action}`, { method: "POST" });
    if (result.ok !== true) toast(action === "stop"
      ? "Прогон этой сети уже не активен."
      : "Прогон не запущен. Проверьте состояние фермы.");
    await loadNetworks();
    await tick();
  } catch (e) { if (e.message !== "unauth") toast("Не удалось: " + e.message); }
  finally {
    netActionBusy = false;
    document.querySelectorAll(selector).forEach(b => { b.disabled = false; });
  }
}

/* ── STATE RENDER ───────────────────────────────────────────── */
function renderState(s) {
  const pool = s.pool || {};
  const actions = metricNumber(pool.actions), errors = metricNumber(pool.errors);
  const cycles = metricNumber(pool.cycles), health = metricNumber(s.health_factor);
  const total = actions !== null && errors !== null ? actions + errors : null;
  const rate = total !== null && total > 0 ? (actions / total * 100) : null;
  const healthText = health === null ? "—" : health.toFixed(2);

  $("cActions").textContent = fmt(pool.actions);
  $("sActions").textContent = "за цикл " + (actions === null || cycles === null
    ? "—" : fmt(actions / Math.max(cycles, 1)));

  $("sRate").textContent = rate === null ? "—" : rate.toFixed(1) + "%";
  $("sRateSub").textContent = rate !== null ? fmt(total) + " всего" : "—";

  $("cErrors").textContent = fmt(pool.errors);
  $("sErrors").textContent = "дроп " + fmt(pool.dropped ?? 0);

  $("cCycles").textContent = fmt(pool.cycles);
  $("sCycles").textContent = "история " + fmt((s.db || {}).cycles);

  $("cWallets").textContent = fmt(s.wallet_count);
  $("cProcessed").textContent = fmt(pool.processed);
  $("sProcessed").textContent = "из " + fmt(s.wallet_count);
  $("cWorkers").textContent = fmt(pool.dyn_workers ?? 0);
  $("sWorkers").textContent = "health " + healthText;

  const pct = rate === null ? 0 : rate;
  $("progressPct").textContent = rate === null ? "—" : pct.toFixed(1) + "%";
  $("successBar").style.width = pct + "%";

  const dot = $("dot"), st = $("statusText");
  if (!s.running) {
    stoppingRequested = false;
    dot.className = "status-dot off";
    st.textContent = "stopped";
  } else if (stoppingRequested) {
    dot.className = "status-dot pau";
    st.textContent = "stopping...";
  } else if (pool.paused) {
    dot.className = "status-dot pau";
    st.textContent = "paused";
  } else {
    dot.className = "status-dot on";
    st.textContent = "running";
  }

  $("healthText").textContent = healthText;
  $("updatedText").textContent = new Date().toLocaleTimeString("ru-RU");

  if (s.network) {
    $("netName").textContent = s.network;
    $("headerNet").textContent = s.network;
    if ($("netSelect")) $("netSelect").value = s.network;
  }
  renderPnl(s.pnl);
}

/* ── PNL ─────────────────────────────────────────────────────── */
/* Агрегаты последнего прогона: только счётчики, без адресов кошельков. */
function renderPnl(p) {
  const panel = $("pnlPanel");
  if (!panel) return;
  if (!p || typeof p !== "object") { panel.hidden = true; return; }
  panel.hidden = false;
  const ok = metricNumber(p.actions_ok);
  const fail = metricNumber(p.actions_fail);
  const total = ok !== null && fail !== null ? ok + fail : null;
  $("pnlOk").textContent = fmt(ok);
  $("pnlFail").textContent = fmt(fail);
  $("pnlRate").textContent = total ? (ok / total * 100).toFixed(1) + "%" : "—";

  const setDelta = (id, v) => {
    const n = $(id);
    if (!n) return;
    const num = metricNumber(v);
    if (num === null) { n.textContent = "—"; n.className = "metric-value"; return; }
    n.textContent = (num > 0 ? "+" : "") + num.toFixed(6);
    n.className = "metric-value " + (num > 0 ? "pos" : (num < 0 ? "neg" : ""));
  };
  setDelta("pnlFarm", p.farm_delta);
  setDelta("pnlFaucet", p.faucet_delta);

  $("pnlSample").textContent = "выборка " + fmt(p.measured || 0) + "/" + fmt(p.total_wallets || 0);
  $("pnlWindow").textContent = "окно " + fmt(p.window_actions || 0) + " действий";
  $("pnlWhen").textContent = p.created_at || "—";
  const reasons = Array.isArray(p.by_reason) ? p.by_reason : [];
  $("pnlReasons").textContent = reasons.length
    ? reasons.slice(0, 2).map(r => (r && r.reason ? r.reason : "?") + " ×" + (r && r.count || 0)).join(", ")
    : "—";
}

/* ── CHARTS ─────────────────────────────────────────────────── */
function drawCharts() {
  drawChart($("chartMain"), [actionsSeries, errorsSeries], ["#a855f7", "#ef4444"]);
  drawChart($("chartProc"), [procSeries], ["#22d3ee"]);
}

function drawChart(canvas, series, colors) {
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth * dpr;
  const h = canvas.clientHeight * dpr;
  // Display:none секции дают нулевые размеры — рисование всё равно стёрло
  // бы уже готовый кадр, поэтому пропускаем такой вызов.
  if (w < 2 || h < 2) return;
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, w, h);

  const pad = 8 * dpr;
  const plotW = w - pad * 2;
  const plotH = h - pad * 2;

  ctx.strokeStyle = "rgba(139,92,246,0.05)";
  ctx.lineWidth = dpr;
  for (let i = 1; i < 4; i++) {
    const y = pad + (i / 4) * plotH;
    ctx.beginPath();
    ctx.moveTo(pad, y);
    ctx.lineTo(w - pad, y);
    ctx.stroke();
  }

  series.forEach((data, si) => {
    if (data.length < 2) return;
    const max = Math.max(...data, 1);
    const min = Math.min(...data, 0);
    const range = max - min || 1;
    const x = i => pad + (i / (data.length - 1)) * plotW;
    const y = v => h - pad - ((v - min) / range) * plotH;
    const col = colors[si % colors.length];

    ctx.beginPath();
    ctx.moveTo(x(0), y(data[0]));
    for (let i = 1; i < data.length; i++) {
      const prev = { x: x(i - 1), y: y(data[i - 1]) };
      const cur = { x: x(i), y: y(data[i]) };
      const cpx = (prev.x + cur.x) / 2;
      ctx.bezierCurveTo(cpx, prev.y, cpx, cur.y, cur.x, cur.y);
    }
    ctx.strokeStyle = col;
    ctx.lineWidth = (si === 0 ? 2 : 1.5) * dpr;
    ctx.stroke();

    if (si === 0) {
      ctx.lineTo(x(data.length - 1), h - pad);
      ctx.lineTo(x(0), h - pad);
      ctx.closePath();
      const g = ctx.createLinearGradient(0, pad, 0, h - pad);
      g.addColorStop(0, hexA(col, 0.12));
      g.addColorStop(1, hexA(col, 0));
      ctx.fillStyle = g;
      ctx.fill();
    }

    const lastX = x(data.length - 1);
    const lastY = y(data[data.length - 1]);
    ctx.beginPath();
    ctx.arc(lastX, lastY, 3 * dpr, 0, Math.PI * 2);
    ctx.fillStyle = col;
    ctx.fill();
    ctx.beginPath();
    ctx.arc(lastX, lastY, 5 * dpr, 0, Math.PI * 2);
    ctx.strokeStyle = hexA(col, 0.25);
    ctx.lineWidth = dpr;
    ctx.stroke();
  });
}

function hexA(hex, a) {
  try {
    hex = hex.replace("#", "");
    return `rgba(${parseInt(hex.slice(0, 2), 16)},${parseInt(hex.slice(2, 4), 16)},${parseInt(hex.slice(4, 6), 16)},${a})`;
  } catch { return `rgba(168,85,247,${a})`; }
}

/* ── TABLES ─────────────────────────────────────────────────── */
let qaLoading = false, qaRuns = [];
function setQaFilters(enabled) {
  $("qaLimit").disabled = !enabled;
  $("qaScenarioFilter").disabled = !enabled;
  $("qaVerdictFilter").disabled = !enabled;
}
function renderQaRuns() {
  const scenario = $("qaScenarioFilter").value, verdict = $("qaVerdictFilter").value;
  const runs = qaRuns.filter(r => (!scenario || r.scenario === scenario) && (!verdict || r.status === verdict));
  const badges = {pass: "badge-ok", fail: "badge-warn", blocked: "", inconclusive: "badge-info"};
  $("qaFilterCount").textContent = "Показано " + runs.length + " из " + qaRuns.length;
  $("qaSummary").textContent = ["pass", "fail", "inconclusive", "blocked"].map(status =>
    status.toUpperCase() + " " + runs.filter(run => run.status === status).length).join(" · ");
  $("tQaRuns").innerHTML = runs.map(run => {
    const status = Object.hasOwn(badges, run.status) ? run.status : "unknown";
    const steps = Array.isArray(run.steps) ? run.steps : [];
    const metrics = run.scenario === "rpc-load-offline-v1" && run.metrics ?
      `<div class="qa-reason">Локально: p50 ${esc(run.metrics.p50_sample_ms ?? "—")} ms · p95 ${esc(run.metrics.p95_sample_ms ?? "—")} ms<br>Пик вызовов: ${esc(run.metrics.peak_fixture_calls ?? "—")}</div>` : "";
    const evidence = steps.map(s => `<li><b>${esc(s.step)}</b> · ${esc(s.status)} ·
      ${esc(s.reason)} · ${esc(s.duration_ms)} ms<pre>${esc(JSON.stringify(s.evidence || {}, null, 2))}</pre></li>`).join("");
    return `<tr><td><b>${esc(run.scenario || "—")}</b><br><span class="mono">${esc(run.run_id)}</span></td>
      <td><span class="badge ${badges[status] || ""}">${esc(status.toUpperCase())}</span>
        <div class="qa-reason">${esc(run.reason || "")}</div>${metrics}</td>
      <td class="num">${run.execution_mode === "synthetic" ? "Симуляция" : esc(run.expected_chain_id ?? "—")}</td>
      <td>${esc(run.started_at || "—")}<br>${esc(run.duration_ms ?? "—")} ms</td>
      <td><details><summary>Шагов: ${steps.length}</summary><ul>${evidence}</ul></details>
        <button type="button" class="btn btn-ghost btn-sm" data-qa-report="${esc(run.run_id)}">JSON</button></td></tr>`;
  }).join("") || '<tr><td colspan="5">Нет прогонов по выбранным фильтрам.</td></tr>';
}
function downloadQaReport(id) {
  const run = qaRuns.find(item => item.run_id === id);
  if (!run) return;
  const blob = new Blob([JSON.stringify(run, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(blob), a = document.createElement("a");
  a.href = url;
  a.download = /^[0-9a-f-]{36}$/.test(id) ? "qa-" + id + ".json" : "qa-report.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
async function loadQaRuns() {
  if (qaLoading) return;
  qaLoading = true;
  const hint = $("qaArchiveHint"), rows = $("tQaRuns"), button = $("btnQaRefresh");
  button.disabled = true;
  setQaFilters(false);
  hint.textContent = "Загрузка архива…";
  qaRuns = [];
  rows.textContent = "";
  $("qaSummary").textContent = "";
  $("qaFilterCount").textContent = "";
  try {
    const limit = $("qaLimit").value;
    const data = await j("/api/qa/runs?limit=" + encodeURIComponent(limit));
    if (data.enabled !== true) {
      hint.textContent = "Архив QA отключён администратором.";
      qaRuns = [];
      rows.textContent = "";
      $("qaFilterCount").textContent = "";
      return;
    }
    qaRuns = Array.isArray(data.runs) ? data.runs : [];
    setQaFilters(true);
    renderQaRuns();
    hint.textContent = qaRuns.length ? "Последние " + qaRuns.length + " сохранённых прогонов." : "Сохранённых прогонов пока нет.";
  } catch (e) {
    qaRuns = [];
    rows.textContent = "";
    $("qaFilterCount").textContent = "";
    setQaFilters(false);
    if (e.message !== "unauth") hint.textContent = "Архив недоступен. Повторите загрузку.";
  } finally {
    qaLoading = false;
    button.disabled = false;
  }
}
async function loadHistory() {
  try {
    const d = await j("/api/cycle-history");
    const rows = (d.history || []).map(c => {
      const e = c.errors || 0;
      const status = c.assessment?.status;
      const tag = status === "issues_observed"
        ? '<span class="badge badge-warn">Ошибки</span>'
        : status === "no_observed_errors"
          ? '<span class="badge badge-ok">Без наблюдаемых ошибок</span>'
          : '<span class="badge">Недостаточно данных</span>';
      return `<tr>
        <td class="mono" style="color:var(--text-3)">${esc(c.id)}</td>
        <td>${tag}</td>
        <td class="num">${fmt(c.actions_ok)}</td>
        <td class="num">${esc(e)}</td>
        <td class="num">${fmt(c.duration_s)}</td>
        <td class="num">${esc(c.wallets)}</td>
        <td class="mono" style="color:var(--text-2)">${esc(String(c.started_at || "").slice(0, 16))}</td>
      </tr>`;
    }).join("");
    $("tHistory").innerHTML = rows || '<tr><td colspan="7" style="color:var(--text-3)">циклов пока нет</td></tr>';
  } catch (e) {
    if (e.message === "unauth") return;
    $("tHistory").innerHTML = '<tr><td colspan="7" style="color:var(--text-3)">не удалось загрузить историю — <button class="btn btn-ghost btn-sm" onclick="loadHistory()">повторить</button></td></tr>';
  }
}

async function loadWallets() {
  try {
    const d = await j("/api/top-wallets");
    const rows = (d.wallets || []).map((w, i) =>
      `<tr>
        <td class="mono" style="color:var(--text-3)">${i + 1}</td>
        <td><span class="mono copyable" data-addr="${esc(w.address)}">${esc(w.address)}</span></td>
        <td class="num">${fmt(w.actions)}</td>
      </tr>`
    ).join("");
    $("tWallets").innerHTML = rows || '<tr><td colspan="3" style="color:var(--text-3)">кошельков нет — создайте кнопкой «Создать» ниже (до 50 за раз — защита HTTP/RPC)</td></tr>';
    document.querySelectorAll(".copyable").forEach(el =>
      el.addEventListener("click", () => {
        const addr = el.getAttribute("data-addr") || "";
        if (navigator.clipboard?.writeText) {
          navigator.clipboard.writeText(addr).then(() => toast("Адрес скопирован"), () => toast("Не скопировалось"));
        } else {
          try {
            const ta = document.createElement("textarea");
            ta.value = addr;
            document.body.appendChild(ta);
            ta.select();
            document.execCommand("copy");
            ta.remove();
            toast("Адрес скопирован");
          } catch { toast("Не скопировалось"); }
        }
      }));
  } catch (e) {
    if (e.message === "unauth") return;
    $("tWallets").innerHTML = '<tr><td colspan="3" style="color:var(--text-3)">не удалось загрузить — <button class="btn btn-ghost btn-sm" onclick="loadWallets()">повторить</button></td></tr>';
  }
}

/* ── TICK ───────────────────────────────────────────────────── */
async function loadMetrics() {
  try {
    const d = await j("/api/metrics?limit=60");
    const metrics = d.metrics || [];
    actionsSeries = metrics.map(m => m.actions);
    errorsSeries = metrics.map(m => m.errors);
    procSeries = metrics.map(m => m.processed);
    drawCharts();
    $("chartLegend1").textContent = "окно " + actionsSeries.length;
    $("chartLegend2").textContent = "окно " + procSeries.length;
  } catch (e) {
    if (e.message === "unauth") return;
    // Графики оставляем как есть — не затираем stale молча, легенда честно пуста.
    $("chartLegend1").textContent = "нет данных";
    $("chartLegend2").textContent = "нет данных";
  }
}

function pushSample(pool) {
  const values = [pool.actions, pool.errors, pool.processed].map(metricNumber);
  if (values.some(v => v === null)) return;
  actionsSeries.push(values[0]);
  errorsSeries.push(values[1]);
  procSeries.push(values[2]);
  if (actionsSeries.length > 60) {
    actionsSeries.shift(); errorsSeries.shift(); procSeries.shift();
  }
  drawCharts();
  $("chartLegend1").textContent = "окно " + actionsSeries.length;
  $("chartLegend2").textContent = "окно " + procSeries.length;
}

async function refreshTables() {
  await loadHistory();
  await loadWallets();
}

async function tick() {
  try {
    const s = await j("/api/stats");
    renderState(s);
    pushSample(s.pool || {});
    await refreshTables();
  } catch (e) { if (e.message !== "unauth") toast("Ошибка: " + e.message); }
}

/* ── LIVE FEED ──────────────────────────────────────────────── */
/* /ws сам пушит статус каждые 3 сек. Таблиц (история, кошельки) в этих
   кадрах нет — их опрашиваем своим таймером. При обрыве сокета возвращаемся
   на полный HTTP-опрос и переподключаемся с экспоненциальным шагом. */
let ws = null;
let pollTimer = 0;
let wsBackoff = 1000;

function setFeed(mode, detail) {
  const dot = $("feedDot"), txt = $("feedText");
  if (!dot || !txt) return;
  const live = mode === "live";
  const retry = mode === "retry";
  dot.className = "feed-dot " + (live ? "on" : retry ? "warn" : "off");
  txt.textContent = live ? "live" : retry ? "retry" : "poll";
  txt.title = live ? "Обновления по WebSocket"
    : retry ? ("Переподключение…" + (detail ? " " + detail : ""))
    : "Обновления HTTP-опросом";
  const banner = $("offlineBanner");
  if (banner && !live) {
    // Полный офлайн показывает баннер; retry — только точку, без спама.
    banner.hidden = !navigator.onLine ? false : true;
    if (!navigator.onLine) {
      const r = $("offlineRetry");
      if (r) r.textContent = detail || "…";
    }
  } else if (banner && live) {
    banner.hidden = true;
  }
}

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(tick, refreshMs);
  setFeed("poll");
}

function stopPolling() {
  if (!pollTimer) return;
  clearInterval(pollTimer);
  pollTimer = 0;
}

async function connectLive() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  // Короткий тикет в query (60с): долгоживущая сессия живёт только в cookie
  // и никогда не оседает в логах через URL.
  let url = proto + "//" + location.host + "/ws";
  try {
    const r = await fetch("/api/ws/token", { method: "POST", credentials: "same-origin" });
    if (r.ok) {
      const b = await r.json().catch(() => ({}));
      if (b.token) url += "?token=" + encodeURIComponent(b.token);
    }
  } catch { /* cookie-auth fallback */ }
  try {
    ws = new WebSocket(url);
  } catch {
    startPolling();
    return;
  }
  ws.onopen = () => { wsBackoff = 1000; stopPolling(); setFeed("live"); };
  ws.onmessage = ev => {
    let m;
    try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === "status") { renderState(m); pushSample(m.pool || {}); }
    if (m.type === "farm" || m.type === "network") { loadNetworks(); refreshTables(); }
  };
  ws.onerror = () => { if (ws) ws.close(); };
  ws.onclose = () => {
    ws = null;
    startPolling();
    setFeed("retry", Math.round(wsBackoff / 1000) + "с");
    setTimeout(connectLive, wsBackoff);
    wsBackoff = Math.min(wsBackoff * 2, 30000);
  };
}

/* ── TOAST ──────────────────────────────────────────────────── */
function toast(msg) {
  const t = document.createElement("div");
  t.className = "toast";
  t.textContent = msg;
  t.setAttribute("role", "status");
  t.setAttribute("aria-live", "polite");
  Object.assign(t.style, {
    position: "fixed", bottom: "16px", left: "50%", transform: "translateX(-50%)",
    zIndex: "9999"
  });
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3500);
}

/* ── EXPORT ─────────────────────────────────────────────────── */
function updateExportControls(allowed) {
  exportAllowed = allowed === true;
  for (const id of ["btnExportCsv", "btnExportJson"]) {
    $(id).disabled = !exportAllowed || exportBusy;
  }
  $("exportHint").textContent = exportAllowed
    ? "CSV/JSON содержат секреты тестовых кошельков. Для каждого скачивания требуется пароль портала."
    : "Экспорт ключей недоступен: требуется разрешение администратора, отдельный пароль портала и защищённое соединение.";
}
async function exportWallets(fmt) {
  if (!exportAllowed || exportBusy) return;
  exportBusy = true;
  updateExportControls(exportAllowed);
  // Только POST: GET-экспорт убран с сервера — top-level навигация
  // несла бы SameSite=Lax куку (drive-by download ключей).
  try {
    const confirmation = await uiDialog({ title: "Экспорт ключей",
      text: "Файл содержит приватные ключи тестовых кошельков. Храните его локально.",
      input: {label: "Пароль портала", type: "password"}, okText: "Скачать" });
    if (!confirmation.ok || !confirmation.value) return;
    const body = JSON.stringify({format: fmt, password: confirmation.value});
    confirmation.value = "";
    const r = await fetch("/api/wallets/export", {
      method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body,
    });
    if (!r.ok) {
      if (r.status === 401) { location.href = "/login"; return; }
      const body = await r.json().catch(() => ({}));
      if (r.status === 403 && body.code !== "reauth_failed") updateExportControls(false);
      throw new Error(body.error || ("HTTP " + r.status));
    }
    if (!/^attachment(?:;|$)/i.test(r.headers.get("Content-Disposition") || "")) {
      throw new Error("Сервер не вернул файл");
    }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fmt === "json" ? "wallets.json" : "wallets.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) {
    toast("Экспорт: " + e.message);
  } finally {
    exportBusy = false;
    updateExportControls(exportAllowed);
  }
}

async function createWallets() {
  const input = $("inWalletCount");
  const n = Math.max(1, Math.min(50, parseInt((input && input.value) || "3", 10) || 3));
  try {
    const d = await j("/api/wallets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ count: n }),
    });
    toast(`Создано кошельков: ${d.created}`);
    await loadWallets();
    await tick();
  } catch (e) { if (e.message !== "unauth") toast("Не удалось создать: " + e.message); }
}

/* ── SCHEDULER ──────────────────────────────────────────────── */
function _schedInterval(t) {
  if (t.run_at_time) return "в " + t.run_at_time;
  const h = Number(t.interval_hours || 0), m = Number(t.interval_minutes || 0);
  if (h || m) return "каждые " + (h ? h + "ч " : "") + (m ? m + "мин" : "").trim();
  return "—";
}
async function loadScheduler() {
  try {
    const d = await j("/api/scheduler");
    const tasks = d.tasks || [];
    const rows = tasks.map(t => {
      const tid = t.task_id || t.id || "";
      const status = t.enabled
        ? '<span class="badge badge-ok">активна</span>'
        : '<span class="badge badge-warn">выкл</span>';
      return `<tr>
        <td class="mono" style="color:var(--text-3)">${esc(String(tid))}</td>
        <td>${esc(t.name || "")}</td>
        <td class="mono">${esc(_schedInterval(t))}</td>
        <td class="num">${esc(t.cycles ?? "")}</td>
        <td class="mono" style="color:var(--text-2)">${esc(t.last_run || "—")}</td>
        <td class="mono" style="color:var(--text-2)">${esc(t.next_run || "—")}</td>
        <td>${status}</td>
        <td><button class="btn btn-ghost btn-sm" data-sched-del="${esc(String(tid))}"><i class="ti ti-trash"></i></button></td>
      </tr>`;
    }).join("");
    $("tScheduler").innerHTML = rows || '<tr><td colspan="8" style="color:var(--text-3)">задач нет</td></tr>';
    document.querySelectorAll("[data-sched-del]").forEach(b => {
      b.addEventListener("click", () => deleteSchedulerTask(b.getAttribute("data-sched-del")));
    });
  } catch (e) { if (e.message !== "unauth") toast("Планировщик: " + e.message); }
}

/* ── MODAL DIALOG (замена нативных prompt/confirm) ──
   prompt/confirm блокируют вкладку, без лейблов и RU/SR-доступности.
   Диалог: labelled input, Esc/scrim = отмена, Enter = OK, фокус-трап,
   фокус возвращается вызывавшему элементу. */
let _modalWired = false, _modalResolve = null, _modalOpener = null;
function _modalWire() {
  if (_modalWired) return;
  _modalWired = true;
  $("uiModalOk").addEventListener("click", () => _modalClose(true));
  $("uiModalCancel").addEventListener("click", () => _modalClose(false));
  $("uiModal").addEventListener("mousedown", e => { if (e.target.id === "uiModal") _modalClose(false); });
  document.addEventListener("keydown", e => {
    if ($("uiModal").hidden || !_modalResolve) return;
    if (e.key === "Escape") { e.preventDefault(); _modalClose(false); return; }
    if (e.key !== "Tab") return;
    const f = [...$("uiModal").querySelectorAll("button,input")].filter(el => !el.hidden && !el.disabled);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  $("uiModalInput").addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); _modalClose(true); }
  });
}
function _modalClose(ok) {
  const input = $("uiModalInput");
  const res = { ok, value: input && !input.hidden ? input.value : "" };
  input.value = "";
  input.type = "text";
  input.autocomplete = "off";
  const done = _modalResolve;
  _modalResolve = null;
  $("uiModal").hidden = true;
  if (_modalOpener && document.contains(_modalOpener)) _modalOpener.focus();
  _modalOpener = null;
  if (done) done(res);
}
function uiDialog({ title, text = "", input = null, okText = "OK" }) {
  _modalWire();
  if (_modalResolve) _modalClose(false);
  _modalOpener = document.activeElement;
  $("uiModalTitle").textContent = title;
  const tx = $("uiModalText");
  tx.hidden = !text;
  tx.textContent = text;
  const fw = $("uiModalField"), inp = $("uiModalInput");
  if (input) {
    fw.hidden = false;
    inp.hidden = false;
    $("uiModalLabel").textContent = input.label || "";
    inp.type = input.type === "password" ? "password" : "text";
    inp.autocomplete = input.type === "password" ? "current-password" : "off";
    inp.value = input.value || "";
    inp.placeholder = input.placeholder || "";
  } else {
    fw.hidden = true;
    inp.hidden = true;
    inp.value = "";
  }
  const err = $("uiModalErr");
  err.hidden = true;
  err.textContent = "";
  $("uiModalOk").textContent = okText;
  $("uiModal").hidden = false;
  (input ? inp : $("uiModalOk")).focus();
  return new Promise(resolve => { _modalResolve = resolve; });
}
async function uiPrompt(title, label, def = "", placeholder = "") {
  const r = await uiDialog({ title, input: { label, value: def, placeholder } });
  return r.ok ? r.value : null;
}
async function uiConfirm(title, text, okText = "Удалить") {
  const r = await uiDialog({ title, text, okText });
  return r.ok;
}

async function addSchedulerTask() {
  const name = await uiPrompt("Новая задача", "Имя задачи:");
  if (name === null || !name.trim()) return;
  const hoursRaw = await uiPrompt("Новая задача", "Каждые N часов (0 — по времени суток):", "6");
  if (hoursRaw === null) return;
  const hours = parseFloat(hoursRaw);
  if (isNaN(hours) || hours < 0 || hours > 720) { toast("Часы: 0..720"); return; }
  let runAt = null;
  if (!hours) {
    runAt = await uiPrompt("Новая задача", "Время суток HH:MM:", "09:00", "09:00");
    if (runAt === null || !runAt || !/^\d{1,2}:\d{2}$/.test(runAt.trim())) { toast("Формат HH:MM"); return; }
    runAt = runAt.trim();
  }
  const cyclesRaw = await uiPrompt("Новая задача", "Количество циклов:", "10");
  if (cyclesRaw === null) return;
  const cycles = parseInt(cyclesRaw, 10);
  if (!cycles || isNaN(cycles) || cycles < 1 || cycles > 1000) { toast("Циклы: 1..1000"); return; }
  const task_id = "task-" + Date.now().toString(36);
  try {
    await j("/api/scheduler/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id, name, interval_hours: hours, run_at_time: runAt, cycles, enabled: true })
    });
    toast("Задача добавлена");
    await loadScheduler();
  } catch (e) { toast("Ошибка: " + e.message); }
}

async function deleteSchedulerTask(id) {
  if (!id) return;
  if (!await uiConfirm("Удаление задачи", "Удалить задачу?", "Удалить")) return;
  try {
    await j(`/api/scheduler/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Задача удалена");
    await loadScheduler();
  } catch (e) { toast("Ошибка: " + e.message); }
}

async function startScheduler() {
  try {
    await j("/api/scheduler/start", { method: "POST" });
    toast("Планировщик запущен");
  } catch (e) { toast("Ошибка: " + e.message); }
}

async function stopScheduler() {
  try {
    await j("/api/scheduler/stop", { method: "POST" });
    toast("Планировщик остановлен");
  } catch (e) { toast("Ошибка: " + e.message); }
}

/* ── GROUPS ─────────────────────────────────────────────────── */
function _safeColor(c) {
  return /^#[0-9a-fA-F]{6}$/.test(String(c || "")) ? String(c) : "#a855f7";
}
async function loadGroups() {
  try {
    const d = await j("/api/groups");
    const groups = d.groups || [];
    const rows = groups.map(g => {
      const color = _safeColor(g.color);
      return `<tr>
        <td><span style="display:inline-block;width:16px;height:16px;background:${color};border-radius:4px"></span></td>
        <td>${esc(g.name)}</td>
        <td class="num">${esc(g.wallet_count || 0)}</td>
        <td class="mono" style="color:var(--text-2)">${esc(String(g.created_at || "").slice(0, 10))}</td>
        <td><button class="btn btn-ghost btn-sm" data-group-del="${esc(String(g.id))}"><i class="ti ti-trash"></i></button></td>
      </tr>`;
    }).join("");
    $("tGroups").innerHTML = rows || '<tr><td colspan="5" style="color:var(--text-3)">групп нет</td></tr>';
    document.querySelectorAll("[data-group-del]").forEach(b => {
      b.addEventListener("click", () => deleteGroup(b.getAttribute("data-group-del")));
    });
  } catch (e) { if (e.message !== "unauth") toast("Группы: " + e.message); }
}

async function addGroup() {
  const name = await uiPrompt("Новая группа", "Имя группы:");
  if (name === null || !name.trim()) return;
  const color = await uiPrompt("Новая группа", "Цвет (hex, например #a855f7):", "#a855f7", "#a855f7");
  if (color === null) return;
  if (!/^#[0-9a-fA-F]{6}$/.test(color.trim())) { toast("Цвет: #rrggbb"); return; }
  try {
    await j("/api/groups", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, color: color.trim() })
    });
    toast("Группа создана");
    await loadGroups();
  } catch (e) { toast("Ошибка: " + e.message); }
}

async function deleteGroup(id) {
  if (!await uiConfirm("Удаление группы", "Удалить группу?", "Удалить")) return;
  try {
    await j(`/api/groups/${encodeURIComponent(id)}`, { method: "DELETE" });
    toast("Группа удалена");
    await loadGroups();
  } catch (e) { toast("Ошибка: " + e.message); }
}

/* ── RPC HEALTH ─────────────────────────────────────────────── */
async function loadRpcHealth() {
  try {
    const d = await j("/api/rpc-health");
    const box = $("rpcHealth");
    if (d.error) {
      box.innerHTML = `<div style="color:var(--red)">Ошибка: ${esc(d.error)}</div>`;
      return;
    }
    // /api/rpc-health отдаёт nodes списком нод, active — строкой с URL,
    // а latency/avg_ms могут быть null, когда замеров ещё нет.
    const nodes = Array.isArray(d.nodes) ? d.nodes : [];
    const live = nodes.filter(n => !n.dead);
    const avg = typeof d.avg_ms === "number" ? d.avg_ms : (live.length
      ? live.reduce((s, n) => s + (Number(n.latency_ms) || 0), 0) / live.length : null);
    const lat = typeof d.latency === "number" ? d.latency : avg;
    const activeUrl = typeof d.active === "string" ? d.active : null;
    const cb = String(d.cb_state || "—");
    const cbBadge = cb === "CLOSED" ? "badge-ok" : cb === "OPEN" ? "badge-err" : "badge-warn";

    const nodeRows = nodes.length ? nodes.map(n => {
      const isActive = activeUrl && n.url === activeUrl;
      const dead = !!n.dead;
      const badge = dead
        ? '<span class="badge badge-err">offline</span>'
        : (n.errors || 0) > 0
          ? `<span class="badge badge-warn">деградация</span>`
          : '<span class="badge badge-ok">живая</span>';
      return `<tr${isActive ? ' class="row-active"' : ""}>
        <td class="mono">${esc(n.url)}${isActive ? ' <span class="badge badge-info">active</span>' : ""}</td>
        <td class="num">${n.latency_ms == null ? "—" : Math.round(n.latency_ms)}</td>
        <td class="num">${n.score == null ? "—" : Math.round(n.score)}</td>
        <td class="num">${esc(n.errors || 0)}</td>
        <td>${badge}</td>
      </tr>`;
    }).join("") : '<tr><td colspan="5" style="color:var(--text-3)">нод нет</td></tr>';

    box.innerHTML = `
      <div class="rpc-active">
        <span class="status-dot ${activeUrl ? "on" : "off"}"></span>
        <span class="rpc-active-label">Активная нода</span>
        <span class="mono">${esc(activeUrl || "нет активной")}</span>
      </div>
      <div class="metrics-grid">
        <div class="metric-card">
          <div class="metric-label">Задержка</div>
          <div class="metric-value">${lat == null ? "—" : Math.round(lat)}</div>
          <div class="metric-sub">${lat == null ? "нет замеров" : "мс"}</div>
        </div>
        <div class="metric-card">
          <div class="metric-label">Ошибки</div>
          <div class="metric-value">${fmt(d.errors || 0)}</div>
          <div class="metric-sub">${fmt(d.calls || 0)} вызовов</div>
        </div>
        <div class="metric-card">
          <div class="metric-label">Circuit breaker</div>
          <div class="metric-value"><span class="badge ${cbBadge}">${esc(cb)}</span></div>
          <div class="metric-sub">${fmt(d.cb_failures || 0)} сбоев подряд</div>
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th scope="col">Нода</th><th scope="col">Задержка, мс</th><th scope="col">Скор</th><th scope="col">Ошибки</th><th scope="col">Статус</th></tr></thead>
        <tbody>${nodeRows}</tbody>
      </table></div>
      <div class="rpc-meta">
        <span>chain <b class="mono">${esc(d.chain_id ?? "—")}</b></span>
        <span>RPC/мин <b class="mono">${d.rpc_rate != null ? Number(d.rpc_rate).toFixed(2) : "—"}</b></span>
        <span>живых нод <b class="mono">${live.length}/${nodes.length}</b></span>
      </div>
      <div class="panel-header" style="margin-top:14px">
        <span class="panel-title">Кран</span>
        <div style="display:flex;gap:6px">
          <button class="btn btn-ghost btn-sm" id="btnFaucetProbe"><i class="ti ti-refresh"></i> Проверить</button>
          <button class="btn btn-primary btn-sm" id="btnFaucetDrip"><i class="ti ti-droplet"></i> Пополнить</button>
        </div>
      </div>
      <div id="faucetBox"><div style="color:var(--text-3)">нажми «Проверить» — проба без траты квоты; «Пополнить» доливает все кошельки фоном</div></div>`;
    const fp = $("btnFaucetProbe");
    if (fp) fp.onclick = loadFaucet;
    const fd = $("btnFaucetDrip");
    if (fd) fd.onclick = dripFaucet;
  } catch (e) { if (e.message !== "unauth") toast("RPC: " + e.message); }
}

async function dripFaucet() {
  if (!await uiConfirm("Долив с крана", "Долить все кошельки с крана? Квота крана тратится по-настоящему.", "Долить")) return;
  try {
    const r = await j("/api/faucet/drip", { method: "POST" });
    toast(r.started ? "Долив запущен фоном" : "Долив уже идёт");
    await loadFaucet();
  } catch (e) { toast("Долив: " + e.message); }
}

async function loadFaucet() {
  const box = $("faucetBox");
  if (box) box.innerHTML = '<div style="color:var(--text-3)">проба…</div>';
  try {
    const d = await j("/api/faucet");
    const rows = (d.strategies || []).map(p => {
      const ok = !!p.alive;
      return `<tr>
        <td class="mono">${esc(p.type || "?")}</td>
        <td>${ok ? '<span class="badge badge-ok">жив</span>' : '<span class="badge badge-err">мёртв</span>'}</td>
        <td style="color:var(--text-2)">${esc(String(p.reason || "").slice(0, 160))}</td>
      </tr>`;
    }).join("");
    const drip = d.drip || {};
    const dripLine = drip.running
      ? `<div style="color:var(--text-2)">долив идёт… начат ${esc(drip.at || "—")}</div>`
      : (drip.at
        ? `<div style="color:var(--text-2)">последний долив ${esc(drip.at)}: ok ${esc(drip.funded ?? 0)}, fail ${esc(drip.failed ?? 0)}${drip.error ? " (" + esc(drip.error) + ")" : ""}</div>`
        : "");
    if (box) box.innerHTML = `<div class="table-wrap"><table>
        <thead><tr><th scope="col">Стратегия</th><th scope="col">Статус</th><th scope="col">Причина</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="3" style="color:var(--text-3)">стратегий нет</td></tr>'}</tbody>
      </table></div>${dripLine}`;
    const fp = $("btnFaucetProbe");
    if (fp) fp.onclick = loadFaucet;
    const fd = $("btnFaucetDrip");
    if (fd) fd.onclick = dripFaucet;
  } catch (e) {
    if (e.message === "unauth") return;
    if (box) box.innerHTML = `<div style="color:var(--red)">Не удалось проверить: ${esc(e.message)}</div>`;
  }
}

/* ── BALANCE ALERTS ─────────────────────────────────────────── */
async function loadBalanceAlerts() {
  try {
    const d = await j("/api/balance-alerts");
    $("chkBalanceAlerts").checked = d.enabled || false;
    $("inpBalanceThreshold").value = d.threshold || 0.001;
  } catch (e) { if (e.message !== "unauth") toast("Алерты: " + e.message); }
}

async function saveBalanceAlerts() {
  const enabled = $("chkBalanceAlerts").checked;
  const threshold = parseFloat($("inpBalanceThreshold").value);
  if (isNaN(threshold) || threshold < 0) {
    toast("Неверный порог");
    return;
  }
  try {
    await j("/api/balance-alerts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled, threshold })
    });
    toast("Настройки сохранены");
  } catch (e) { toast("Ошибка: " + e.message); }
}

/* ── INIT ───────────────────────────────────────────────────── */
async function init() {
  const me = await j("/api/me");
  if ($("who")) $("who").textContent = me.name || "—";
  updateExportControls(me.secret_export);

  const tg = window.Telegram?.WebApp;
  if (tg) { tg.ready(); tg.expand(); }

  // Навигация уже связана в DOMContentLoaded (клик + клавиатура + бургер).

  // Canvas'ы размерами в device pixels: без перерисовки после resize линии
  // растягиваются. Дебаунс, чтобы не рисовать на каждый пиксель перетаскивания.
  let resizeTimer = 0;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(drawCharts, 150);
  });

  $("navLogout").onclick = () => j("/api/logout", { method: "POST" }).then(() => location.href = "/login");
  $("btnNetStart").onclick = () => { const n = selectedNet(); if (n) netAction(n.slug, "start"); };
  $("btnNetStop").onclick = () => { const n = selectedNet(); if (n) netAction(n.slug, "stop"); };
  $("netSelect").onchange = renderNetMeta;
  $("btnExportCsv").onclick = () => exportWallets("csv");
  $("btnExportJson").onclick = () => exportWallets("json");
  if ($("btnWalletCreate")) $("btnWalletCreate").onclick = createWallets;

  if ($("btnSchedStart")) $("btnSchedStart").onclick = startScheduler;
  if ($("btnSchedStop")) $("btnSchedStop").onclick = stopScheduler;
  if ($("btnSchedAdd")) $("btnSchedAdd").onclick = addSchedulerTask;

  if ($("btnGroupAdd")) $("btnGroupAdd").onclick = addGroup;

  if ($("btnQaRefresh")) $("btnQaRefresh").onclick = loadQaRuns;
  $("qaLimit").onchange = loadQaRuns;
  $("tQaRuns").onclick = event => {
    const button = event.target.closest("[data-qa-report]");
    if (button) downloadQaReport(button.dataset.qaReport);
  };
  $("qaScenarioFilter").onchange = renderQaRuns;
  $("qaVerdictFilter").onchange = renderQaRuns;
  if ($("btnRpcRefresh")) $("btnRpcRefresh").onclick = loadRpcHealth;

  if ($("btnSaveAlerts")) $("btnSaveAlerts").onclick = saveBalanceAlerts;

  try {
    const links = await j("/api/links");
    $("linksTitle").textContent = links.title || "Ссылки";
    const list = $("links");
    const items = links.items || [];
    if (!items.length) {
      list.innerHTML = '<span style="color:var(--text-3)">Ссылки появятся позже</span>';
    } else {
      list.innerHTML = items
        .filter(l => /^https?:\/\//i.test(String(l.url || "")))
        .map(l => `<a class="link-item" href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label || l.url)}</a>`)
        .join("");
    }
  } catch {}

  await loadNetworks();
  await loadMetrics();
  await tick();
  connectLive();
  setInterval(refreshTables, tablesRefreshMs);
}

init().catch(e => console.error(e));
