/* ==========================================================================
   NOMINAL — application layer.
   Vanilla JS, no framework, no CDN, no network beyond 127.0.0.1.
   ========================================================================== */
"use strict";

const $  = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const api = {
  get: async p => (await fetch(p)).json(),
  post: async (p, body) => (await fetch(p, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)})).json(),
};
const esc = s => String(s ?? "").replace(/[&<>"]/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const pct = (x, d = 1) => x == null ? "—" : (100 * x).toFixed(d) + "%";
const signed = (x, d = 1) => x == null ? "—" : (x >= 0 ? "+" : "") + (100 * x).toFixed(d) + "%";

const state = {
  sheetId: null, runId: null, results: null, timer: null,
  buildId: null, builds: [], traceSymbol: null, errorLine: null,
};

const ICON = {
  pass: '<svg viewBox="0 0 24 24"><path d="M4 12.5l5.5 5.5L20 6.5"/></svg>',
  fail: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  unknown: '<svg viewBox="0 0 24 24"><path d="M9 9a3 3 0 1 1 4.2 2.8c-.9.4-1.2 1-1.2 2M12 17.5v.5"/></svg>',
};
const TITLE = {
  PASS: "Design holds",
  FAIL: "Design fails",
  UNKNOWN: "Not established",
  "NO CLAIMS": "Nothing claimed",
};

/* ============================== theme ================================== */

function applyTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  try { localStorage.setItem("nominal-theme", t); } catch (e) {}
  if (state.results) { renderDistributions(state.results); renderSweeps(state.results); }
}
$("#btn-theme").onclick = () => applyTheme(
  document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light");
try {
  const saved = localStorage.getItem("nominal-theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
} catch (e) {}

/* ============================== splitter =============================== */

(() => {
  const sp = $("#splitter"), pane = $("#pane-editor"), ws = $("#workspace");
  let dragging = false;
  sp.addEventListener("mousedown", e => {
    dragging = true; sp.classList.add("dragging");
    document.body.style.cursor = "col-resize"; e.preventDefault();
  });
  window.addEventListener("mousemove", e => {
    if (!dragging) return;
    const r = ws.getBoundingClientRect();
    const w = Math.min(Math.max(e.clientX - r.left, 340), r.width - 420);
    pane.style.width = w + "px";
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false; sp.classList.remove("dragging"); document.body.style.cursor = "";
    if (state.results) { renderDistributions(state.results); renderSweeps(state.results); }
  });
})();

/* =============================== editor ================================ */

const ed = $("#editor"), gutter = $("#gutter"), hl = $("#highlight");

function repaint() {
  const text = ed.value;
  hl.innerHTML = HL.render(text, state.errorLine);
  const n = text.split("\n").length;
  gutter.innerHTML = Array.from({length: n}, (_, i) =>
    (state.errorLine === i + 1)
      ? `<span class="gl-err">${i + 1}</span>` : String(i + 1)).join("\n");
  gutter.scrollTop = ed.scrollTop;
  const h = Math.max(ed.parentElement.clientHeight, ed.scrollHeight);
  ed.style.height = h + "px";
}
ed.addEventListener("input", () => { repaint(); scheduleVerify(); });
ed.parentElement.addEventListener("scroll", () => {
  gutter.scrollTop = ed.parentElement.scrollTop;
});
ed.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); recordRun(); }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveSheet(); }
  if (e.key === "Tab") {
    e.preventDefault();
    const s = ed.selectionStart;
    ed.setRangeText("  ", s, ed.selectionEnd, "end");
    repaint(); scheduleVerify();
  }
});

function scheduleVerify() {
  clearTimeout(state.timer);
  $("#livechip").classList.add("busy");
  state.timer = setTimeout(liveVerify, 420);
}

/* ============================ verification ============================= */

async function liveVerify() {
  const source = ed.value;
  if (!source.trim()) { $("#livechip").classList.remove("busy"); return; }
  const res = await api.post("/api/verify", {source});
  $("#livechip").classList.remove("busy");
  if (!res.ok) { showError(res); return; }
  state.errorLine = null;
  $("#editor-error").classList.add("hidden");
  state.results = res.results;
  repaint();
  renderAll();
}

async function recordRun() {
  if (!ed.value.trim()) return;
  const res = await api.post("/api/run", {source: ed.value, sheet_id: state.sheetId});
  if (!res.ok) { showError(res); return; }
  state.results = res.results;
  state.runId = res.run_id;
  state.sheetId = res.sheet_id;
  state.buildId = null;
  renderAll();
  $("#st-run").textContent = `Run #${res.run_id} recorded — prediction on file`;
  $("#dl-txt").href = `/api/report/${res.run_id}.txt`;
  $("#dl-json").href = `/api/report/${res.run_id}.json`;
  loadSheets();
  if ($("#tabs button.active").dataset.tab === "builds") loadBuilds();
}

function showError(res) {
  const el = $("#editor-error");
  el.classList.remove("hidden");
  const where = res.lineno
    ? `<b>Line ${res.lineno}${res.col != null ? `, column ${res.col + 1}` : ""}:</b> ` : "";
  el.innerHTML = where + esc(res.error) +
    (res.caret ? `<pre class="caret">${esc(res.caret)}</pre>` : "");
  state.errorLine = res.lineno || null;
  repaint();
  const pill = $("#verdict-pill");
  pill.className = "verdict-pill ERROR"; pill.textContent = "Syntax";
}

/* ============================== chrome ================================= */

function renderAll() {
  const r = state.results;
  const k = r.counts || {};
  const p = r.provenance;

  $("#proj-name").textContent = r.meta.title || "Untitled design";
  $("#proj-rev").textContent = "Rev " + (r.meta.rev || "—");

  const pill = $("#verdict-pill");
  pill.className = "verdict-pill " + r.verdict.replace(/\s/g, "");
  pill.textContent = TITLE[r.verdict] || r.verdict;
  $("#vc-pass").textContent = k.pass || 0;
  $("#vc-fail").textContent = k.fail || 0;
  $("#vc-unknown").textContent = k.unknown || 0;

  const rt = r.redteam ? r.redteam.counts : null;
  const badge = $("#rt-badge");
  if (rt) {
    const total = rt.critical + rt.major + rt.minor + rt.note;
    badge.textContent = total;
    badge.className = "tab-badge " + (rt.critical ? "critical" : rt.major ? "major" :
                                      total ? "" : "clear");
    badge.classList.toggle("hidden", total === 0);
  } else badge.classList.add("hidden");

  $("#st-engine").textContent = `Engine ${r.engine} · ${r.solver}`;
  $("#st-method").textContent = r.wc_method;
  $("#st-mc").textContent =
    `${(r.mc_evaluated || 0).toLocaleString()} Monte Carlo samples · seed ${p.seed}`;
  $("#st-hash").textContent = p.analysis_hash.slice(0, 20) + "…";

  renderVerify(r);
  renderRedteam(r);
  renderTrace(r);
  renderDistributions(r);
  renderSweeps(r);
  renderRecord(r);
  renderReferenceOnce();
}

/* =========================== verification tab ========================== */

function renderVerify(r) {
  const h = [summaryHtml(r), claimsHtml(r)];
  if ((r.derating || []).length) h.push(deratingHtml(r));
  if ((r.health || {}).contributors && r.health.contributors.length) h.push(healthHtml(r));
  if ((r.interventions || []).length) h.push(interventionsHtml(r));
  h.push(`<div class="grid2">${inputsHtml(r)}${resultsHtml(r)}</div>`);
  if ((r.constants || []).length) h.push(constantsHtml(r));
  $("#tab-verify").innerHTML = h.join("");
}

function summaryHtml(r) {
  const k = r.counts || {};
  const v = r.verdict;
  const corr = r.correlation || {};
  const groups = (corr.correlated_groups || []).map(g =>
    `${esc(g.name)} (${g.members.map(esc).join(" + ")})`).join(", ");
  const lines = [];
  if (v === "FAIL")
    lines.push(`<b>${k.fail}</b> claim${k.fail === 1 ? "" : "s"} refuted by a reachable operating point.`);
  if (k.unknown)
    lines.push(`<b>${k.unknown}</b> claim${k.unknown === 1 ? "" : "s"} could not be established either way — an unresolved claim is not a passing one.`);
  if (v === "PASS")
    lines.push(`All <b>${k.total}</b> claims established at nominal and across the entire declared space.`);
  if (groups)
    lines.push(`Correlated: ${groups} — these move together, so their errors do not cancel.`);
  if (r.mc_errors)
    lines.push(`<b>${r.mc_errors}</b> Monte Carlo samples faulted inside the declared space.`);

  const stats = [];
  if (r.overall_yield != null)
    stats.push(`<div class="stat"><div class="v">${pct(r.overall_yield, 2)}</div><div class="k">Yield</div></div>`);
  if (r.failure_probability != null)
    stats.push(`<div class="stat"><div class="v">${pct(r.failure_probability, 2)}</div><div class="k">Fail rate</div></div>`);
  if ((r.health || {}).binding_margin != null)
    stats.push(`<div class="stat"><div class="v">${signed(r.health.binding_margin)}</div><div class="k">Min margin</div></div>`);

  return `<div class="summary ${v.replace(/\s/g, "")}">
    <div class="summary-mark">${ICON[v === "PASS" ? "pass" : v === "FAIL" ? "fail" : "unknown"]}</div>
    <div class="summary-body">
      <div class="summary-title">${TITLE[v] || v}</div>
      <div class="summary-line">${lines.join(" ")}</div>
      <div class="summary-line muted" style="margin-top:4px">${esc(r.wc_method)}</div>
    </div>
    ${stats.length ? `<div class="summary-stats">${stats.join("")}</div>` : ""}
  </div>`;
}

function claimsHtml(r) {
  if (!r.claims.length) {
    return card("Claims", `<div class="empty">This sheet states no claims, so nothing can fail.<br>
      Add an assertion: <b>assert Vout in 3.3 V ±2%</b></div>`, "", true);
  }
  const rows = r.claims.map(c => {
    const lim = c.limit_lo_str && c.limit_hi_str ? `${esc(c.limit_lo_str)} … ${esc(c.limit_hi_str)}`
              : c.limit_hi_str ? `&lt; ${esc(c.limit_hi_str)}`
              : c.limit_lo_str ? `&gt; ${esc(c.limit_lo_str)}` : "—";
    const tri = (v, on, off) => v === true ? `<span class="check ok">${on} <b>Pass</b></span>`
                              : v === false ? `<span class="check bad">${on} <b>Fail</b></span>`
                              : `<span class="check none">${on} <b>—</b></span>`;
    const checks = [
      tri(c.nominal_pass, "Nominal"),
      tri(c.wc_pass, "Worst case"),
      c.wc_exhaustive === false ? `<span class="check">Corners sampled, not enumerated</span>` : "",
      c.wc_interior ? `<span class="check">Interior extreme refined</span>` : "",
      c.yield != null ? `<span class="check ${c.yield > 0.999 ? "ok" : c.yield < 0.95 ? "bad" : ""}">Yield <b>${pct(c.yield, 3)}</b></span>` : "",
      c.utilization != null ? `<span class="check">Utilisation <b>${pct(c.utilization)}</b></span>` : "",
    ].filter(Boolean).join("");

    const reasons = (c.unknown_reasons || []).map(u =>
      `<div class="reason"><span class="rk">Cannot establish — ${esc(u.code)}</span>${esc(u.msg)}</div>`).join("");
    const contrib = (c.contributors || []).length && c.status !== "PASS"
      ? `<div style="margin-top:10px">${contribBars(c.contributors.slice(0, 5))}</div>` : "";
    const acts = (c.actions || []).length
      ? `<ul class="actions">${c.actions.map(a => `<li>${esc(a.text)}</li>`).join("")}</ul>` : "";
    const rests = (c.assumptions || []).length
      ? `<div class="rests"><span>Rests on:</span>${c.assumptions.map(a =>
          `<span class="pill ${a.bounded ? esc(a.src || "given") : "unbounded"}">
             <span class="sym">${esc(a.symbol)}</span>
             <span class="lab">${a.bounded ? esc(a.src || "given") : "no stated uncertainty"}</span>
           </span>`).join("")}</div>` : "";

    return `<div class="claim ${c.status}">
      <div class="claim-h">
        <span class="status-tag ${c.status}">${c.status === "UNKNOWN" ? "Unknown" : c.status === "PASS" ? "Pass" : "Fail"}</span>
        <span class="claim-id">${esc(c.cid)}</span>
        <span class="claim-src">${esc(c.src)}</span>
        ${c.yield != null ? `<span class="claim-yield">${pct(c.yield, 2)}</span>` : ""}
      </div>
      <div class="claim-b">
        ${c.note && !c.src.includes(c.note) ? `<div class="claim-note">“${esc(c.note)}”</div>` : ""}
        <div class="measure-row">
          <div class="measure"><div class="k">Required</div><div class="v">${lim}</div></div>
          <div class="measure"><div class="k">Calculated (worst case)</div>
            <div class="v ${c.status === "FAIL" ? "fail" : ""}">${esc(c.lhs_wc_lo_str)} … ${esc(c.lhs_wc_hi_str)}</div></div>
          <div class="measure"><div class="k">Nominal</div><div class="v">${esc(c.lhs_nominal_str)}</div></div>
          ${c.margin != null ? `<div class="measure"><div class="k">Worst-case margin</div>
            <div class="v ${c.margin < 0 ? "fail" : c.margin < 0.1 ? "warn" : "pass"}">${signed(c.margin)}${c.margin_abs_str ? `  (${esc(c.margin_abs_str)})` : ""}</div></div>` : ""}
        </div>
        <div class="checkrow">${checks}</div>
        ${marginBar(c)}${reasons}${contrib}${acts}${rests}
      </div>
    </div>`;
  }).join("");
  return card("Claims", rows, "the design's testable commitments", true);
}

function marginBar(c) {
  if (c.margin == null) return "";
  const m = Math.max(-0.5, Math.min(0.5, c.margin));
  const half = 50, x = half + m * 100;
  const cls = c.margin < 0 ? "neg" : c.margin < 0.1 ? "thin" : "pos";
  return `<div class="marginbar"><span class="zero"></span>
    <span class="fill ${cls}" style="left:${Math.min(half, x)}%;width:${Math.abs(x - half)}%"></span></div>
    <div class="marginlabel">worst-case margin against the requirement (centre = exactly at the limit)</div>`;
}

function contribBars(rows) {
  return rows.map((ct, i) => `
    <div class="contrib">
      <span class="lbl">${esc(ct.label)}</span>
      ${ct.correlated ? `<span class="tag"><span class="pill lot solo">correlated</span></span>` : ""}
      <span class="track"><i class="${i === 0 ? "top" : ""}" style="width:${Math.max(1.5, ct.share * 100)}%"></i></span>
      <span class="pct">${ct.share_pct.toFixed(1)}%</span>
    </div>`).join("");
}

function healthHtml(r) {
  const h = r.health;
  return card("Sensitivity", `
    <div class="measure-row">
      <div class="measure"><div class="k">Binding claim</div><div class="v">${esc(h.binding_claim || "—")}</div></div>
      <div class="measure"><div class="k">Worst-case margin</div>
        <div class="v ${h.binding_margin < 0 ? "fail" : ""}">${signed(h.binding_margin)}</div></div>
      ${h.failure_probability != null ? `<div class="measure"><div class="k">Predicted build failure rate</div>
        <div class="v">${pct(h.failure_probability, 2)}</div></div>` : ""}
    </div>
    <div style="margin-top:6px">${contribBars(h.contributors)}</div>
    <div class="chart-caption">Variance attribution for the binding claim, by correlation group.</div>`,
    "where the design is fragile");
}

function interventionsHtml(r) {
  const rows = r.interventions.map(iv => `
    <div class="iv">
      <div class="iv-h">Tighten <b>${esc(iv.label)}</b>
        <span class="muted">— ${pct(iv.share)} of the spread${iv.correlated ? ", correlated group" : ""}</span></div>
      <div class="iv-path">
        <div class="iv-step"><div class="v">${pct(iv.yield_now, 1)}</div><div class="k">Now</div></div>
        <span class="iv-arrow">→</span>
        <div class="iv-step"><div class="v">${pct(iv.yield_half_tol, 1)}</div><div class="k">Half tolerance</div></div>
        <span class="iv-arrow">→</span>
        <div class="iv-step"><div class="v">${pct(iv.yield_perfect, 1)}</div><div class="k">Ideal part</div></div>
      </div>
      <div class="iv-note">Each figure is a fresh Monte Carlo of ${iv.probe_runs.toLocaleString()} samples, not an estimate.</div>
    </div>`).join("");
  return card("Interventions", rows, "what to change first, re-simulated");
}

function inputsHtml(r) {
  const rows = r.inputs.map(i => {
    const extra = [];
    if (i.correlated) extra.push(`Moves with ${i.co_members.map(esc).join(", ")}`);
    if (i.ref) extra.push(esc(i.ref));
    Object.entries(i.ratings || {}).forEach(([k, v]) => extra.push(`${esc(k)} = ${esc(v)}`));
    return `<tr>
      <td class="sym">${esc(i.name)}${i.correlated ? ` <span class="pill lot">${esc(i.group)}</span>` : ""}</td>
      <td class="num">${esc(i.nominal_str)}</td>
      <td class="num muted">${esc(i.tol_str)}</td>
      <td class="num muted">${esc(i.lo_str)} … ${esc(i.hi_str)}</td>
      <td class="muted">${esc(i.dist)}</td>
      <td><span class="pill ${esc(i.src || "given")}">${esc(i.src || "given")}</span></td>
    </tr>${extra.length ? `<tr class="sub"><td></td><td colspan="5">${extra.join(" · ")}</td></tr>` : ""}`;
  }).join("");
  return card(`Inputs (${r.inputs.length})`,
    `<table class="data"><thead><tr><th>Symbol</th><th class="num">Nominal</th>
      <th class="num">Tolerance</th><th class="num">Range</th><th>Distribution</th><th>Source</th>
      </tr></thead><tbody>${rows}</tbody></table>`, "", true);
}

function resultsHtml(r) {
  const rows = r.derived.map(d => `<tr>
      <td class="sym">${esc(d.name)}</td>
      <td class="num">${esc(d.nominal_str)}</td>
      <td class="num muted">${esc(d.wc_lo_str)} … ${esc(d.wc_hi_str)}${d.wc_interior ? " *" : ""}</td>
      <td class="num muted">${d.mc_mean_str ? `${esc(d.mc_mean_str)} ± ${esc(d.mc_sigma_str)}` : "—"}</td>
    </tr>`).join("");
  const note = r.derived.some(d => d.wc_interior)
    ? `<div class="chart-caption">* interior extreme found by refinement — pure corner enumeration would have under-reported this spread.</div>` : "";
  return card(`Results (${r.derived.length})`,
    `<table class="data"><thead><tr><th>Symbol</th><th class="num">Nominal</th>
      <th class="num">Worst case</th><th class="num">Monte Carlo</th></tr></thead>
      <tbody>${rows}</tbody></table>${note}`, "", !note);
}

function constantsHtml(r) {
  const rows = r.constants.map(c => `<tr>
    <td class="sym">${esc(c.name)}</td>
    <td class="num">${esc(c.value_str)}</td>
    <td><span class="pill ${c.bounded ? esc(c.src || "given") : "unbounded"}">${c.bounded ? esc(c.src || "given") : "no stated uncertainty"}</span></td>
    <td class="muted">${esc(c.ref || "")}</td></tr>`).join("");
  return card(`Fixed values (${r.constants.length})`,
    `<table class="data"><thead><tr><th>Symbol</th><th class="num">Value</th>
      <th>Source</th><th>Reference</th></tr></thead><tbody>${rows}</tbody></table>`,
    "a bare number with no source is an unstated assumption", true);
}

function deratingHtml(r) {
  const rows = r.derating.map(d => `<tr>
    <td class="sym">${esc(d.cid)}</td><td>${esc(d.policy)}</td>
    <td class="num">${esc(d.applied_wc_str)}</td>
    <td class="num muted">${esc(d.rated_str)}</td>
    <td class="num muted">${((d.derating_factor || 1) * 100).toFixed(0)}%</td>
    <td class="num">${esc(d.limit_str || "—")}</td>
    <td class="num">${d.utilization != null ? pct(d.utilization) : "—"}</td>
    <td class="num">${esc(d.margin_str || "—")}</td>
    <td><span class="status-tag ${d.status}">${d.status === "PASS" ? "Pass" : d.status === "FAIL" ? "Fail" : "Unknown"}</span></td>
  </tr>`).join("");
  return card("Derating",
    `<table class="data"><thead><tr><th>ID</th><th>Policy</th><th class="num">Applied (WC)</th>
      <th class="num">Rated</th><th class="num">Factor</th><th class="num">Derated limit</th>
      <th class="num">Utilisation</th><th class="num">Margin</th><th>Status</th></tr></thead>
      <tbody>${rows}</tbody></table>`,
    "applied stress against the derated limit, not the absolute maximum", true);
}

function card2(title, name, body, sub, tight) {
  return `<div class="card"><div class="card-h">
    <h3>${esc(title)} <span class="sym">${esc(name)}</span></h3>
    ${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</div>
    <div class="card-b${tight ? " tight" : ""}">${body}</div></div>`;
}

function card(title, body, sub, tight) {
  return `<div class="card"><div class="card-h"><h3>${esc(title)}</h3>
    ${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</div>
    <div class="card-b${tight ? " tight" : ""}">${body}</div></div>`;
}

/* ============================== red team =============================== */

function renderRedteam(r) {
  const rt = r.redteam || {findings: [], counts: {}};
  const c = rt.counts || {};
  const chips = [["critical", "Critical"], ["major", "Major"], ["minor", "Minor"], ["note", "Note"]]
    .map(([k, l]) => `<div class="sev-chip ${k}"><span class="n">${c[k] || 0}</span><span class="l">${l}</span></div>`)
    .join("");
  const items = rt.findings.map(f => `
    <div class="finding ${esc(f.severity)}">
      <div class="finding-h">
        <span class="sev-tag">${esc(f.severity)}</span>
        <span class="finding-code">${esc(f.code)}</span>
        <span class="finding-title">${esc(f.title)}</span>
        ${f.lineno ? `<span class="finding-line">line ${f.lineno}</span>` : ""}
      </div>
      <div class="finding-b">${esc(f.detail)}
        <div class="finding-fix"><b>Resolution</b>${esc(f.fix)}</div>
        ${(f.symbols || []).length ? `<div class="finding-syms">Affects ${f.symbols.map(esc).join(", ")}</div>` : ""}
      </div>
    </div>`).join("");
  $("#tab-redteam").innerHTML = `
    <div class="card"><div class="card-h"><h3>Red team</h3>
      <span class="sub">what the design does not establish</span></div>
      <div class="card-b">
        <p style="font-size:12.5px;color:var(--text-2);line-height:1.65;margin-bottom:14px">
          Verification answers the question you asked. These ${rt.checks_run} checks ask the ones
          you didn't. <b>Critical</b> means a claim is being trusted that is not actually
          established, or the design is unsafe.</p>
        <div class="sev-summary">${chips}</div>
        ${items || `<div class="empty">No findings — every check passed.</div>`}
      </div></div>`;
}

/* ================================ trace ================================ */

function renderTrace(r) {
  const syms = [...r.derived.map(d => d.name), ...r.inputs.map(i => i.name),
                ...(r.constants || []).map(c => c.name)];
  if (!syms.length) { $("#tab-trace").innerHTML = `<div class="empty">Nothing to trace yet.</div>`; return; }
  const derivedNames = r.derived.map(d => d.name);
  if (!state.traceSymbol || !syms.includes(state.traceSymbol)) {
    // Default to the quantity that decides whether the design ships: the
    // subject of the binding claim, else the last derived result.
    const binding = (r.claims || []).find(c => c.cid === (r.health || {}).binding_claim);
    const fromClaim = binding &&
      derivedNames.find(s => new RegExp(`\\b${s}\\b`).test(binding.src));
    state.traceSymbol = fromClaim || derivedNames[derivedNames.length - 1] || syms[0];
  }
  $("#tab-trace").innerHTML = `
    <div class="trace-toolbar">
      <label for="trace-sym">Trace</label>
      <select id="trace-sym" class="select">${syms.map(s =>
        `<option ${s === state.traceSymbol ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
      <span class="muted" style="font-size:12px">where this number came from, and how much of its uncertainty each branch contributes</span>
    </div>
    <div id="trace-body"><div class="empty">Loading…</div></div>`;
  $("#trace-sym").onchange = e => { state.traceSymbol = e.target.value; loadTrace(); };
  loadTrace();
}

async function loadTrace() {
  const body = $("#trace-body");
  if (!body || !state.traceSymbol) return;
  const t = await api.post("/api/trace-src", {source: ed.value, symbol: state.traceSymbol});
  if (t.error) { body.innerHTML = `<div class="empty">${esc(t.error)}</div>`; return; }
  const rows = [];
  treeRows(t, rows, "", "");
  const straddle = (t.straddling_groups || []).length ? `
    <div class="note-block"><b>Attribution caveat.</b> Correlation group${t.straddling_groups.length > 1 ? "s" : ""}
      ${t.straddling_groups.map(g => `<b>${esc(g.group)}</b> (${g.members.map(esc).join(" + ")})`).join(", ")}
      enter${t.straddling_groups.length > 1 ? "" : "s"} this result through more than one branch.
      Correlated contributions add linearly rather than in quadrature, so the per-branch split
      is approximate — the totals are exact, the attribution is not.</div>` : "";
  body.innerHTML = `
    <div class="card">
      <div class="card-h"><h3>Dependency &amp; provenance — <span class="sym">${esc(t.symbol)}</span></h3>
        <span class="sub">${t.assumption_count
          ? `${t.assumption_count} leaf value${t.assumption_count > 1 ? "s carry" : " carries"} no stated uncertainty`
          : "every leaf carries a stated bound"}</span></div>
      <div class="card-b tight"><div class="tree" style="padding:6px 14px">${rows.join("")}</div></div>
      ${straddle}
      <div class="note-block">Share is the fraction of ${esc(t.symbol)}'s variance contributed by the
        leaves beneath each branch.</div>
    </div>
    ${card2("What changes if", t.symbol + " changes", (t.dependents || []).length
      ? `<table class="data"><thead><tr><th>Symbol</th><th>Kind</th><th class="num">Line</th></tr></thead>
         <tbody>${t.dependents.map(d => `<tr><td class="sym">${esc(d.symbol)}</td>
           <td class="muted">${esc(d.kind)}</td><td class="num muted">${d.lineno || ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">Nothing downstream depends on it.</div>`, "", true)}`;
}

function treeRows(node, out, prefix, branch) {
  const share = node.share_pct;
  let detail = node.value_str;
  if (node.kind === "input") detail = `${node.lo_str} … ${node.hi_str}`;
  const bad = node.bounded === false;
  out.push(`<div class="tree-row">
    <span class="tree-branch">${esc(prefix + branch)}</span>
    <span class="tree-sym k-${esc(node.kind)}">${esc(node.symbol)}</span>
    <span class="tree-val">${esc(detail)}</span>
    <span class="tree-src">${bad ? `<span class="pill solo unbounded">unbounded</span>`
      : node.src ? `<span class="pill solo ${esc(node.src)}">${esc(node.src)}</span>` : ""}</span>
    <span class="tree-share">${share != null
      ? `<span class="bar"><i style="width:${Math.max(1, share)}%"></i></span><span class="p">${share.toFixed(1)}%</span>`
      : ""}</span>
  </div>`);
  const kids = node.children || [];
  const childPrefix = prefix + (branch ? (branch.startsWith("└") ? "    " : "│   ") : "");
  kids.forEach((k, i) => treeRows(k, out, childPrefix, i === kids.length - 1 ? "└── " : "├── "));
}

/* ============================ distributions ============================ */

function renderDistributions(r) {
  const dists = r.derived.filter(d => d.hist && d.mc_sigma > 0);
  if (!dists.length) {
    $("#tab-dist").innerHTML = `<div class="empty">No Monte Carlo spread to show.<br>Give an input a tolerance.</div>`;
    return;
  }
  $("#tab-dist").innerHTML = dists.map((d, i) => `
    <div class="card"><div class="card-h"><h3><span class="sym">${esc(d.name)}</span></h3>
      <span class="sub">mean ${esc(d.mc_mean_str)} ± ${esc(d.mc_sigma_str)} · p1 ${esc(d.mc_p1_str)} · p99 ${esc(d.mc_p99_str)} · min ${esc(d.mc_min_str)} · max ${esc(d.mc_max_str)}</span></div>
      <div class="card-b"><canvas class="chart" id="hist-${i}"></canvas>
      <div class="chart-caption">${r.mc_evaluated.toLocaleString()} sampled builds. Amber markers are the worst-case bounds.</div></div>
    </div>`).join("");
  requestAnimationFrame(() => dists.forEach((d, i) => {
    const markers = [];
    if (d.wc_lo != null) markers.push({x: d.wc_lo, color: CH.css("--warn"), label: "worst case low", dash: 1});
    if (d.wc_hi != null) markers.push({x: d.wc_hi, color: CH.css("--warn"), label: "worst case high", dash: 1, row: 1});
    CH.histogram($("#hist-" + i), d.hist, markers, d.unit || "");
  }));
}

/* ================================ sweeps =============================== */

function renderSweeps(r) {
  if (!(r.sweeps || []).length) {
    $("#tab-sweeps").innerHTML = `<div class="empty">No parametric sweeps defined.<br>
      Add: <b>sweep Vin from 9 V to 16 V steps 40 of Vout</b></div>`;
    return;
  }
  const charts = [];
  r.sweeps.forEach((s, i) => {
    const groups = {};
    s.targets.forEach(t => (groups[t.unit || "?"] ||= []).push(t));
    Object.entries(groups).forEach(([unit, targets], gi) =>
      charts.push({sweep: s, unit, targets, id: `sweep-${i}-${gi}`}));
  });
  $("#tab-sweeps").innerHTML = charts.map(c => `
    <div class="card"><div class="card-h"><h3><span class="sym">${c.targets.map(t => esc(t.name)).join(", ")}</span></h3>
      <span class="sub">${esc(c.sweep.src)}</span></div>
      <div class="card-b"><canvas class="chart" style="height:250px" id="${c.id}"></canvas>
      <div class="chart-caption">Shaded band is ±3σ from RSS, recomputed along the sweep so it widens where the design is more sensitive. Y axis in ${esc(c.unit)}.</div></div>
    </div>`).join("");
  requestAnimationFrame(() => charts.forEach(c => {
    const palette = CH.palette();
    const series = c.targets.map((t, j) => ({
      xs: c.sweep.xs, ys: t.ys, sigma: t.sigma,
      color: palette[j % palette.length], name: `${t.name} (${t.unit})`,
    }));
    CH.lines($("#" + c.id), series, c.sweep.x_label);
  }));
}

/* ============================== reference ============================== */

let refLoaded = false;
async function renderReferenceOnce() {
  if (refLoaded) return;
  refLoaded = true;
  const data = await api.get("/api/functions");
  const cats = {analog: "Analog · power · thermal", digital: "Digital · timing",
                rf: "RF · signal integrity", eseries: "E-series (IEC 60063)", math: "Mathematics"};
  const html = [`<input type="text" id="fn-search" class="input fn-search" placeholder="Filter functions — try noise, thermal, i2c, impedance…">`];
  for (const [cat, title] of Object.entries(cats)) {
    const fns = data.catalog[cat] || [];
    html.push(`<div class="fn-cat">${title} · ${fns.length}</div>`);
    html.push(fns.map(f => `<div class="fn" data-k="${esc((f.name + " " + f.doc).toLowerCase())}">
      <div class="sig">${esc(f.sig)}</div><div class="doc">${esc(f.doc)}</div>
      ${f.validity ? `<div class="validity">Declared validity domain — used outside it, a dependent claim resolves Unknown.</div>` : ""}
    </div>`).join(""));
  }
  $("#tab-ref").innerHTML = html.join("");
  $("#fn-search").addEventListener("input", e => {
    const q = e.target.value.toLowerCase();
    $$("#tab-ref .fn").forEach(fx =>
      fx.style.display = !q || fx.dataset.k.includes(q) ? "" : "none");
  });
}

/* ========================= sheets and examples ========================= */

async function loadSheets() {
  const sheets = await api.get("/api/sheets");
  $("#sheet-select").innerHTML = `<option value="">Open sheet…</option>` +
    sheets.map(s => `<option value="${s.id}" ${s.id === state.sheetId ? "selected" : ""}>${esc(s.name)}</option>`).join("");
}
async function loadExamples() {
  const ex = await api.get("/api/examples");
  $("#example-select").innerHTML = `<option value="">Examples…</option>` +
    ex.map(e => `<option value="${esc(e.file)}">${esc(e.title)}</option>`).join("");
}
async function saveSheet() {
  const title = (ed.value.match(/^@title\s+(.+)$/m) || [])[1] || "Untitled design";
  const res = await api.post("/api/sheets", {name: title.trim(), source: ed.value, id: state.sheetId});
  state.sheetId = res.id;
  $("#proj-file").textContent = "saved";
  loadSheets();
}

$("#sheet-select").addEventListener("change", async e => {
  if (!e.target.value) return;
  const s = await api.get(`/api/sheets/${e.target.value}`);
  state.sheetId = s.id; state.runId = null; state.buildId = null; state.traceSymbol = null;
  ed.value = s.source; $("#proj-file").textContent = "saved";
  repaint(); liveVerify();
});
$("#example-select").addEventListener("change", async e => {
  if (!e.target.value) return;
  const s = await api.get(`/api/examples?name=${encodeURIComponent(e.target.value)}`);
  state.sheetId = null; state.runId = null; state.buildId = null; state.traceSymbol = null;
  ed.value = s.source; $("#proj-file").textContent = e.target.value;
  repaint(); liveVerify();
  e.target.value = "";
});
$("#btn-new").onclick = () => {
  state.sheetId = null; state.runId = null; state.buildId = null; state.traceSymbol = null;
  ed.value = NEW_TEMPLATE; $("#proj-file").textContent = "unsaved";
  repaint(); liveVerify();
};
$("#btn-save").onclick = saveSheet;
$("#btn-run").onclick = recordRun;

$$("#tabs button").forEach(b => b.onclick = () => {
  $$("#tabs button").forEach(x => x.classList.remove("active"));
  $$(".tab").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  $("#tab-" + b.dataset.tab).classList.add("active");
  const t = b.dataset.tab;
  if (t === "builds") loadBuilds();
  if (state.results && t === "dist") renderDistributions(state.results);
  if (state.results && t === "sweeps") renderSweeps(state.results);
  if (state.results && t === "trace") renderTrace(state.results);
});

const NEW_TEMPLATE = `@title  New design
@rev    1
@mc     20000
@seed   1

> State the intent, then let the sheet prove it.
> Every value declares where it came from: a datasheet guarantee, a
> requirement you impose, or an assumption you are making. A claim resting
> on an unstated assumption resolves Unknown, not Pass.

Vin   = 12 V +- 5%        {src: datasheet, ref: "upstream supply spec"}
Tamb  = 0 degC .. 60 degC {src: spec, ref: "enclosure"}
R1    = 10 kohm +- 1%     {src: datasheet, pmax: 100 mW}
R2    = 3.3 kohm +- 1%    {src: datasheet}

Vout  = divider(Vin, R1, R2)
P_R1  = power_v(Vin - Vout, R1)

assert Vout in 3 V +- 5% : "what the load actually needs"
derate P_R1 < 50% of R1.pmax as r1_power
sweep Vin from 9 V to 16 V steps 40 of Vout
`;

window.addEventListener("resize", () => {
  if (!state.results) return;
  renderDistributions(state.results);
  renderSweeps(state.results);
});

(async function boot() {
  await Promise.all([loadSheets(), loadExamples()]);
  const sheets = await api.get("/api/sheets");
  if (sheets.length) {
    const s = await api.get(`/api/sheets/${sheets[0].id}`);
    state.sheetId = s.id; ed.value = s.source;
    $("#proj-file").textContent = "saved";
  } else {
    ed.value = NEW_TEMPLATE;
    $("#proj-file").textContent = "unsaved";
  }
  repaint(); liveVerify();
})();

/* ==========================================================================
   Builds and measurements — the reality half of the loop
   ========================================================================== */

async function loadBuilds() {
  const el = $("#tab-builds");
  if (!state.sheetId || !state.runId) {
    el.innerHTML = `<div class="empty">
      Record a run first.<br><br>
      A <b>build</b> freezes the predictions that run made, together with the model
      and dataset hashes that produced them.<br>
      Measurements pair against the <b>frozen</b> prediction, never against whatever
      the sheet says later —<br>otherwise editing the model silently rewrites history.</div>`;
    return;
  }
  state.builds = await api.get(`/api/builds?sheet_id=${state.sheetId}`);
  if (!state.buildId && state.builds.length) state.buildId = state.builds[0].id;
  const meas = await api.get(
    `/api/measurements?sheet_id=${state.sheetId}${state.buildId ? `&build_id=${state.buildId}` : ""}`);
  const build = state.builds.find(b => b.id === state.buildId);
  const detail = build ? await api.get(`/api/build/${build.id}`) : null;
  const preds = detail ? (detail.frozen_payload.predictions || []) : [];

  const buildList = state.builds.map(b => `
    <div class="build ${b.id === state.buildId ? "selected" : ""}" data-bid="${b.id}">
      <div class="build-h">
        <span class="build-name">${esc(b.label)}</span>
        ${b.frozen ? `<span class="pill solo datasheet">frozen</span>` : ""}
        ${b.verdict ? `<span class="status-tag ${esc(b.verdict)}">${esc(b.verdict.toLowerCase())}</span>` : ""}
        <span class="muted" style="font-size:11.5px">Rev ${esc(b.revision || "—")} · run #${b.run_id || "—"} ·
          ${b.meas} measurement${b.meas === 1 ? "" : "s"}${b.outside
            ? ` · <span class="out-wc">${b.outside} outside predicted worst case</span>` : ""}</span>
      </div>
      <div class="build-meta">model ${esc((b.model_hash || "").slice(0, 32))}… · frozen ${esc(b.created || "")}</div>
    </div>`).join("");

  const rows = meas.map(m => `<tr>
      <td class="muted">#${m.id}</td>
      <td class="sym">${esc(m.symbol)}</td>
      <td class="num">${esc(m.value_str || m.display)}${m.uncertainty_str
        ? ` <span class="muted">± ${esc(m.uncertainty_str)}</span>` : ""}</td>
      <td class="num muted">${esc(m.predicted_str || "—")}</td>
      <td class="num muted">${m.predicted_lo_str ? `${esc(m.predicted_lo_str)} … ${esc(m.predicted_hi_str)}` : "—"}</td>
      <td class="num ${m.residual_str && m.residual_str.startsWith("+") ? "res-pos" : "res-neg"}">${esc(m.residual_str || "—")}</td>
      <td class="${m.within === 1 ? "in-wc" : m.within === 0 ? "out-wc" : "muted"}">${
        m.within === 1 ? "inside" : m.within === 0 ? "OUTSIDE" : "—"}</td>
      <td class="muted">${esc(m.instrument || "")}</td>
      <td class="muted">${esc(m.cal_state || "")}</td>
      <td class="muted">${esc(condStr(m.conditions))}</td>
      <td><span class="rm" data-mid="${m.id}">×</span></td>
    </tr>`).join("");

  el.innerHTML = `
    ${card("Freeze a prediction", `
      <div class="form-row">
        <div class="field wide"><label for="f-label">Build label</label>
          <input class="input" id="f-label" placeholder="proto-A #14"></div>
        <div class="field wide"><label for="f-notes">Notes</label>
          <input class="input" id="f-notes" placeholder="first article, 10 boards"></div>
        <button class="btn btn-primary" id="f-go">Freeze run #${state.runId}</button>
      </div>
      <div class="form-hint">Locks this run's predictions, model hash, dataset hash and analysis
        hash to a physical build. After this the sheet may change freely — this build's residuals
        stay anchored to what the model said when the boards were ordered.</div>`)}

    ${card(`Builds (${state.builds.length})`,
      buildList || `<div class="empty">No builds yet.</div>`)}

    ${build ? card2("Log a measurement —", build.label, `
      <div class="form-row">
        <div class="field"><label for="m-symbol">Symbol</label>
          <select class="select" id="m-symbol">${preds.map(p => `<option>${esc(p.symbol)}</option>`).join("")}</select></div>
        <div class="field"><label for="m-value">Measured</label>
          <input class="input" id="m-value" placeholder="3.268 V"></div>
        <div class="field"><label for="m-unc">Uncertainty</label>
          <input class="input" id="m-unc" placeholder="0.5 mV"></div>
        <div class="field"><label for="m-inst">Instrument</label>
          <input class="input" id="m-inst" placeholder="DMM6500"></div>
        <div class="field"><label for="m-cal">Calibration</label>
          <input class="input" id="m-cal" placeholder="valid 2026-05"></div>
        <div class="field narrow"><label for="m-temp">Ambient °C</label>
          <input class="input" id="m-temp" placeholder="26.1"></div>
        <button class="btn btn-primary" id="m-log">Pair with prediction</button>
      </div>
      <div class="form-hint" id="m-msg">Units are checked against the frozen prediction's dimension —
        measuring volts against a temperature is rejected, not silently recorded.</div>`) : ""}

    <div id="cal-holder"></div>

    ${card(`Evidence chain (${meas.length})`, meas.length ? `
      <table class="data"><thead><tr><th></th><th>Symbol</th><th class="num">Measured</th>
        <th class="num">Predicted</th><th class="num">Predicted worst case</th><th class="num">Residual</th>
        <th>In WC?</th><th>Instrument</th><th>Calibration</th><th>Conditions</th><th></th></tr></thead>
        <tbody>${rows}</tbody></table>
      <div style="padding:14px"><canvas class="chart" style="height:150px" id="resid-chart"></canvas>
      <div class="chart-caption">Residuals in order. Points outside the predicted worst case are red —
        either the model or the build is wrong, and finding out which is the point of the exercise.</div></div>`
      : `<div class="empty">No measurements against this build yet.</div>`, "", true)}`;

  $$(".build").forEach(b => b.onclick = () => { state.buildId = +b.dataset.bid; loadBuilds(); });
  const fgo = $("#f-go");
  if (fgo) fgo.onclick = async () => {
    const label = ($("#f-label").value || "").trim() || `build-${state.builds.length + 1}`;
    await api.post("/api/freeze", {sheet_id: state.sheetId, run_id: state.runId,
                                   label, notes: $("#f-notes").value});
    state.buildId = null; loadBuilds();
  };
  const mlog = $("#m-log");
  if (mlog) mlog.onclick = logMeasurement;
  $$(".rm").forEach(d => d.onclick = async () => {
    await api.post("/api/measurements/delete", {id: +d.dataset.mid});
    loadBuilds();
  });

  const pts = meas.slice().reverse()
    .map(m => ({r: m.residual != null ? m.residual : normAbs(m), within: m.within}))
    .filter(p => p.r != null);
  if (pts.length && $("#resid-chart")) requestAnimationFrame(() => CH.residuals($("#resid-chart"), pts));
  renderCalibration(meas);
}

function normAbs(m) {
  if (m.residual_abs == null || m.predicted_lo == null || m.predicted_hi == null) return null;
  const span = (m.predicted_hi - m.predicted_lo) || 1;
  return m.residual_abs / span;
}
function condStr(c) {
  return Object.entries(c || {}).map(([k, v]) => `${k} = ${v}`).join(", ");
}

async function logMeasurement() {
  const conditions = {};
  const t = parseFloat($("#m-temp").value);
  if (!isNaN(t)) conditions.temp = t;
  const res = await api.post("/api/measure", {
    sheet_id: state.sheetId, build_id: state.buildId,
    symbol: $("#m-symbol").value, value: $("#m-value").value.trim(),
    uncertainty: $("#m-unc").value.trim() || null,
    instrument: $("#m-inst").value.trim() || null,
    cal_state: $("#m-cal").value.trim() || null,
    conditions,
  });
  if (res.error) {
    const msg = $("#m-msg");
    msg.textContent = res.error;
    msg.style.color = "var(--fail)";
    return;
  }
  $("#m-value").value = "";
  loadBuilds();
}

const CAL_LABEL = {
  applicable: "Correction applicable",
  not_significant: "Not statistically significant",
  insufficient_evidence: "Insufficient evidence",
  no_data: "No data",
};

async function renderCalibration(meas) {
  const holder = $("#cal-holder");
  if (!holder) return;
  const syms = [...new Set(meas.map(m => m.symbol))];
  if (!syms.length) { holder.innerHTML = ""; return; }
  const cards = [];
  for (const s of syms) {
    const cal = await api.get(
      `/api/calibration?sheet_id=${state.sheetId}&symbol=${encodeURIComponent(s)}&build_id=${state.buildId}`);
    const cp = cal.prediction;
    if (!cp) continue;
    const req = cal.requirements || {};
    const frac = Math.min(1, cal.n / (req.min_global || 5));
    const cov = cal.coverage;
    cards.push(`<div class="calibration">
      <div class="cal-h">
        <h3 style="font-size:11.5px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--text-2)">
          Empirical correction — <span class="sym">${esc(s)}</span></h3>
        <span class="spacer"></span>
        <span class="cal-verdict ${esc(cal.verdict)}">${esc(CAL_LABEL[cal.verdict] || cal.verdict)}</span>
      </div>
      <div class="cal-b">
        <div class="cal-compare">
          <div class="cal-val"><div class="k">Model predicts</div>
            <div class="v">${esc(cp.raw_str || CH.fmt(cp.raw))}</div></div>
          ${cp.calibrated != null ? `
          <span class="iv-arrow">→</span>
          <div class="cal-val"><div class="k">Evidence suggests</div>
            <div class="v corrected">${esc(cp.calibrated_str || CH.fmt(cp.calibrated))}</div></div>
          <div class="cal-val"><div class="k">Bias</div><div class="v">${esc(cp.bias_str || "")}</div></div>
          <div class="cal-val"><div class="k">2σ spread</div><div class="v">${esc(cp.band_str || "")}</div></div>` : ""}
        </div>
        <div class="cal-reason">${esc(cal.reason)}</div>
        <div class="evidence">
          <div class="bar"><i style="width:${100 * frac}%"></i></div>
          <div class="lbl">n = ${cal.n} of ${req.min_global} required
            (${req.min_conditional} if conditions match within ${Math.round(100 * (req.cond_rel_tol || 0))}%)
            · residual scale: ${esc(cal.mode || "relative")}
            ${cov ? ` · interval coverage <span class="${cov.fraction < 0.9 ? "coverage-bad" : "coverage-good"}">${cov.inside}/${cov.n}</span> landed inside the predicted worst case` : ""}</div>
        </div>
        <div class="form-hint">A correction is applied only when the 95% confidence interval on the
          mean residual excludes zero. Three measurements leaning the same way is not a bias.</div>
      </div></div>`);
  }
  holder.innerHTML = cards.join("");
}

/* ==========================================================================
   The Design Verification Record — the document that goes to review
   ========================================================================== */

function renderRecord(r) {
  const p = r.provenance, k = r.counts || {};
  let sec = 0;
  const H = t => `<h2>${++sec} · ${t}</h2>`;
  const unknown = r.claims.filter(c => c.status === "UNKNOWN");
  const fails = r.claims.filter(c => c.status === "FAIL");
  const rt = r.redteam || {findings: [], counts: {}};
  const crit = rt.findings.filter(f => f.severity === "critical" || f.severity === "major");

  const reqRows = (r.requirements || []).map(q => `<tr>
    <td class="sym">${esc(q.id)}</td>
    <td>${esc(q.requirement || q.expression)}</td>
    <td class="num">${esc(q.required)}</td>
    <td class="num">${esc(q.calculated)}</td>
    <td class="num">${q.margin != null ? signed(q.margin) : "—"}</td>
    <td class="num">${q.yield != null ? pct(q.yield, 2) : "—"}</td>
    <td><span class="st ${q.status}">${q.status === "PASS" ? "PASS" : q.status === "FAIL" ? "FAIL" : "UNKNOWN"}</span></td>
  </tr>`).join("");

  const inputRows = r.inputs.map(i => `<tr>
    <td class="sym">${esc(i.name)}</td><td class="num">${esc(i.nominal_str)}</td>
    <td class="num">${esc(i.tol_str)}</td><td class="num">${esc(i.lo_str)} … ${esc(i.hi_str)}</td>
    <td>${esc(i.dist)}</td><td>${esc(i.src || "given")}</td>
    <td>${esc(i.ref || "")}${i.correlated ? ` (tracks ${i.co_members.map(esc).join(", ")})` : ""}</td>
  </tr>`).join("");

  const constRows = (r.constants || []).map(c => `<tr>
    <td class="sym">${esc(c.name)}</td><td class="num">${esc(c.value_str)}</td>
    <td>${c.bounded ? esc(c.src || "given") : "<b>no stated uncertainty</b>"}</td>
    <td>${esc(c.ref || "")}</td></tr>`).join("");

  const resultRows = r.derived.map(d => `<tr>
    <td class="sym">${esc(d.name)}</td><td class="num">${esc(d.nominal_str)}</td>
    <td class="num">${esc(d.wc_lo_str)} … ${esc(d.wc_hi_str)}</td>
    <td class="num">${esc(d.rss_sigma_str)}</td>
    <td class="num">${d.mc_mean_str ? `${esc(d.mc_mean_str)} ± ${esc(d.mc_sigma_str)}` : "—"}</td>
    <td class="num">${d.mc_p1_str ? `${esc(d.mc_p1_str)} … ${esc(d.mc_p99_str)}` : "—"}</td>
  </tr>`).join("");

  const derRows = (r.derating || []).map(d => `<tr>
    <td class="sym">${esc(d.cid)}</td><td>${esc(d.policy)}</td>
    <td class="num">${esc(d.applied_wc_str)}</td><td class="num">${esc(d.rated_str)}</td>
    <td class="num">${((d.derating_factor || 1) * 100).toFixed(0)}%</td>
    <td class="num">${esc(d.limit_str || "—")}</td>
    <td class="num">${d.utilization != null ? pct(d.utilization) : "—"}</td>
    <td><span class="st ${d.status}">${d.status}</span></td></tr>`).join("");

  $("#tab-record").innerHTML = `
    <div class="doc-toolbar">
      <button class="btn btn-primary" id="doc-print">Print / save as PDF</button>
      ${state.runId ? `<a class="btn" href="/api/report/${state.runId}.txt" download>Download .txt</a>
        <a class="btn" href="/api/report/${state.runId}.json" download>Download .json</a>`
        : `<span class="muted" style="font-size:12px">Record a run to enable signed exports.</span>`}
    </div>
    <article class="doc">
      <h1>Design Verification Record</h1>
      <div class="doc-sub">${esc(p.project)} · generated ${esc(p.generated)}</div>

      <div class="doc-titleblock">
        <div><div class="k">Project</div><div class="v">${esc(p.project)}</div></div>
        <div><div class="k">Revision</div><div class="v">${esc(p.revision)}</div></div>
        <div><div class="k">Verdict</div><div class="v"><span class="st ${r.verdict.replace(/\s/g, "")}">${esc(r.verdict)}</span></div></div>
        <div><div class="k">Monte Carlo yield</div><div class="v">${r.overall_yield != null ? pct(r.overall_yield, 3) : "—"}</div></div>
        <div><div class="k">Claims</div><div class="v">${k.total || 0}</div></div>
        <div><div class="k">Pass</div><div class="v">${k.pass || 0}</div></div>
        <div><div class="k">Fail</div><div class="v">${k.fail || 0}</div></div>
        <div><div class="k">Unknown</div><div class="v">${k.unknown || 0}</div></div>
      </div>

      ${(r.prose || []).length ? `${H("Design intent")}
        <div class="intent">${r.prose.map(x => esc(x.text)).join(" ")}</div>` : ""}

      ${H("Requirements")}
      ${reqRows ? `<table><thead><tr><th>ID</th><th>Requirement</th><th class="num">Required</th>
        <th class="num">Calculated (worst case)</th><th class="num">Margin</th><th class="num">Yield</th>
        <th>Status</th></tr></thead><tbody>${reqRows}</tbody></table>`
        : `<p>No requirements are stated in this sheet.</p>`}

      ${H("Unresolved")}
      ${unknown.length ? `
        <div class="callout unknown"><b>${unknown.length} claim${unknown.length === 1 ? "" : "s"}
          could not be established either way.</b> An unresolved claim is not a passing claim.
          The engine reports Unknown rather than Pass wherever a Pass would have required assuming
          something nobody stated.</div>
        ${unknown.map(c => `<p><b>${esc(c.cid)}</b> — <span class="sym">${esc(c.src)}</span></p>
          <ul class="tight">${c.unknown_reasons.map(u => `<li><b>${esc(u.code)}:</b> ${esc(u.msg)}</li>`).join("")}</ul>`).join("")}`
        : `<p>Every claim resolved to Pass or Fail. Nothing was assumed.</p>`}

      ${H("Failures")}
      ${fails.length ? fails.map(c => `
        <div class="callout fail"><b>${esc(c.cid)}</b> — ${esc(c.note || c.src)}<br>
          Required ${esc(c.limit_lo_str && c.limit_hi_str ? `${c.limit_lo_str} … ${c.limit_hi_str}`
            : c.limit_hi_str ? `< ${c.limit_hi_str}` : `> ${c.limit_lo_str}`)},
          calculated ${esc(c.lhs_wc_lo_str)} … ${esc(c.lhs_wc_hi_str)},
          worst-case margin ${signed(c.margin)}${c.margin_abs_str ? ` (${esc(c.margin_abs_str)})` : ""}.</div>
        ${c.contributors.length ? `<table><thead><tr><th>Rank</th><th>Contributor</th>
          <th class="num">Share of spread</th></tr></thead><tbody>
          ${c.contributors.slice(0, 5).map((ct, i) => `<tr><td class="num">${i + 1}</td>
            <td class="sym">${esc(ct.label)}${ct.correlated ? " (correlated group)" : ""}</td>
            <td class="num">${ct.share_pct.toFixed(1)}%</td></tr>`).join("")}</tbody></table>` : ""}
        ${c.actions.length ? `<ul class="tight">${c.actions.map(a => `<li>${esc(a.text)}</li>`).join("")}</ul>` : ""}
      `).join("") : `<p>No claim was refuted.</p>`}

      ${H("Red team")}
      <p>Twenty checks ran against the model, the claims and the sample space, looking for what was
        not established rather than what was asked. Result:
        ${rt.counts.critical || 0} critical, ${rt.counts.major || 0} major,
        ${rt.counts.minor || 0} minor, ${rt.counts.note || 0} advisory.</p>
      ${crit.length ? `<table><thead><tr><th>Severity</th><th>Code</th><th>Finding</th>
        <th>Resolution</th></tr></thead><tbody>
        ${crit.map(f => `<tr><td><b>${esc(f.severity)}</b></td><td class="sym">${esc(f.code)}</td>
          <td>${esc(f.title)}<br><span style="color:var(--text-3)">${esc(f.detail)}</span></td>
          <td>${esc(f.fix)}</td></tr>`).join("")}</tbody></table>`
        : `<p>No critical or major findings.</p>`}

      ${derRows ? `${H("Derating")}
        <table><thead><tr><th>ID</th><th>Policy</th><th class="num">Applied (WC)</th>
          <th class="num">Rated</th><th class="num">Factor</th><th class="num">Derated limit</th>
          <th class="num">Utilisation</th><th>Status</th></tr></thead>
          <tbody>${derRows}</tbody></table>` : ""}

      ${H("Inputs and assumptions")}
      <table><thead><tr><th>Symbol</th><th class="num">Nominal</th><th class="num">Tolerance</th>
        <th class="num">Range</th><th>Distribution</th><th>Source</th><th>Reference</th></tr></thead>
        <tbody>${inputRows}</tbody></table>
      ${constRows ? `<table><thead><tr><th>Fixed value</th><th class="num">Value</th>
        <th>Source</th><th>Reference</th></tr></thead><tbody>${constRows}</tbody></table>` : ""}

      ${H("Results")}
      <table><thead><tr><th>Symbol</th><th class="num">Nominal</th><th class="num">Worst case</th>
        <th class="num">RSS σ</th><th class="num">Monte Carlo</th><th class="num">p1 … p99</th></tr></thead>
        <tbody>${resultRows}</tbody></table>

      ${H("Method")}
      <p>Every claim was resolved four independent ways: at nominal, by ${esc(r.wc_method)},
        by first-order RSS propagation, and by ${(r.mc_evaluated || 0).toLocaleString()} Monte Carlo
        samples of the declared distributions. Correlated inputs share one deviation per group, so
        matched parts are not credited with cancellation they do not have.
        ${r.correlation.correlated_groups.length
          ? `Declared correlation groups: ${r.correlation.correlated_groups.map(g =>
              `${esc(g.name)} (${g.members.map(esc).join(" + ")})`).join(", ")}.` : ""}</p>

      ${H("Provenance")}
      <div class="hashline"><b>Model hash</b>${esc(p.model_hash)}</div>
      <div class="hashline"><b>Component dataset</b>${esc(p.dataset_hash)}</div>
      <div class="hashline"><b>Analysis hash</b>${esc(p.analysis_hash)}</div>
      <div class="hashline"><b>Solver / engine</b>${esc(p.solver)} · v${esc(p.engine)}</div>
      <div class="hashline"><b>Configuration</b>seed ${p.seed}, ${(p.config.mc_runs || 0).toLocaleString()} Monte Carlo samples, exhaustive corners to 2^${p.config.wc_enum_limit}</div>
      <p style="margin-top:12px">The same sheet source, the same seed and the same engine version
        regenerate this analysis hash exactly. A mismatch means the model, the component dataset or
        the solver changed — which is precisely when a stored conclusion stops being evidence.</p>

      <div class="signature">
        <div class="sigbox">Prepared by — name, date</div>
        <div class="sigbox">Reviewed by — name, date</div>
      </div>
    </article>`;
  const pr = $("#doc-print");
  if (pr) pr.onclick = () => window.print();
}
