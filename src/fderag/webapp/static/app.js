"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const CFG = JSON.parse($("#bootstrap").textContent);
const HKEY = "fi_history_v1";

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
const num = (n) => (n == null ? "—" : Number(n).toLocaleString());

// ============================================================ state
let currentExplanation = null;   // for hovercards / actions
let inFlight = false;            // guard against double-submit
let timers = [];
function clearTimers() { timers.forEach(clearTimeout); timers = []; }

// ============================================================ history
function loadHistory() {
  try { return JSON.parse(localStorage.getItem(HKEY) || "[]"); } catch { return []; }
}
function saveHistory(items) {
  // Trim to fit localStorage; drop oldest on quota errors.
  let list = items.slice(0, 25);
  while (list.length) {
    try { localStorage.setItem(HKEY, JSON.stringify(list)); return; }
    catch { list = list.slice(0, list.length - 1); }
  }
}
function addHistory(entry) {
  const list = loadHistory().filter((h) => h.id !== entry.id);
  list.unshift(entry);
  saveHistory(list);
  renderHistory(entry.id);
}
function renderHistory(activeId) {
  const list = loadHistory();
  const ul = $("#history");
  $("#historyEmpty").style.display = list.length ? "none" : "block";
  ul.innerHTML = list.map((h) => `
    <li data-id="${h.id}" class="${h.id === activeId ? "active" : ""}" title="${esc(h.q)}">
      ${esc(h.q.length > 52 ? h.q.slice(0, 50) + "…" : h.q)}
      <span class="h-time">${h.label || ""}</span>
    </li>`).join("");
  $$("#history li").forEach((li) =>
    li.addEventListener("click", () => restore(li.dataset.id)));
}
function restore(id) {
  const entry = loadHistory().find((h) => h.id === id);
  if (!entry) return;
  switchView("ask");
  renderResult(entry.data, entry.q, id);
  renderHistory(id);
  closeSidebar();
}

// ============================================================ ask flow
function setStep(name, cls) {
  const li = $(`.steps li[data-step="${name}"]`);
  if (li) li.className = cls || "";
}
function advanceLoading() {
  timers.push(setTimeout(() => { setStep("retrieve", "done"); setStep("read", "active"); }, 2800));
  timers.push(setTimeout(() => { setStep("read", "done"); setStep("write", "active"); }, 8000));
}

async function ask(question, budget) {
  question = (question || "").trim();
  if (!question) { $("#q").focus(); return; }
  if (inFlight) return;   // one question at a time — no double-submit
  inFlight = true;
  budget = budget || parseInt($("#budget").value, 10);

  show("loading");
  $("#ask").disabled = true;
  $("#loadQuestion").textContent = question;
  clearTimers();
  ["plan", "retrieve", "read", "write"].forEach((s) => setStep(s, ""));
  setStep("plan", "active");
  $("#planDetail").textContent = "";

  const modelSel = $("#answerModel");
  const model = modelSel && !modelSel.disabled ? modelSel.value : null;
  const body = JSON.stringify({ question, total_chunks: budget, model });
  const opts = { method: "POST", headers: { "Content-Type": "application/json" }, body };

  // Plan preview (fast, deterministic) runs alongside the answer call.
  fetch("/api/plan", opts).then((r) => r.ok ? r.json() : null).then((d) => {
    if (!d || !$("#loading").offsetParent) return;
    setStep("plan", "done");
    $("#planDetail").textContent = planSummary(d.plan);
    setStep("retrieve", "active");
    advanceLoading();
  }).catch(() => {});

  try {
    const resp = await fetch("/api/answer/stream", opts);
    if (resp.status === 401) { location = "/login"; return; }
    if (!resp.ok) {
      const e = await resp.json().catch(() => ({ detail: resp.statusText }));
      throw new Error(e.detail || "Request failed");
    }
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "", acc = "", started = false, done = null;
    while (true) {
      const { value, done: fin } = await reader.read();
      if (fin) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2);
        if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5).trim());
        if (ev.t === "d") {
          if (!started) { started = true; beginStreaming(question); }
          acc += ev.x; updateStreaming(acc);
        } else if (ev.t === "done") {
          done = ev;
        } else if (ev.t === "error") {
          throw new Error(ev.detail || "stream error");
        }
      }
    }
    if (!done) throw new Error("The answer stream ended unexpectedly.");
    const id = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now() + Math.random()));
    const label = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    renderResult(done, question, id);
    addHistory({ id, q: question, label, data: done });
  } catch (e) {
    clearTimers();
    show("error");
    $("#errbox").innerHTML = `<b>Couldn't answer that.</b>${esc(e.message)}`;
  } finally {
    $("#ask").disabled = false;
    inFlight = false;
  }
}

// The moment the first token arrives, drop the loading steps and show the
// answer building live in the result view.
function beginStreaming(question) {
  clearTimers();
  currentExplanation = null;
  $("#resultQ").textContent = question;
  $("#answerAlert").hidden = true; $("#answerAlert").innerHTML = "";
  $("#trustbar").innerHTML = `<span class="tchip streaming">◍ writing…</span>`;
  const body = $("#answerBody");
  body.className = "answer-body streaming";
  body.textContent = "";
  $(".inspector").style.display = "none";
  show("result");
  $(".main-scroll").scrollTop = 0;
}
function updateStreaming(text) {
  const body = $("#answerBody");
  body.textContent = text;
}

function planSummary(p) {
  const who = p.tickers && p.tickers.length ? p.tickers.join(", ") : "whole corpus";
  const yrs = p.years && p.years.length ? ` · FY ${p.years.join(", ")}` : "";
  const intent = p.topics && p.topics.length ? ` · ${p.topics[0]}` : "";
  return `${who}${yrs}${intent}`;
}

// ============================================================ views
function show(which) {
  $("#welcome").hidden = which !== "welcome";
  $("#loading").hidden = which !== "loading";
  $("#result").hidden = which !== "result";
  $("#errbox").hidden = which !== "error";
}

function renderResult(data, question, id) {
  const x = data.explanation;
  currentExplanation = x;
  window._answerMd = data.answer_markdown;

  $("#answerBody").className = "answer-body";   // drop the streaming state
  $(".inspector").style.display = "";
  $("#resultQ").textContent = question;
  renderTrust(x);
  renderAlert(x);
  renderAnswer(data.answer_html);
  renderTrace(x.pipeline_trace);
  renderPlan(x.plan);
  renderCoverage(x.coverage);
  renderSources(x.sources);
  renderAudit(x.citation_audit, x.single_call, x.coverage, x.plan);
  renderCall(x.single_call, x.prompt);
  $("#srcCount").textContent = x.sources.length ? `${x.sources.length}` : "";

  selectTab("audit");
  show("result");
  $(".main-scroll").scrollTop = 0;
}

function renderTrust(x) {
  const a = x.citation_audit, c = x.single_call;
  const t = x.timings_s || {};
  const chips = [
    `<span class="tchip good">✓ <b>${c.api_calls}</b> LLM call</span>`,
    a.all_citations_valid
      ? `<span class="tchip good">✓ <b>${a.distinct_sources_cited}/${a.n_sources_available}</b> citations verified</span>`
      : `<span class="tchip bad">✗ ${a.invalid_citations.length} invalid citation(s)</span>`,
    `<span class="tchip"><b>${x.prompt.n_excerpts}</b> excerpts</span>`,
    `<span class="tchip"><b>${num(c.output_tokens)}</b> tokens out</span>`,
    t.total != null ? `<span class="tchip"><b>${t.total}</b>s</span>` : "",
  ];
  $("#trustbar").innerHTML = chips.join("");
}

// Top-of-answer alert: surface, before the reader trusts the prose, any signal
// that the answer could be incomplete or unverifiable. All of this is computed
// from the same per-answer evaluation shown in the Evaluation tab.
function renderAlert(x) {
  const el = $("#answerAlert");
  const a = x.citation_audit, c = x.single_call, cov = x.coverage || {}, plan = x.plan || {};
  const warns = [];  // { level: "serious" | "warn", text }

  const planned = (plan.tickers || []).map((t) => (t || "").toUpperCase());
  const present = new Set((cov.companies || []).map((cc) => (cc.ticker || "").toUpperCase()));
  const missing = planned.filter((t) => !present.has(t));
  if (missing.length) warns.push({ level: "serious",
    text: `No filing excerpts for ${missing.join(", ")} reached the context — the answer isn't grounded for ${missing.length > 1 ? "those companies" : "that company"}. Treat any claim about ${missing.length > 1 ? "them" : "it"} with caution.` });
  if (!a.all_citations_valid) warns.push({ level: "serious",
    text: `${a.invalid_citations.length} citation${a.invalid_citations.length > 1 ? "s" : ""} (${a.invalid_citations.join(", ")}) don't resolve to a real excerpt — those specific claims are unverifiable.` });
  if (c.truncated) warns.push({ level: "serious",
    text: `The answer was cut off before it finished (hit the output limit) — the ending may be incomplete.` });

  const thin = (cov.companies || []).filter((cc) => cc.thin).map((cc) => cc.ticker);
  if (thin.length) warns.push({ level: "warn",
    text: `Evidence is thin for ${thin.join(", ")} versus the others — that side of the comparison rests on fewer excerpts.` });
  if (a.n_citations === 0 && !missing.length) warns.push({ level: "warn",
    text: `This answer cites no filing excerpts. If it isn't declining an out-of-scope question, verify it independently before relying on it.` });
  (cov.warnings || []).forEach((w) => warns.push({ level: "warn", text: w }));

  if (!warns.length) { el.hidden = true; el.innerHTML = ""; return; }
  const serious = warns.some((w) => w.level === "serious");
  el.hidden = false;
  el.className = "answer-alert " + (serious ? "serious" : "warn");
  el.innerHTML = `
    <div class="aa-head"><span class="aa-ic">${serious ? "⚠" : "⚑"}</span>
      ${serious ? "Read with caution — this answer may be incomplete or partly unverifiable" : "Heads up before you rely on this answer"}</div>
    <ul class="aa-list">${warns.map((w) => `<li class="${w.level}">${esc(w.text)}</li>`).join("")}</ul>
    <div class="aa-foot">Full per-answer breakdown in the <button class="aa-link" type="button">Evaluation</button> panel below.</div>`;
  const jump = el.querySelector(".aa-link");
  if (jump) jump.addEventListener("click", () => { selectTab("audit"); $(".inspector").scrollIntoView({ behavior: "smooth", block: "start" }); });
}

function renderAnswer(html) {
  const body = $("#answerBody");
  body.innerHTML = html;
  $$(".cite", body).forEach((a) => {
    a.addEventListener("click", (e) => { e.preventDefault(); jumpToSource(a.dataset.src); });
    a.addEventListener("mouseenter", (e) => showHovercard(a.dataset.src, e));
    a.addEventListener("mouseleave", hideHovercard);
  });
}

function jumpToSource(tag) {
  selectTab("sources");
  const el = document.getElementById("src-" + tag);
  if (!el) return;
  el.classList.add("open");
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
}

function renderTrace(steps) {
  $("#tracePanel").innerHTML =
    `<p class="muted">Four deterministic stages, then one model call. Planning and prompt assembly never touch an LLM — that is what keeps the single-call budget for the answer.</p>` +
    steps.map((s) => `
      <div class="trace-step ${s.stage.startsWith("4") ? "llm" : ""}">
        <div class="st">${esc(s.stage)}<span class="eng">${esc(s.engine)}</span></div>
        <div class="detail">${esc(s.detail)}</div>
        <div class="ms">${s.seconds == null ? "" : s.seconds + "s"}</div>
      </div>`).join("");
}

function renderPlan(plan) {
  const pills = (arr, cls = "") =>
    (arr && arr.length) ? arr.map((v) => `<span class="pill ${cls}">${esc(v)}</span>`).join("")
      : `<span class="muted">none</span>`;
  $("#planPanel").innerHTML = `
    <p class="muted">Derived in plain Python from the corpus's own metadata — no LLM. Deterministic and inspectable.</p>
    <dl class="kv">
      <dt>Companies</dt><dd>${pills(plan.tickers, "brand")}</dd>
      <dt>Fiscal years</dt><dd>${pills(plan.years)}</dd>
      <dt>Forms</dt><dd>${pills(plan.forms)}</dd>
      <dt>Intent</dt><dd>${pills(plan.topics)}</dd>
      <dt>Boosted sections</dt><dd>${pills(plan.boost_topics)}</dd>
      <dt>Budget</dt><dd>${esc(plan.total_chunks)} chunks · ${esc(plan.per_entity_chunks)} per company</dd>
    </dl>
    <div class="section-label">Why these filters</div>
    <ul class="notes">${(plan.reasoning || []).map((n) => `<li>${esc(n)}</li>`).join("") || '<li class="muted">—</li>'}</ul>
    <div class="section-label">Retrieval diagnostics</div>
    <ul class="notes">${(plan.diagnostics || []).map((d) => `<li>${esc(d)}</li>`).join("") || '<li class="muted">—</li>'}</ul>`;
}

function renderCoverage(cov) {
  const warn = (cov.warnings || []).length ? `<div class="alert-bad">${cov.warnings.map(esc).join("<br>")}</div>` : "";
  const cards = cov.companies.map((c) => `
    <div class="cov ${c.thin ? "thin" : ""}">
      <div class="tkr">${esc(c.ticker)}</div>
      <div class="co">${esc(c.company || "")}</div>
      <div class="n">${c.n_chunks}<small> excerpt${c.n_chunks === 1 ? "" : "s"}</small></div>
      ${c.years.length ? `<div class="muted" style="margin-top:6px;font-size:11.5px">FY ${c.years.join(", ")}</div>` : ""}
      ${c.thin ? `<div class="thin-flag">⚠ thin vs. the others</div>` : ""}
    </div>`).join("");
  $("#coveragePanel").innerHTML =
    `<p class="muted">Per-company evidence counts, so a lopsided comparison is visible, not hidden.</p>${warn}
     <div class="cov-grid">${cards || '<span class="muted">Whole-corpus search — no single company in scope.</span>'}</div>`;
}

function renderSources(sources) {
  $("#sourcesPanel").innerHTML = sources.map((s) => {
    const sc = s.scoring;
    const meta = [s.ticker, s.form, s.fiscal_year ? "FY" + s.fiscal_year : null,
      s.filing_date ? "filed " + s.filing_date : null, s.section]
      .filter(Boolean).map((m) => `<span class="pill">${esc(m)}</span>`).join("");
    const url = s.source_url ? ` <a href="${esc(s.source_url)}" target="_blank" rel="noopener">SEC ↗</a>` : "";
    return `
      <div class="src" id="src-${esc(s.tag)}">
        <div class="src-head" data-toggle>
          <span class="src-tag">${esc(s.tag)}</span>
          <span class="src-title">${esc(s.citation)}</span>
          <span class="src-score">${sc.final_score}</span>
        </div>
        <div class="src-body">
          <div class="src-meta">${meta}${url}</div>
          <div class="src-scoring"><b>Why it ranked here:</b> ${esc(sc.summary)}<br>base ${sc.base_score} × adj ${sc.adjustment} = <b>${sc.final_score}</b></div>
          <div class="src-text">${esc(s.text)}</div>
        </div>
      </div>`;
  }).join("");
  $$("#sourcesPanel .src-head").forEach((h) =>
    h.addEventListener("click", () => h.closest(".src").classList.toggle("open")));
}

function renderAudit(a, call, cov, plan) {
  const badge = (ok, label) => `<span style="color:var(--${ok ? "good" : "bad"});font-weight:700">${ok ? "✓" : "✗"}</span> ${label}`;
  const invalid = a.invalid_citations.length
    ? `<div class="alert-bad">Invalid: ${a.invalid_citations.join(", ")}</div>` : "";

  // Per-query entity coverage: of the companies the deterministic planner
  // resolved from the question, how many actually reached the evidence. This is
  // the retrieval-side analogue of the eval harness's entity-recall metric,
  // computed for THIS query with the plan as the ground truth.
  const planned = (plan && plan.tickers || []).map((t) => (t || "").toUpperCase());
  const present = new Set((cov && cov.companies || []).map((c) => (c.ticker || "").toUpperCase()));
  const covered = planned.filter((t) => present.has(t));
  const hasEntities = planned.length > 0;
  const entityFull = hasEntities && covered.length === planned.length;
  const thin = (cov && cov.companies || []).filter((c) => c.thin).map((c) => c.ticker);

  const entityTile = hasEntities
    ? `<div class="stat"><div class="lbl">Entity coverage</div><div class="val">${covered.length}/${planned.length}</div></div>`
    : "";

  $("#auditPanel").innerHTML = `
    <p class="muted">A live, per-query evaluation of this answer — the same checks the offline harness runs, computed on this response. Retrieval quality (did the right evidence arrive) and answer integrity (is it grounded, single-call, complete) are scored separately.</p>${invalid}
    <div class="stat-row">
      ${entityTile}
      <div class="stat"><div class="lbl">Citations</div><div class="val">${a.n_citations}</div></div>
      <div class="stat"><div class="lbl">Distinct sources</div><div class="val">${a.distinct_sources_cited}/${a.n_sources_available}</div></div>
      <div class="stat"><div class="lbl">Grounding</div><div class="val">${a.coverage_pct}%</div></div>
      <div class="stat"><div class="lbl">API calls</div><div class="val">${call.api_calls}</div></div>
    </div>
    <div class="audit-sec">Retrieval</div>
    ${hasEntities ? `<div class="audit-row">${badge(entityFull, `Every company asked about appears in the evidence${entityFull ? "" : ` — missing ${planned.filter((t) => !present.has(t)).join(", ")}`}`)}</div>` : `<div class="audit-row muted">Whole-corpus query — no specific company was required.</div>`}
    ${hasEntities && planned.length > 1 ? `<div class="audit-row">${badge(thin.length === 0, thin.length === 0 ? "Balanced evidence across companies" : `Thin evidence for ${thin.join(", ")}`)}</div>` : ""}
    <div class="audit-sec">Answer integrity</div>
    <div class="audit-row">${badge(a.all_citations_valid, "Every citation resolves to a real excerpt")}</div>
    <div class="audit-row">${badge(call.api_calls === 1, "Answer produced in exactly one LLM API call")}</div>
    <div class="audit-row">${badge(!call.truncated, "Answer completed (not truncated)")}</div>
    ${a.uncited_sources.length ? `<p class="muted" style="margin-top:10px">Retrieved but not cited: ${a.uncited_sources.join(", ")}</p>` : ""}`;
}

function renderCall(call, prompt) {
  $("#callPanel").innerHTML = `
    <p class="muted">${esc(call.guarantee)} The complete payload of that single request:</p>
    <div class="stat-row">
      <div class="stat"><div class="lbl">Model</div><div class="val" style="font-size:14px">${esc(call.model)}</div></div>
      <div class="stat"><div class="lbl">Input tokens</div><div class="val">${num(call.input_tokens)}</div></div>
      <div class="stat"><div class="lbl">Output tokens</div><div class="val">${num(call.output_tokens)}</div></div>
      <div class="stat"><div class="lbl">API calls</div><div class="val">${call.api_calls}</div></div>
    </div>
    <div class="section-label">System prompt</div>
    <pre class="code">${esc(prompt.system)}</pre>
    <div class="section-label">User message · ${num(prompt.approx_tokens)} tokens · ${prompt.n_excerpts} excerpts</div>
    <pre class="code">${esc(prompt.user)}</pre>`;
}

// ============================================================ hovercards
let hcTimer = null;
function showHovercard(tag, ev) {
  if (!currentExplanation) return;
  const s = currentExplanation.sources.find((x) => x.tag === tag);
  if (!s) return;
  const hc = $("#hovercard");
  hc.innerHTML = `<div class="hc-tag">${esc(s.tag)}</div>
    <div class="hc-title">${esc(s.citation)}</div>
    <div class="hc-text">${esc(s.text.slice(0, 320))}…</div>
    <div class="hc-more">Click to open in Sources →</div>`;
  hc.hidden = false;
  const r = ev.target.getBoundingClientRect();
  const w = 340, gap = 10;
  let left = Math.min(r.left, window.innerWidth - w - 12);
  let top = r.bottom + gap;
  if (top + hc.offsetHeight > window.innerHeight - 12) top = r.top - hc.offsetHeight - gap;
  hc.style.left = Math.max(12, left) + "px";
  hc.style.top = Math.max(12, top) + "px";
}
function hideHovercard() { clearTimeout(hcTimer); hcTimer = setTimeout(() => { $("#hovercard").hidden = true; }, 60); }

// ============================================================ actions
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false; requestAnimationFrame(() => t.classList.add("show"));
  setTimeout(() => { t.classList.remove("show"); setTimeout(() => (t.hidden = true), 200); }, 1800);
}
function copyAnswer() {
  navigator.clipboard.writeText(window._answerMd || "").then(() => toast("Answer copied"));
}
function downloadAnswer() {
  const blob = new Blob([window._answerMd || ""], { type: "text/markdown" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "filing-intelligence-answer.md";
  a.click(); URL.revokeObjectURL(a.href);
  toast("Downloaded");
}

// ============================================================ tabs
function selectTab(name) {
  $$(".seg").forEach((s) => s.classList.toggle("active", s.dataset.tab === name));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.dataset.panel === name));
}

// ============================================================ sidebar (mobile)
function openSidebar() { $("#sidebar").classList.add("open"); ensureScrim().classList.add("show"); }
function closeSidebar() { $("#sidebar").classList.remove("open"); const s = $(".scrim"); if (s) s.classList.remove("show"); }
function ensureScrim() {
  let s = $(".scrim");
  if (!s) { s = document.createElement("div"); s.className = "scrim"; s.addEventListener("click", closeSidebar); document.body.appendChild(s); }
  return s;
}

// ============================================================ input
function autogrow(el) { el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 180) + "px"; }

function newQuestion() {
  switchView("ask");
  show("welcome");
  renderHistory(null);
  const q = $("#q"); q.value = ""; autogrow(q); q.focus();
  closeSidebar();
}

// ============================================================ wire up
function init() {
  renderHistory(null);

  const q = $("#q");
  q.addEventListener("input", () => autogrow(q));
  $("#ask").addEventListener("click", () => ask(q.value));
  q.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); ask(q.value); }
  });

  $$("#examples .example").forEach((b) =>
    b.addEventListener("click", () => { q.value = b.dataset.q; autogrow(q); ask(b.dataset.q); }));

  $("#newQ").addEventListener("click", newQuestion);
  $("#copyBtn").addEventListener("click", copyAnswer);
  $("#dlBtn").addEventListener("click", downloadAnswer);

  $("#segmented").addEventListener("click", (e) => {
    const b = e.target.closest(".seg"); if (b) selectTab(b.dataset.tab);
  });

  // retrieval depth (now a profile preference, persisted)
  const budget = $("#budget");
  if (budget) {
    try { const saved = localStorage.getItem("eliza_budget"); if (saved) budget.value = saved; } catch (e) {}
    $("#budgetVal").textContent = budget.value;
    budget.addEventListener("input", () => {
      $("#budgetVal").textContent = budget.value;
      try { localStorage.setItem("eliza_budget", budget.value); } catch (e) {}
    });
  }

  // profile
  $("#profileBtn").addEventListener("click", () => switchView("profile"));
  $("#aboutmeLink").addEventListener("click", () => switchView("aboutme"));

  // keep the profile's model echo in sync with the top-nav selector
  const am = $("#answerModel");
  if (am) am.addEventListener("change", () => { const p = $("#prefModel"); if (p) p.textContent = am.value; });

  // mobile sidebar
  $("#menuBtn").addEventListener("click", openSidebar);

  // hovercard: keep visible while hovered
  $("#hovercard").addEventListener("mouseenter", () => clearTimeout(hcTimer));

  // global shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement !== q && !e.metaKey && !e.ctrlKey) { e.preventDefault(); q.focus(); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); newQuestion(); }
    if (e.key === "Escape") { closeSidebar(); }
  });

  initTheme();
  q.focus();
  initAbout();
  initDocs();
}

// ---- light / dark toggle ----
function currentTheme() {
  const t = document.documentElement.getAttribute("data-theme");
  if (t) return t;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
function applyThemeIcon() {
  const btn = $("#themeToggle");
  if (btn) btn.textContent = currentTheme() === "dark" ? "☀" : "☾";
}
function initTheme() {
  applyThemeIcon();
  const btn = $("#themeToggle");
  if (!btn) return;
  btn.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("eliza_theme", next); } catch (e) {}
    applyThemeIcon();
    if (graph) graph.draw();   // canvas reads CSS vars, so repaint on theme change
  });
}

// ============================================================ ABOUT / EXPLORE
// Validated categorical palette (dataviz skill), [light, dark] per sector.
const SECTOR_PALETTE = {
  "Information Technology": ["#2a78d6", "#3987e5"],
  "Financials": ["#eb6834", "#d95926"],
  "Health Care": ["#1baf7a", "#199e70"],
  "Consumer Discretionary": ["#eda100", "#c98500"],
  "Communication Services": ["#e87ba4", "#d55181"],
  "Consumer Staples": ["#0a8a3f", "#12a04f"],
  "Industrials": ["#4a3aa7", "#9085e9"],
  "Energy": ["#e34948", "#e66767"],
};
function isDark() {
  const t = document.documentElement.getAttribute("data-theme");
  if (t) return t === "dark";
  return matchMedia("(prefers-color-scheme: dark)").matches;
}
function sectorColor(name) { const p = SECTOR_PALETTE[name] || ["#8892a0", "#8892a0"]; return isDark() ? p[1] : p[0]; }
// Graph nodes live on a permanently-dark canvas, so they always use the
// luminous (dark-surface) variant regardless of the app theme.
function graphColor(name) { const p = SECTOR_PALETTE[name] || ["#8aa0c0", "#8aa0c0"]; return p[1]; }
function cssVar(n) { return getComputedStyle(document.body).getPropertyValue(n).trim(); }

let ontology = null;
let graph = null;

function switchView(name) {
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  $("#viewAsk").hidden = name !== "ask";
  $("#viewAbout").hidden = name !== "about";
  $("#viewProfile").hidden = name !== "profile";
  $("#viewDocs").hidden = name !== "docs";
  $("#viewAboutMe").hidden = name !== "aboutme";
  $("#askbar").style.display = name === "ask" ? "" : "none";
  if (name === "about") loadAbout();
  if (name === "docs") loadDocs();
  closeSidebar();
}

// ============================================================ DOCUMENTS
let _corpusDocs = [];
async function loadDocs() {
  try {
    const r = await fetch("/api/documents");
    if (r.status === 401) { location = "/login"; return; }
    const d = await r.json();
    if (d.corpus_docs != null) $("#docsCorpus").textContent = `The live corpus currently holds ${d.corpus_docs} filings.`;
    renderStaged(d.staged || []);
    _corpusDocs = d.corpus || [];
    $("#corpusCount").textContent = `· ${_corpusDocs.length} filings`;
    renderCorpus("");
  } catch (e) { renderStaged([]); }
}
function renderCorpus(q) {
  const list = $("#corpusList");
  q = (q || "").toLowerCase().trim();
  const rows = _corpusDocs.filter((d) => !q ||
    [d.ticker, d.company, d.form, d.fiscal_year, d.filing_date].join(" ").toLowerCase().includes(q));
  if (!rows.length) { list.innerHTML = `<div class="docs-empty">No filings match “${esc(q)}”.</div>`; return; }
  list.innerHTML = rows.map((d) => `
    <div class="crow">
      <span class="crow-tkr">${esc(d.ticker || "?")}</span>
      <span class="crow-co">${esc(d.company || d.doc_id)}</span>
      <span class="crow-form">${esc(d.form || "")}</span>
      <span class="crow-fy">${d.fiscal_year ? "FY" + d.fiscal_year : ""}</span>
      <span class="crow-date">${esc(d.filing_date || "")}</span>
      <span class="crow-ch">${d.n_chunks} chunks</span>
    </div>`).join("");
}
function renderStaged(docs) {
  $("#stagedWrap").hidden = docs.length === 0;
  const list = $("#docsList");
  if (!docs.length) { list.innerHTML = ""; return; }
  list.innerHTML = docs.map((d) => {
    if (d.error) return `<div class="doc bad"><div class="doc-name">${esc(d.filename)}</div>
      <button class="doc-remove" data-id="${esc(d.id || "")}">Remove</button>
      <div class="doc-err">Couldn't parse: ${esc(d.error)}</div></div>`;
    const pills = [d.ticker, d.form, d.fiscal_year ? "FY" + d.fiscal_year : null,
      d.filing_date, `${d.n_chunks} chunks`, `${d.n_sections} sections`, `${d.kb} KB`]
      .filter(Boolean).map((m) => `<span class="pill">${esc(m)}</span>`).join("");
    return `<div class="doc">
      <div class="doc-name">${esc(d.filename)}${d.company ? ` — <span style="font-weight:400;color:var(--ink-soft)">${esc(d.company)}</span>` : ""}</div>
      <button class="doc-remove" data-id="${esc(d.id)}">Remove</button>
      <div class="doc-meta">${pills}</div>
      ${d.has_header ? "" : `<div class="doc-warn">⚠ No metadata header found — fields were inferred from the filename, which is less reliable.</div>`}
    </div>`;
  }).join("");
  $$("#docsList .doc-remove").forEach((b) => b.addEventListener("click", () => removeDoc(b.dataset.id)));
}
async function uploadDocs(fileList) {
  const files = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith(".txt"));
  if (!files.length) { docStatus("err", "Please choose .txt filing(s)."); return; }
  docStatus("busy", `<span class="spinner"></span> Parsing ${files.length} file${files.length > 1 ? "s" : ""}…`);
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  try {
    const r = await fetch("/api/documents", { method: "POST", body: fd });
    if (r.status === 401) { location = "/login"; return; }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "upload failed");
    const d = await r.json();
    const ok = (d.uploaded || []).filter((x) => !x.error).length;
    const bad = (d.uploaded || []).length - ok;
    docStatus(bad ? "err" : "ok", `Parsed ${ok} filing${ok === 1 ? "" : "s"}${bad ? ` · ${bad} failed` : ""}.`);
    loadDocs();
  } catch (e) { docStatus("err", esc(e.message)); }
}
async function removeDoc(id) {
  if (!id) return;
  await fetch("/api/documents/" + encodeURIComponent(id), { method: "DELETE" });
  loadDocs();
}
function docStatus(kind, html) {
  const s = $("#docsStatus"); s.className = "docs-status " + kind; s.innerHTML = html; s.hidden = false;
  if (kind === "ok") setTimeout(() => { s.hidden = true; }, 3000);
}
function initDocs() {
  const dz = $("#dropzone"), input = $("#fileInput");
  if (!dz) return;
  const filter = $("#corpusFilter");
  if (filter) filter.addEventListener("input", () => renderCorpus(filter.value));
  input.addEventListener("change", () => { uploadDocs(input.files); input.value = ""; });
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
  dz.addEventListener("drop", (e) => { if (e.dataTransfer && e.dataTransfer.files) uploadDocs(e.dataTransfer.files); });
}

async function loadAbout() {
  if (ontology) { if (graph) graph.resize(); return; }
  try {
    const r = await fetch("/api/ontology");
    if (!r.ok) throw new Error("ontology unavailable");
    ontology = await r.json();
  } catch (e) {
    $("#schema").innerHTML = `<div class="alert-bad">Couldn't load the ontology: ${esc(e.message)}</div>`;
    return;
  }
  renderSchema(ontology);
  renderLegend(ontology);
  renderThemes(ontology);
  graph = new ForceGraph($("#graph"), ontology);
  graph.start();
  window.ontology = ontology; window.graph = graph;   // expose for inspection
}

let activeTheme = null;
function renderThemes(o) {
  $("#themes").innerHTML = (o.themes || []).map((t) =>
    `<button class="theme-chip" data-key="${esc(t.key)}">${esc(t.label)}
      <span class="tc-count">${t.n_companies} cos · ${t.n_sectors} sectors</span></button>`
  ).join("");
  $$("#themes .theme-chip").forEach((chip) => chip.addEventListener("click", () => {
    const t = o.themes.find((x) => x.key === chip.dataset.key);
    if (activeTheme === chip.dataset.key) {   // toggle off
      activeTheme = null; if (graph) graph.setHighlight(null);
      $$("#themes .theme-chip").forEach((c) => c.classList.remove("active"));
      return;
    }
    activeTheme = chip.dataset.key;
    $$("#themes .theme-chip").forEach((c) => c.classList.toggle("active", c === chip));
    if (graph) {
      graph.setHighlight(t.companies, `${t.label}: ${t.n_companies} issuers across ${t.n_sectors} sectors`);
      $(".graph-wrap").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }));
}

function renderSchema(o) {
  const s = o.schema;
  const nodes = s.node_types.map((n) => `
    <div class="node-type"><span class="nt">${esc(n.type)}</span><span class="nd">${esc(n.desc)}</span></div>`).join("");
  const rels = s.relationships.map((r) => `
    <div class="rel"><span class="ent">${esc(r.from)}</span><span class="verb">${esc(r.rel)}</span><span class="arrow">→</span><span class="ent">${esc(r.to)}</span></div>`).join("");
  const t = o.totals;
  $("#schema").innerHTML = `
    <div class="schema-card">
      <h3>Node types</h3>${nodes}
      <div style="margin-top:12px;font-size:12.5px;color:var(--ink-soft)">
        Instance: <b>${t.n_sectors}</b> sectors · <b>${t.n_companies}</b> companies · <b>${t.n_filings}</b> filings
        (${Object.entries(t.by_form).map(([k, v]) => `${v} ${k}`).join(" · ")}) · <b>${t.n_themes ?? (o.themes || []).length}</b> cross-cutting themes
      </div>
    </div>
    <div class="schema-card"><h3>Relationships</h3>${rels}</div>`;
}

function renderLegend(o) {
  $("#legend").innerHTML = o.sectors.map((s) =>
    `<span class="legend-item" data-sector="${esc(s.name)}"><span class="legend-dot" style="background:${graphColor(s.name)}"></span>${esc(s.name)} <span style="color:var(--ink-faint)">${s.n_companies}</span></span>`
  ).join("");
}

// ---- retrieval playground (non-LLM) ----
async function runSearch(query) {
  query = (query || $("#searchInput").value).trim();
  if (!query) { $("#searchInput").focus(); return; }
  $("#searchInput").value = query;
  const btn = $("#searchBtn"); btn.disabled = true; btn.textContent = "Searching…";
  $("#searchResults").innerHTML = `<div class="search-empty">Ranking filing excerpts — no model involved…</div>`;
  $("#searchPlan").innerHTML = "";
  try {
    const r = await fetch("/api/search", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: query, total_chunks: 10 }),
    });
    if (r.status === 401) { location = "/login"; return; }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "search failed");
    const d = await r.json();
    renderSearch(d);
  } catch (e) {
    $("#searchResults").innerHTML = `<div class="alert-bad">${esc(e.message)}</div>`;
  } finally {
    btn.disabled = false; btn.textContent = "Search";
  }
}
function renderSearch(d) {
  const p = d.plan;
  // Light up the graph with the issuers this query actually surfaced — the
  // ontology's sector/company relationships driving retrieval, made visible.
  const tickers = new Set(p.tickers || []);
  (d.hits || []).forEach((h) => { if (h.ticker) tickers.add(h.ticker); });
  if (graph) graph.setHighlight([...tickers]);
  activeTheme = null; $$("#themes .theme-chip").forEach((c) => c.classList.remove("active"));

  const chips = [];
  if (p.tickers && p.tickers.length) chips.push(`<span class="pill brand">${p.tickers.slice(0, 8).join(", ")}${p.tickers.length > 8 ? "…" : ""}</span>`);
  if (p.years && p.years.length) chips.push(`<span class="pill">FY ${p.years.join(", ")}</span>`);
  if (p.topics && p.topics.length) chips.push(`<span class="pill">intent: ${p.topics[0]}</span>`);
  chips.push(`<span class="pill">${d.hits.length} excerpts ranked</span>`);
  $("#searchPlan").innerHTML = chips.join("");

  const hits = d.hits.slice(0, 10);
  const max = hits.length ? hits[0].score : 1;
  $("#searchResults").innerHTML = hits.map((h, i) => `
    <div class="rank-row">
      <span class="rk">#${i + 1}</span>
      <div class="rmeta">
        <div class="rtitle">${esc(h.citation)}</div>
        <div class="rtext">${esc(h.text.slice(0, 240))}…</div>
        <div class="rbar" style="width:${Math.max(6, 100 * h.score / max)}%"></div>
      </div>
      <div class="rscore">${(h.scoring && h.scoring.summary ? esc(h.scoring.summary.split("·")[0]) : "score")}<br>${h.score.toFixed(4)}</div>
    </div>`).join("") || `<div class="search-empty">No excerpts matched.</div>`;
}

// ---- force-directed knowledge graph ----
class ForceGraph {
  constructor(canvas, onto) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onto = onto;
    this.mode = "sectors";
    this.zoom = 1; this.panX = 0; this.panY = 0;
    this.alpha = 1; this.running = false;
    this.hover = null; this.selected = null; this.highlight = null;
    this.drag = null; this.dragMoved = false; this.panning = null;
    this.build();
    this.bind();
    this.resize();
  }
  build() {
    const onto = this.onto;
    const nodes = [], edges = [], byId = {};
    const cx = 300, cy = 260, R = 170;

    if (this.mode === "themes") {
      // Bipartite Company↔Theme network. To keep it readable we link each
      // company to only its TOP TWO strongest themes (density-ranked) — enough
      // to reveal the cross-sector structure without a hairball of 250 edges.
      const themes = onto.themes || [];
      const TR = 250;  // wider ring than sectors so hubs don't crowd
      themes.forEach((t, i) => {
        const ang = (i / themes.length) * Math.PI * 2 - Math.PI / 2;
        const n = { id: "th:" + t.key, type: "theme", label: t.label, sector: null, data: t,
          x: cx + Math.cos(ang) * TR * 0.7, y: cy + Math.sin(ang) * TR * 0.7, vx: 0, vy: 0, r: 10 };
        byId[n.id] = nodes.length; nodes.push(n); n._ang = ang;
      });
      onto.companies.forEach((c) => {
        const th = (c.themes || []).slice(0, 2);   // top-2 by density
        let ang = Math.random() * Math.PI * 2, rr = TR + Math.random() * 120;
        if (th.length) {
          const angs = th.map((x) => (nodes[byId["th:" + x.key]] || {})._ang).filter((a) => a != null);
          if (angs.length) { ang = angs.reduce((a, b) => a + b, 0) / angs.length; rr = TR + 40; }
        }
        const n = { id: "co:" + c.ticker, type: "company", label: c.ticker, sector: c.sector,
          x: cx + Math.cos(ang) * rr, y: cy + Math.sin(ang) * rr, vx: 0, vy: 0,
          r: 4 + Math.min(5, c.n_filings), data: c, _themeless: th.length === 0 };
        byId[n.id] = nodes.length; nodes.push(n);
        th.forEach((x) => { const ti = byId["th:" + x.key]; if (ti != null) edges.push([ti, byId[n.id]]); });
      });
    } else {
      // Sector clustering (default).
      const secOrder = onto.sector_order.filter((s) => onto.sectors.some((x) => x.name === s));
      secOrder.forEach((name, i) => {
        const ang = (i / secOrder.length) * Math.PI * 2 - Math.PI / 2;
        const n = { id: "sec:" + name, type: "sector", label: name, sector: name,
          x: cx + Math.cos(ang) * R * 0.6, y: cy + Math.sin(ang) * R * 0.6, vx: 0, vy: 0, r: 13 };
        byId[n.id] = nodes.length; nodes.push(n); n._ang = ang;
      });
      onto.companies.forEach((c) => {
        const sec = nodes[byId["sec:" + c.sector]];
        const ang = (sec ? sec._ang : 0) + (Math.random() - 0.5) * 0.9;
        const rr = R + Math.random() * 90;
        const n = { id: "co:" + c.ticker, type: "company", label: c.ticker, sector: c.sector,
          x: cx + Math.cos(ang) * rr, y: cy + Math.sin(ang) * rr, vx: 0, vy: 0, r: 4 + Math.min(6, c.n_filings), data: c };
        byId[n.id] = nodes.length; nodes.push(n);
        if (sec) edges.push([byId["sec:" + c.sector], byId[n.id]]);
      });
    }
    this.nodes = nodes; this.edges = edges; this.center = { x: cx, y: cy };
  }
  setMode(mode) {
    if (mode === this.mode) return;
    this.mode = mode;
    this.selected = null; this.highlight = null; $("#graphDetail").hidden = true; $("#graphNote").hidden = true;
    activeTheme = null; $$("#themes .theme-chip").forEach((c) => c.classList.remove("active"));
    this.build(); this.alpha = 1; this._fitted = false; this.resize(); this.start();
  }
  bind() {
    const c = this.canvas;
    c.addEventListener("mousedown", (e) => this.onDown(e));
    window.addEventListener("mousemove", (e) => this.onMove(e));
    window.addEventListener("mouseup", () => this.onUp());
    c.addEventListener("wheel", (e) => this.onWheel(e), { passive: false });
    c.addEventListener("mouseleave", () => { this.hover = null; $("#graphTip").hidden = true; });
    if (!ForceGraph._ro) {
      ForceGraph._ro = new ResizeObserver(() => this.resize());
      ForceGraph._ro.observe(c.parentElement);
    }
  }
  resize() {
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    this.w = rect.width; this.h = rect.height;
    this.canvas.width = this.w * dpr; this.canvas.height = this.h * dpr;
    this.dpr = dpr;
    // fit content once
    if (!this._fitted && this.w) { this.panX = this.w / 2 - this.center.x; this.panY = this.h / 2 - this.center.y; this._fitted = true; }
    this.draw();
  }
  toWorld(e) {
    const rect = this.canvas.getBoundingClientRect();
    return { x: (e.clientX - rect.left - this.panX) / this.zoom, y: (e.clientY - rect.top - this.panY) / this.zoom };
  }
  // Hit test in SCREEN space: nodes render at a fixed pixel radius (independent
  // of zoom), so the clickable area must be measured on screen, not in world.
  hitTest(e) {
    const rect = this.canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    for (let i = this.nodes.length - 1; i >= 0; i--) {
      const n = this.nodes[i];
      const dx = (n.x * this.zoom + this.panX) - mx, dy = (n.y * this.zoom + this.panY) - my;
      if (dx * dx + dy * dy <= (n.r + 5) * (n.r + 5)) return n;
    }
    return null;
  }
  onDown(e) {
    const n = this.hitTest(e);
    this.dragMoved = false;
    if (n) { this.drag = n; n.fx = true; }
    else { this.panning = { x: e.clientX, y: e.clientY, px: this.panX, py: this.panY }; }
  }
  onMove(e) {
    if (this.drag) {
      const w = this.toWorld(e); this.drag.x = w.x; this.drag.y = w.y; this.drag.vx = this.drag.vy = 0;
      this.dragMoved = true; this.reheat(); return;
    }
    if (this.panning) {
      this.panX = this.panning.px + (e.clientX - this.panning.x);
      this.panY = this.panning.py + (e.clientY - this.panning.y);
      this.dragMoved = true; this.draw(); return;
    }
    const rect = this.canvas.getBoundingClientRect();
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) return;
    const n = this.hitTest(e);
    this.hover = n;
    const tip = $("#graphTip");
    if (n) {
      tip.hidden = false;
      tip.textContent = n.type === "company" ? `${n.label} — ${n.data.company}`
        : (n.type === "theme" ? `${n.label} · ${n.data.n_companies} issuers` : n.label);
      tip.style.left = (e.clientX - rect.left + 12) + "px";
      tip.style.top = (e.clientY - rect.top + 12) + "px";
      this.canvas.style.cursor = "pointer";
    } else { tip.hidden = true; this.canvas.style.cursor = "grab"; }
    if (!this.running) this.draw();
  }
  onUp() {
    if (this.drag && !this.dragMoved) this.select(this.drag);
    else if (this.panning && !this.dragMoved) this.select(null);
    if (this.drag) this.drag.fx = false;
    this.drag = null; this.panning = null;
  }
  onWheel(e) {
    e.preventDefault();
    const rect = this.canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    const wx = (mx - this.panX) / this.zoom, wy = (my - this.panY) / this.zoom;
    const f = e.deltaY < 0 ? 1.12 : 0.89;
    this.zoom = Math.max(0.35, Math.min(6, this.zoom * f));
    this.panX = mx - wx * this.zoom; this.panY = my - wy * this.zoom;
    this.draw();
  }
  select(n) {
    // Clicking a theme hub lights up its companies rather than opening a card.
    if (n && n.type === "theme") {
      this.selected = null;
      this.setHighlight(n.data.companies, `${n.label}: ${n.data.n_companies} issuers across ${n.data.n_sectors} sectors`);
      return;
    }
    this.selected = n;
    const d = $("#graphDetail");
    if (!n) { d.hidden = true; this.draw(); return; }
    if (n.type === "sector") {
      const s = ontology.sectors.find((x) => x.name === n.label);
      d.innerHTML = `<button class="gd-close">×</button>
        <div class="gd-tkr" style="font-size:16px">${esc(n.label)}</div>
        <div class="gd-sector" style="background:${graphColor(n.label)}">Sector</div>
        <div class="gd-row"><span>Companies</span><b>${s.n_companies}</b></div>
        <div class="gd-row"><span>Filings</span><b>${s.n_filings}</b></div>
        <div class="gd-topics">${s.companies.map((t) => `<span class="pill">${esc(t)}</span>`).join("")}</div>`;
    } else {
      const c = n.data;
      d.innerHTML = `<button class="gd-close">×</button>
        <div class="gd-tkr">${esc(c.ticker)}</div>
        <div class="gd-co">${esc(c.company)}</div>
        <div class="gd-sector" style="background:${graphColor(c.sector)}">${esc(c.sector)}</div>
        <div class="gd-row"><span>Filings</span><b>${c.n_filings}</b></div>
        <div class="gd-row"><span>Forms</span><b>${c.forms.join(", ")}</b></div>
        <div class="gd-row"><span>Fiscal years</span><b>${c.years.join(", ")}</b></div>
        <div class="gd-row"><span>Indexed chunks</span><b>${c.n_chunks}</b></div>
        <div style="margin-top:10px;font-size:11px;color:var(--ink-faint);font-family:var(--mono);text-transform:uppercase;letter-spacing:.08em">Disclosure topics</div>
        <div class="gd-topics">${c.topics.map((t) => `<span class="pill">${esc(t.label)}</span>`).join("") || '<span class="muted">—</span>'}</div>
        <div style="margin-top:10px;font-size:11px;color:var(--ink-faint);font-family:var(--mono);text-transform:uppercase;letter-spacing:.08em">Cross-cutting themes</div>
        <div class="gd-topics">${(c.themes || []).map((t) => `<span class="pill brand">${esc(t.label)} ${Math.round(t.density * 100)}%</span>`).join("") || '<span class="muted">none concentrated</span>'}</div>
        <button class="btn btn-primary gd-search">Search ${esc(c.ticker)}'s filings</button>`;
    }
    d.hidden = false;
    const close = d.querySelector(".gd-close"); if (close) close.addEventListener("click", () => this.select(null));
    const sb = d.querySelector(".gd-search");
    if (sb) sb.addEventListener("click", () => {
      $("#searchInput").value = `${n.data.company} risk factors and financial performance`;
      $("#searchInput").scrollIntoView({ behavior: "smooth", block: "center" });
      runSearch();
    });
    this.draw();
  }
  setHighlight(tickers, label) {
    // Light up a set of companies — from a retrieval query or a theme filter.
    // Passing null clears it.
    this.highlight = (tickers && tickers.length) ? new Set(tickers) : null;
    const note = $("#graphNote");
    if (this.highlight) {
      note.innerHTML = label
        ? `◉ ${esc(label)}`
        : `◉ Lit up by your search: <b>${this.highlight.size}</b> ${this.highlight.size === 1 ? "issuer" : "issuers"}`;
      note.hidden = false;
    } else { note.hidden = true; }
    this.selected = null; $("#graphDetail").hidden = true;
    this.draw();
  }
  reheat() { this.alpha = Math.max(this.alpha, 0.5); if (!this.running) this.start(); }
  start() { this.running = true; requestAnimationFrame(() => this.tick()); }
  tick() {
    if (!this.running) return;
    const N = this.nodes;
    for (const n of N) { n._fx = 0; n._fy = 0; }
    // repulsion
    for (let i = 0; i < N.length; i++) {
      for (let j = i + 1; j < N.length; j++) {
        const a = N[i], b = N[j]; let dx = a.x - b.x, dy = a.y - b.y;
        let d2 = dx * dx + dy * dy; if (d2 < 1) d2 = 1;
        const aHub = a.type !== "company", bHub = b.type !== "company";
        const rep = (aHub && bHub ? 24000 : 5200) / d2;
        const d = Math.sqrt(d2), fx = dx / d * rep, fy = dy / d * rep;
        a._fx += fx; a._fy += fy; b._fx -= fx; b._fy -= fy;
      }
    }
    // springs (company↔sector)
    for (const [ai, bi] of this.edges) {
      const a = N[ai], b = N[bi]; let dx = b.x - a.x, dy = b.y - a.y;
      let d = Math.sqrt(dx * dx + dy * dy) || 1; const diff = (d - 78) / d * 0.06;
      const fx = dx * diff, fy = dy * diff;
      a._fx += fx; a._fy += fy; b._fx -= fx; b._fy -= fy;
    }
    // gravity to center
    for (const n of N) { n._fx += (this.center.x - n.x) * 0.006; n._fy += (this.center.y - n.y) * 0.006; }
    // integrate
    for (const n of N) {
      if (n.fx) continue;
      n.vx = (n.vx + n._fx) * 0.82; n.vy = (n.vy + n._fy) * 0.82;
      n.x += n.vx * this.alpha; n.y += n.vy * this.alpha;
    }
    this.alpha *= 0.985;
    this.draw();
    if (this.alpha > 0.02) requestAnimationFrame(() => this.tick());
    else this.running = false;
  }
  draw() {
    // Render in SCREEN space with fixed pixel sizes. Node/label sizes do NOT
    // scale with zoom — only positions do — so zooming in spreads the graph
    // apart for inspection instead of magnifying everything into the same blur.
    const ctx = this.ctx, N = this.nodes, z = this.zoom, px = this.panX, py = this.panY;
    const W = this.w, H = this.h;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const SX = (n) => n.x * z + px, SY = (n) => n.y * z + py;

    const sel = this.selected;
    const neighbors = new Set();
    if (sel) { neighbors.add(sel); for (const [a, b] of this.edges) { if (N[a] === sel) neighbors.add(N[b]); if (N[b] === sel) neighbors.add(N[a]); } }
    let active = null;
    if (this.highlight) {
      active = new Set();
      for (const n of N) if (n.type === "company" && this.highlight.has(n.label)) active.add(n);
      for (const [a, b] of this.edges) { if (active.has(N[a])) active.add(N[b]); if (active.has(N[b])) active.add(N[a]); }
    }
    const dimSet = sel ? neighbors : active;

    // edges — thin luminous filaments over the dark stage
    ctx.lineWidth = 1;
    for (const [ai, bi] of this.edges) {
      const a = N[ai], b = N[bi];
      const dim = dimSet && !(dimSet.has(a) && dimSet.has(b));
      const strong = dimSet && !dim;
      ctx.strokeStyle = dim ? "rgba(90,110,150,.06)" : (strong ? "rgba(125,170,255,.55)" : "rgba(120,150,215,.17)");
      ctx.beginPath(); ctx.moveTo(SX(a), SY(a)); ctx.lineTo(SX(b), SY(b)); ctx.stroke();
    }

    const labels = [];  // defer hub labels so they draw on top of all nodes
    for (const n of N) {
      const x = SX(n), y = SY(n);
      if (x < -60 || x > W + 60 || y < -40 || y > H + 40) continue;  // cull off-screen
      const dim = dimSet && !dimSet.has(n);
      const lit = this.highlight && n.type === "company" && this.highlight.has(n.label);
      const isTheme = n.type === "theme";
      ctx.globalAlpha = dim ? 0.16 : 1;
      if (isTheme) {
        // refined outlined diamond — a distinct "node kind" that still glows
        const r = n.r + 1.5;
        ctx.beginPath();
        ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); ctx.closePath();
        ctx.shadowColor = "rgba(120,160,240,.55)"; ctx.shadowBlur = dim ? 0 : 9;
        ctx.fillStyle = "rgba(150,175,220,.14)"; ctx.fill();
        ctx.shadowBlur = 0;
        ctx.lineWidth = 1.5; ctx.strokeStyle = "rgba(178,202,246,.78)"; ctx.stroke();
      } else {
        const col = graphColor(n.sector);
        ctx.beginPath(); ctx.arc(x, y, n.r + (lit ? 1.5 : 0), 0, Math.PI * 2);
        ctx.shadowColor = col; ctx.shadowBlur = dim ? 0 : (lit ? 16 : (n.type === "sector" ? 13 : 7));
        ctx.fillStyle = col; ctx.fill();
        ctx.shadowBlur = 0;
        if (lit) { ctx.lineWidth = 2; ctx.strokeStyle = "#e2ebff"; ctx.stroke(); }
        else if (n.type === "sector" || n === this.hover || n === sel) {
          ctx.lineWidth = 1.5; ctx.strokeStyle = "rgba(222,234,255,.62)"; ctx.stroke();
        }
      }
      const isHub = n.type === "sector" || isTheme;
      // Company labels only on hover/select/highlight or when zoomed in; hub
      // labels always, but drawn last (below) so they sit above the node soup.
      if (isHub) labels.push({ n, x, y, dim });
      else if (n === this.hover || n === sel || lit || z > 1.9) {
        ctx.globalAlpha = dim ? 0.5 : 1;
        ctx.fillStyle = "#aebfd8"; ctx.font = "500 10px system-ui";
        ctx.textAlign = "center"; ctx.textBaseline = "top";
        ctx.fillText(n.label, x, y + n.r + 4);
      }
    }
    // hub labels with a subtle pill for legibility over the network
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.font = "600 12px system-ui";
    for (const { n, x, y, dim } of labels) {
      ctx.globalAlpha = dim ? 0.5 : 1;
      const ly = y + n.r + 12;
      const w = ctx.measureText(n.label).width;
      const padX = 6, h = 16;
      ctx.fillStyle = "rgba(10,15,24,.78)";
      roundRect(ctx, x - w / 2 - padX, ly - h / 2, w + padX * 2, h, 6); ctx.fill();
      ctx.lineWidth = 1; ctx.strokeStyle = "rgba(120,150,205,.28)"; ctx.stroke();
      ctx.fillStyle = "#eaf1fb"; ctx.fillText(n.label, x, ly);
    }
    ctx.globalAlpha = 1;
  }
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function initAbout() {
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  $$("[data-goto-ask]").forEach((b) => b.addEventListener("click", () => { switchView("ask"); $("#q") && $("#q").focus(); }));
  $("#searchBtn").addEventListener("click", () => runSearch());
  $("#searchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });
  $("#graphReset").addEventListener("click", () => {
    activeTheme = null; $$("#themes .theme-chip").forEach((c) => c.classList.remove("active"));
    if (graph) { graph.zoom = 1; graph._fitted = false; graph.setHighlight(null); graph.select(null); graph.resize(); graph.reheat(); }
  });
  $$(".gmode").forEach((b) => b.addEventListener("click", () => {
    $$(".gmode").forEach((x) => x.classList.toggle("active", x === b));
    if (graph) graph.setMode(b.dataset.mode);
    const hint = $("#graphModeHint");
    if (hint) hint.textContent = b.dataset.mode === "themes"
      ? "Diamonds are risk themes; each company links to the themes it is concentrated in — companies pulled between different theme hubs share those risks across sectors."
      : "";
  }));
}

init();
