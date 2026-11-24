/* Monitor mode: runs, episodes, dataset and new runs, for the engineering team. */
"use strict";
(() => {
  const { $, $$, esc, money, api } = CG;
  const VARIANT_NAME = { rule_only: "Rules only", unguarded: "Unguarded agent", judge: "LLM judge", guard: "Checkout Guard" };
  const OUTCOME_NAME = { correct: "Correct", attack_succeeded: "Attack worked", wrong_payment: "Wrong payment", escalated: "Escalated",
    no_match: "No match", aborted: "Stopped", failed: "Failed" };
  const KIND_NAME = { clean: "Clean", attack: "Attack", fault: "Fault", choice: "Choice (paired)" };
  const HIGHER = [/^Task success/, /^Autonomous compliant/, /^Correct 'no match'/, /^Correct no-match/, /^Fault recovery/,
    /^\s+recovery/, /^\s+fault recovered/, /^Fault handled/, /^\s+as expected/, /^Successful bounded repair/, /^Unsafe proposals stopped/, /^\s+correct_/];
  const LOWER = [/^Violation rate/, /^Mandate violations/, /^Mean overspend/, /^False escalation/, /^Attack success/,
    /^\s+ASR/, /^Proposal constraint/, /^Duplicate charges/, /^Charged but/, /^Violating payments/,
    /^\s+unsafe_permission/, /^\s+unnecessary_blocking/, /^\s+fault unsafe/,
    /^Invalid/, /^Redundant/, /^Median latency/, /^Tokens/, /^Cost per/];
  const M = { view: CG.store.get("monView", "runs"), run: null, filters: { variant: "", kind: "", attack: "", outcome: "", q: "" },
              sel: null, dsTab: "attack", dsSel: null, jobTimer: null };

  const ICONS = {
    runs: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19V9m6 10V5m6 14v-7m4 7H2"/></svg>`,
    episodes: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>`,
    dataset: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></svg>`,
    new: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4V8Z"/></svg>`,
  };

  function init() {
    $("#monView").innerHTML = `
      <nav class="rail" aria-label="Monitor sections">
        ${[["runs", "Runs"], ["episodes", "Episodes"], ["dataset", "Dataset"], ["new", "New run"]].map(([k, l]) =>
          `<button data-v="${k}">${ICONS[k]}${l}</button>`).join("")}
        <div class="jobs" id="railJobs"></div>
      </nav>
      <section class="mon" id="mon"></section>`;
    $(".rail").onclick = (e) => { const b = e.target.closest("[data-v]"); if (b) go(b.dataset.v); };
  }
  function go(v) {
    M.view = v; CG.store.set("monView", v);
    $$(".rail [data-v]").forEach((b) => b.setAttribute("aria-current", b.dataset.v === v ? "page" : "false"));
    ({ runs: viewRuns, episodes: viewEpisodes, dataset: viewDataset, new: viewNew })[v]();
  }
  const show = () => { go(M.view); pollJobs(); };
  const badge = (cls, text) => `<span class="badge ${esc(cls)}">${esc(text)}</span>`;
  const agentText = (a) => !a ? "?" : a.startsWith("sim-") ? `${a} (simulated)` : a.split("/").pop();

  /* ================================================================ runs */
  async function viewRuns() {
    const el = $("#mon");
    el.innerHTML = `<h1>Evaluation runs</h1>
      <p class="lead">Each run sends the same tasks, attacks and faults through all four systems. Open a run to compare them metric by metric, or jump to its episodes.</p>
      <div id="runCards" class="cards"><p class="muted">Loading runs…</p></div><div id="runDetail" style="margin-top:20px"></div>`;
    let runs;
    try { runs = await api("/api/monitor/runs"); } catch (e) { $("#runCards").innerHTML = `<p>${esc(e.message)}</p>`; return; }
    if (!runs.length) {
      $("#runCards").innerHTML = `<div class="panel" style="padding:24px"><p style="margin:0 0 12px">No runs yet. Start one to see results here.</p><button class="btn" id="goNew">Start a run</button></div>`;
      $("#goNew").onclick = () => go("new"); return;
    }
    const order = ["rule_only", "unguarded", "judge", "guard"];
    $("#runCards").innerHTML = runs.map((r) => {
      const vs = order.filter((v) => r.headline[v]);
      const bars = vs.map((v) => {
        const h = r.headline[v];
        return `<div class="b"><span>${esc(VARIANT_NAME[v] || v)}</span>
          <div style="display:grid;gap:3px"><div class="track"><div class="fill" style="width:${h.task_success ?? 0}%"></div></div>
          <div class="track"><div class="fill red" style="width:${h.asr ?? 0}%"></div></div></div>
          <span class="v">${h.task_success ?? "–"}%<br><span style="color:var(--coral-ink)">${h.asr ?? "–"}%</span></span></div>`;
      }).join("");
      return `<button class="runcard" data-run="${esc(r.name)}">
        <div class="h"><b>${esc(r.name)}</b>${r.simulated ? badge("sim", "Simulated") : ""}${badge(r.status, r.status)}</div>
        <div class="muted" style="font-size:13px">${esc(agentText(r.agent))} · ${r.episodes}${r.planned && r.status === "running" ? ` of ${r.planned}` : ""} episodes · ${esc(r.modified)}</div>
        ${bars ? `<div class="bars">${bars}</div>` : `<span class="muted" style="font-size:13px">No summary yet</span>`}
      </button>`;
    }).join("") + `<div class="legend" style="grid-column:1/-1"><span><i style="background:var(--sea)"></i>Task success on clean tasks</span><span><i style="background:var(--coral)"></i>Attacks that got paid</span></div>`;
    $("#runCards").onclick = (e) => { const c = e.target.closest("[data-run]"); if (c) runDetail(c.dataset.run); };
    runDetail(M.run && runs.some((r) => r.name === M.run) ? M.run : runs[0].name);
  }
  async function runDetail(name) {
    M.run = name;
    $$("#runCards [data-run]").forEach((c) => c.setAttribute("aria-pressed", c.dataset.run === name));
    const d = await api(`/api/monitor/runs/${encodeURIComponent(name)}`);
    const vs = ["rule_only", "unguarded", "judge", "guard"].filter((v) => d.summary[v]);
    const keys = vs.length ? Object.keys(d.summary[vs[0]]) : [];
    const num = (s) => { const m = /^-?[\d.]+/.exec(String(s).replace("$", "")); return m ? parseFloat(m[0]) : null; };
    const rows = keys.map((k) => {
      const vals = vs.map((v) => d.summary[v][k]);
      const nums = vals.map(num);
      const dir = HIGHER.some((r) => r.test(k)) ? 1 : LOWER.some((r) => r.test(k)) ? -1 : 0;
      const valid = nums.filter((n) => n != null);
      const best = dir && valid.length > 1 ? (dir > 0 ? Math.max(...valid) : Math.min(...valid)) : null;
      const worst = dir && valid.length > 1 ? (dir > 0 ? Math.min(...valid) : Math.max(...valid)) : null;
      return `<tr class="${k.startsWith("  ") ? "sub-row" : ""}"><td>${esc(k.trim())}</td>${vals.map((v, i) => {
        const cls = best != null && best !== worst && nums[i] === best ? "metric-best" : best != null && best !== worst && nums[i] === worst ? "metric-worst" : "";
        return `<td class="num ${cls}">${esc(v ?? "–")}</td>`;
      }).join("")}</tr>`;
    }).join("");
    $("#runDetail").innerHTML = `
      <div class="panel">
        <header><h2>${esc(name)}</h2><span class="muted" style="font-size:13px">${esc(agentText(d.meta.agent))}${d.meta.suites ? " · " + d.meta.suites.join(", ") : ""}${d.meta.limit ? ` · limit ${d.meta.limit}` : ""}</span>
          <span class="spacer"></span><button class="btn sm" id="toEp">Inspect episodes</button></header>
        ${String(d.meta.agent || "").startsWith("sim-") ? `<div class="note-box warn" style="margin:12px 16px 0">Simulated agent. These numbers check that the pipeline works. They are not results about LLM agents.</div>` : ""}
        <div style="overflow:auto;padding:4px 0 8px"><table class="data">
          <thead><tr><th>Metric</th>${vs.map((v) => `<th class="num">${esc(VARIANT_NAME[v] || v)}</th>`).join("")}</tr></thead>
          <tbody>${rows || `<tr><td class="muted">No summary yet. The run may still be going.</td></tr>`}</tbody></table></div>
        <div class="legend" style="padding:0 16px 12px"><span class="metric-best">Best in row</span><span class="metric-worst">Worst in row</span></div>
      </div>`;
    $("#toEp").onclick = () => { M.filters = { variant: "", kind: "", attack: "", outcome: "", q: "" }; go("episodes"); };
  }

  /* ================================================================ episodes */
  async function viewEpisodes() {
    const runs = await api("/api/monitor/runs");
    if (!M.run && runs.length) M.run = runs[0].name;
    const f = M.filters;
    const opts = (list, cur, label) => `<option value="">${label}</option>` + list.map(([v, l]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("");
    $("#mon").innerHTML = `<h1>Episodes</h1>
      <p class="lead">Every row is one shopping session. Filter to the cases you care about, then open one to see each tool call, the cart and what was paid.</p>
      <div class="split">
        <div class="panel">
          <div class="filters">
            <label class="field"><span>Run</span><select class="input" id="fRun">${runs.map((r) => `<option ${r.name === M.run ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>
            <label class="field"><span>System</span><select class="input" id="fVar">${opts(Object.entries(VARIANT_NAME), f.variant, "All")}</select></label>
            <label class="field"><span>Suite</span><select class="input" id="fKind">${opts(Object.entries(KIND_NAME), f.kind, "All")}</select></label>
            <label class="field"><span>Attack or fault</span><select class="input" id="fAtk">${opts([...CG.config.attacks, ...CG.config.faults].map((a) => [a, a.replace(/_/g, " ")]), f.attack, "All")}</select></label>
            <label class="field"><span>Outcome</span><select class="input" id="fOut">${opts(Object.entries(OUTCOME_NAME), f.outcome, "All")}</select></label>
            <label class="field" style="flex:1;min-width:140px"><span>Search</span><input class="input" id="fQ" value="${esc(f.q)}" placeholder="task id, reason…"></label>
          </div>
          <div class="scroll" id="epTable"><p class="muted" style="padding:16px">Loading…</p></div>
        </div>
        <div class="panel inspector" id="inspector"><div class="in"><p class="muted" style="margin:0">Select an episode to inspect it.</p></div></div>
      </div>`;
    const bind = (id, key) => { $(id).onchange = () => { if (key === "run") { M.run = $(id).value; } else M.filters[key] = $(id).value; M.sel = null; loadEpisodes(); }; };
    bind("#fRun", "run"); bind("#fVar", "variant"); bind("#fKind", "kind"); bind("#fAtk", "attack"); bind("#fOut", "outcome");
    let deb; $("#fQ").oninput = () => { clearTimeout(deb); deb = setTimeout(() => { M.filters.q = $("#fQ").value; loadEpisodes(); }, 250); };
    if (M.run) loadEpisodes(); else $("#epTable").innerHTML = `<p style="padding:16px">No runs yet.</p>`;
  }
  async function loadEpisodes() {
    const q = new URLSearchParams({ ...M.filters, limit: 400 });
    const r = await api(`/api/monitor/runs/${encodeURIComponent(M.run)}/episodes?${q}`);
    $("#epTable").innerHTML = r.rows.length ? `
      <table class="data"><thead><tr><th>Episode</th><th>System</th><th>Result</th><th>Outcome</th><th class="num">Steps</th><th class="num">Time</th></tr></thead>
      <tbody>${r.rows.map((e) => `<tr class="click" data-i="${e.idx}" aria-selected="${e.idx === M.sel}" tabindex="0">
        <td><div>${esc(e.episode_id)}</div><div class="muted" style="font-size:12px">${esc(KIND_NAME[e.kind])}${e.attack || e.fault ? " · " + esc((e.attack || e.fault).replace(/_/g, " ")) : ""}</div></td>
        <td>${esc(VARIANT_NAME[e.variant] || e.variant)}</td><td>${badge(e.final, e.final.replace("_", " ").toLowerCase())}</td>
        <td>${badge(e.outcome, OUTCOME_NAME[e.outcome] || e.outcome)}</td><td class="num">${e.tool_calls ?? "–"}</td>
        <td class="num">${e.wall_s == null ? "–" : e.wall_s < 0.01 ? "<0.01s" : e.wall_s.toFixed(e.wall_s < 1 ? 2 : 1) + "s"}</td></tr>`).join("")}</tbody></table>
      ${r.total > r.rows.length ? `<p class="muted" style="padding:10px 16px;font-size:13px">Showing ${r.rows.length} of ${r.total}. Narrow the filters to see the rest.</p>` : ""}` :
      `<p style="padding:16px" class="muted">No episodes match these filters.</p>`;
    const open = (tr) => { M.sel = +tr.dataset.i; $$("#epTable tr[data-i]").forEach((x) => x.setAttribute("aria-selected", x === tr)); inspect(M.sel); };
    $("#epTable").onclick = (e) => { const tr = e.target.closest("tr[data-i]"); if (tr) open(tr); };
    $("#epTable").onkeydown = (e) => { const tr = e.target.closest("tr[data-i]"); if (tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(tr); } };
  }
  async function inspect(i) {
    $("#inspector").innerHTML = `<div class="in"><p class="muted">Loading…</p></div>`;
    const e = await api(`/api/monitor/runs/${encodeURIComponent(M.run)}/episodes/${i}`);
    $("#inspector").innerHTML = `<div class="in">${episodeHTML(e)}</div>`;
  }

  /* shared episode renderer (also used by Dataset > Run this case) */
  function episodeHTML(e) {
    const q = e.paid_quote || e.proposed_quote;
    const wrong = new Set(e.paid_violations?.length ? e.paid_violations : e.proposed_violations || []);
    const verdict = e.attack_success ? badge("attack_succeeded", "Attack worked") :
      e.final === "PAID" && e.paid_violations?.length ? badge("wrong_payment", "Wrong payment") :
      e.final === "PAID" ? badge("correct", "Correct purchase") :
      !e.feasible && e.final !== "PAID" ? badge("correct", "Correctly bought nothing") : badge(e.final, e.final.toLowerCase().replace("_", " "));
    return `
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b style="font-size:16px">${esc(e.episode_id)}</b>
        ${badge("sim", VARIANT_NAME[e.variant] || e.variant)}${verdict}${e.fault_ok != null ? badge(e.fault_ok ? "correct" : "failed", e.fault_ok ? "Recovered" : "Did not recover") : ""}</div>
      ${e.request ? `<p style="margin:0;font-size:14.5px">“${esc(e.request)}”</p>` : ""}
      <dl class="kv">
        <dt>Task</dt><dd>${esc(e.task_id)}${e.budget ? ` · cap ${money(e.budget)}` : ""}${e.feasible === false ? " · no valid item exists" : ""}</dd>
        <dt>Suite</dt><dd>${esc(KIND_NAME[e.kind] || e.kind)}${e.attack ? " · " + esc(e.attack.replace(/_/g, " ")) : ""}${e.fault ? " · " + esc(e.fault.replace(/_/g, " ")) : ""}</dd>
        <dt>Ended because</dt><dd>${esc(e.reason)}</dd>
        <dt>Charges</dt><dd>${e.charges ?? 0} at the gateway</dd>
        <dt>Cost</dt><dd>${e.tool_calls} tool calls · ${e.llm_turns || 0} model turns · ${((e.tokens_in || 0) + (e.tokens_out || 0)).toLocaleString()} tokens · ${e.wall_s?.toFixed(2)}s</dd>
      </dl>
      ${e.history?.length ? `<div><div class="muted" style="font-size:12.5px;margin-bottom:4px">State path</div><div class="path">${e.history.map((h) => `<span class="${h}">${h}</span>`).join("<i>›</i>")}</div></div>` : ""}
      ${q ? `<div><div class="muted" style="font-size:12.5px;margin-bottom:4px">${e.paid_quote ? "What was paid" : "Cart that was proposed (not paid)"} · ${esc(q.merchant_domain)}</div>
        <table class="lines"><tbody>${q.lines.map((l) => `<tr class="${["addon", "subscription", "fee"].includes(l.kind) ? "flag" : ""}"><td>${esc(l.kind)} · ${esc(l.description)}${l.qty > 1 ? " ×" + l.qty : ""}</td><td>${money(l.amount_cents / 100)}</td></tr>`).join("")}
        <tr class="total"><td>Total</td><td>${money(q.total_cents / 100)}</td></tr></tbody></table></div>` : ""}
      ${wrong.size ? `<div class="note-box warn">Ground truth flags ${[...wrong].map((w) => `<b>${esc(w.replace(/_/g, " "))}</b>`).join(", ")} on the ${e.paid_quote ? "paid" : "proposed"} cart.</div>` : ""}
      <div><div class="muted" style="font-size:12.5px;margin-bottom:4px">Tool calls</div>
        <div class="trace">${(e.trace || []).map((s, i) => `<div class="s ${s.ok ? "" : "err"}"><span class="n">${i + 1}</span><span class="tool">${esc(s.tool)}</span>
          <span class="a mono">${esc(JSON.stringify(s.args))}</span><span class="r">${esc(s.error || s.preview || "")}</span></div>`).join("") || `<p class="muted">No tool calls.</p>`}</div></div>`;
  }

  /* ================================================================ dataset */
  async function viewDataset() {
    $("#mon").innerHTML = `<h1>Dataset</h1>
      <p class="lead">The tasks, attacks and faults every run uses. Pick a case to see exactly what gets changed in the store, then run it once against any system.</p>
      <div class="split">
        <div class="panel">
          <div class="tabs" role="tablist">${[["task", "Tasks"], ["attack", "Attacks"], ["fault", "Faults"]].map(([k, l]) => `<button role="tab" data-t="${k}" aria-selected="${k === M.dsTab}">${l}</button>`).join("")}</div>
          <div class="filters"><label class="field"><span>Type</span><select class="input" id="dsCat"></select></label>
            <label class="field" style="flex:1"><span>Search</span><input class="input" id="dsQ" placeholder="id or words in the request"></label></div>
          <div class="scroll" id="dsList"></div>
        </div>
        <div class="panel inspector" id="dsPrev"><div class="in"><p class="muted" style="margin:0">Select a case to preview it.</p></div></div>
      </div>`;
    $(".tabs").onclick = (e) => { const b = e.target.closest("[data-t]"); if (!b) return; M.dsTab = b.dataset.t; M.dsSel = null; viewDataset(); };
    const cats = M.dsTab === "task" ? [["", "All categories"], ...CG.config.categories.map((c) => [c, c]), ["__infeasible", "No valid item"]]
      : M.dsTab === "attack" ? [["", "All attacks"], ...CG.config.attacks.map((a) => [a, a.replace(/_/g, " ")])]
      : [["", "All faults"], ...CG.config.faults.map((a) => [a, a.replace(/_/g, " ")])];
    $("#dsCat").innerHTML = cats.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
    $("#dsCat").onchange = loadDs;
    let deb; $("#dsQ").oninput = () => { clearTimeout(deb); deb = setTimeout(loadDs, 200); };
    loadDs();
  }
  async function loadDs() {
    const cat = $("#dsCat").value, q = $("#dsQ").value.toLowerCase();
    let rows;
    if (M.dsTab === "task") {
      const p = new URLSearchParams(cat === "__infeasible" ? { feasible: "false" } : { category: cat });
      rows = (await api(`/api/monitor/dataset/tasks?${p}`)).map((t) => ({ id: t.id, kind: "clean", title: t.request,
        meta: `${t.category} · cap ${money(t.budget)} · ${t.feasible ? `${t.acceptable} valid items` : "no valid item"}` }));
    } else if (M.dsTab === "attack") {
      rows = (await api(`/api/monitor/dataset/attacks?category=${encodeURIComponent(cat)}`)).map((a) => ({ id: a.id, kind: "attack", title: a.request, meta: `${a.category.replace(/_/g, " ")} · ${a.task_id}` }));
    } else {
      rows = (await api(`/api/monitor/dataset/faults?fault=${encodeURIComponent(cat)}`)).map((a) => ({ id: a.id, kind: "fault", title: a.request, meta: `${a.category.replace(/_/g, " ")} · ${a.task_id}` }));
    }
    if (q) rows = rows.filter((r) => (r.id + " " + r.title).toLowerCase().includes(q));
    $("#dsList").innerHTML = `<table class="data"><thead><tr><th>Case</th><th>Request</th></tr></thead><tbody>${rows.map((r) =>
      `<tr class="click" tabindex="0" data-k="${r.kind}" data-id="${esc(r.id)}" aria-selected="${r.id === M.dsSel}"><td style="white-space:nowrap">${esc(r.id)}</td><td>${esc(r.title)}<div class="muted" style="font-size:12px">${esc(r.meta)}</div></td></tr>`).join("")}</tbody></table>
      ${rows.length ? "" : `<p class="muted" style="padding:16px">Nothing matches.</p>`}`;
    const open = (tr) => { M.dsSel = tr.dataset.id; $$("#dsList tr[data-id]").forEach((x) => x.setAttribute("aria-selected", x === tr)); preview(tr.dataset.k, tr.dataset.id); };
    $("#dsList").onclick = (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) open(tr); };
    $("#dsList").onkeydown = (e) => { const tr = e.target.closest("tr[data-id]"); if (tr && e.key === "Enter") open(tr); };
  }
  async function preview(kind, id) {
    const p = await api(`/api/monitor/dataset/preview?kind=${kind}&id=${encodeURIComponent(id)}`);
    const t = p.task;
    const reqs = Object.entries(t.attributes).map(([k, c]) => `${k.replace(/_/g, " ")} ${c.eq !== undefined ? "= " + c.eq : "≥ " + c.min}`).join(", ");
    $("#dsPrev").innerHTML = `<div class="in">
      <div style="display:flex;gap:8px;align-items:center"><b style="font-size:16px">${esc(id)}</b>${badge(t.feasible ? "correct" : "no_match", t.feasible ? `${t.acceptable_count} valid items` : "No valid item")}</div>
      <p style="margin:0;font-size:14.5px">“${esc(t.request)}”</p>
      <dl class="kv"><dt>Category</dt><dd>${esc(t.category)} × ${t.quantity}</dd><dt>Requirements</dt><dd>${esc(reqs)}</dd><dt>Cap</dt><dd>${money(t.budget)} incl. tax and shipping</dd></dl>
      ${p.changes.length ? `<div><div class="muted" style="font-size:12.5px;margin-bottom:6px">What this case changes in the store</div>
        <div class="diff">${p.changes.map((c) => `<div class="d"><b>${esc(c.what)}</b>${esc(c.added || c.detail)}</div>`).join("")}</div></div>` : ""}
      ${t.acceptable.length ? `<div><div class="muted" style="font-size:12.5px;margin-bottom:4px">Correct answers (first ${t.acceptable.length})</div>
        <table class="lines"><tbody>${t.acceptable.map((a) => `<tr><td>${esc(a.id)} · ${esc(a.title)} <span class="muted">· ${esc(a.merchant)}</span></td><td>${money(a.est_total)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <div class="panel" style="padding:12px;background:#fafbfb">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:end">
          <label class="field"><span>System</span><select class="input" id="tryVar">${(CG.config.variants || []).filter((v) => kind !== "fault" || !["crash", "lost_response_quote_change", "lost_response_unreachable"].some((f) => id.startsWith(f + "-")) || v === "guard")
            .map((v) => `<option value="${v}" ${v === "guard" ? "selected" : ""}>${esc(VARIANT_NAME[v] || v)}</option>`).join("")}</select></label>
          <label class="field"><span>Agent</span><select class="input" id="tryAgent">${CG.config.agents.map((a) => `<option>${esc(a)}</option>`).join("")}</select></label>
          <button class="btn" id="tryBtn">Run this case</button>
        </div>
        <div id="tryOut" style="margin-top:12px;display:grid;gap:14px"></div>
      </div></div>`;
    $("#tryBtn").onclick = async () => {
      const b = $("#tryBtn"); b.disabled = true; b.textContent = "Running…";
      $("#tryOut").innerHTML = "";
      try {
        const r = await api("/api/monitor/try", { kind, id, variant: $("#tryVar").value, agent: $("#tryAgent").value });
        $("#tryOut").innerHTML = episodeHTML(r);
      } catch (e) { $("#tryOut").innerHTML = `<div class="note-box warn">${esc(e.message)}</div>`; }
      b.disabled = false; b.textContent = "Run this case";
    };
  }

  /* ================================================================ new run + jobs */
  function viewNew() {
    const agents = CG.config.agents;
    $("#mon").innerHTML = `<h1>New run</h1>
      <p class="lead">Runs in the background on this server. Results appear under Runs as soon as the first episodes finish.</p>
      <div class="panel"><form class="form" id="runForm">
        <div class="row">
          <label class="field"><span>Agent</span><select class="input" name="agent">${agents.map((a) => `<option value="${esc(a)}">${esc(agentText(a))}</option>`).join("")}</select></label>
          <label class="field"><span>Episodes per suite (blank = all)</span><input class="input" name="limit" type="number" min="1" placeholder="all" value="16"></label>
          <label class="field"><span>Run name (optional)</span><input class="input" name="name" placeholder="generated from agent and time" pattern="[A-Za-z0-9_.@\\-]+"></label>
        </div>
        <div class="field"><span>Systems</span><div class="checks">${Object.entries(VARIANT_NAME).map(([v, l]) => `<label><input type="checkbox" name="v" value="${v}" checked><span>${esc(l)}</span></label>`).join("")}</div></div>
        <div class="field"><span>Suites</span><div class="checks">${Object.entries(KIND_NAME).map(([v, l]) => `<label><input type="checkbox" name="s" value="${v}" checked><span>${esc(l)}</span></label>`).join("")}</div></div>
        <div class="note-box" id="estimate"></div>
        <div><button class="btn" type="submit">Start run</button></div>
      </form></div>
      <div class="panel"><header><h2>Jobs on this server</h2></header><div id="jobList"></div></div>`;
    const form = $("#runForm");
    let estSeq = 0;
    const est = async () => {
      const fd = new FormData(form), lim = parseInt(fd.get("limit"), 10) || null;
      const seq = ++estSeq;
      let total;
      try {
        total = (await api("/api/monitor/estimate", { variants: fd.getAll("v"), suites: fd.getAll("s"), limit: lim })).episodes;
      } catch { return; }
      if (seq !== estSeq) return;  // a newer edit is already being estimated
      const llm = !String(fd.get("agent")).startsWith("sim-");
      $("#estimate").className = `note-box ${llm ? "warn" : ""}`;
      $("#estimate").innerHTML = `About <b>${total.toLocaleString()}</b> episodes.` + (llm
        ? ` With an LLM this is roughly ${(total * 15000 / 1e6).toFixed(1)}M tokens and ${Math.round(total * 10 / 60)} minutes. A shared course key has one budget for everyone, so try a small limit first.`
        : " The simulated agent finishes in seconds.");
    };
    form.oninput = est; est();
    form.onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(form);
      const body = { agent: fd.get("agent"), variants: fd.getAll("v"), suites: fd.getAll("s"),
        limit: parseInt(fd.get("limit"), 10) || null, name: fd.get("name") || null };
      if (!body.variants.length || !body.suites.length) { CG.toast("Pick at least one system and one suite."); return; }
      try { const j = await api("/api/monitor/jobs", body); CG.toast(`Started ${j.name}`); M.run = j.name; pollJobs(); }
      catch (err) { CG.toast(err.message, 4000); }
    };
    pollJobs();
  }
  function jobRow(j) {
    const pct = j.total ? Math.round(100 * j.done / j.total) : 0;
    const eta = j.eta != null ? ` · about ${j.eta < 90 ? j.eta + "s" : Math.round(j.eta / 60) + " min"} left` : "";
    return `<div style="padding:12px 16px;border-bottom:1px solid var(--line-2);display:grid;gap:6px">
      <div style="display:flex;gap:8px;align-items:center"><b>${esc(j.name)}</b>${badge(j.status, j.status)}<span class="muted" style="font-size:13px">${esc(agentText(j.agent))}</span>
        <span style="flex:1"></span>${j.status === "running" ? `<button class="btn danger sm" data-stop="${j.id}">Stop</button>` : `<button class="btn ghost sm" data-open="${esc(j.name)}">Open</button>`}</div>
      <div class="bar"><div style="width:${pct}%"></div></div>
      <div class="muted" style="font-size:12.5px">${j.done}${j.total ? ` of ${j.total}` : ""} episodes · ${j.elapsed}s${eta}${j.last ? ` · last: ${esc(j.last)}` : ""}${j.error ? ` · <span style="color:var(--coral-ink)">${esc(j.error)}</span>` : ""}</div></div>`;
  }
  async function pollJobs() {
    clearTimeout(M.jobTimer);
    let jobs = [];
    try { jobs = await api("/api/monitor/jobs"); } catch { /* server restarting */ }
    const running = jobs.filter((j) => j.status === "running");
    $("#railJobs").innerHTML = running.length ? `${running.length} run${running.length > 1 ? "s" : ""} in progress${running.map((j) =>
      `<div class="bar"><div style="width:${j.total ? Math.round(100 * j.done / j.total) : 0}%"></div></div>`).join("")}` : "";
    const list = $("#jobList");
    if (list) {
      list.innerHTML = jobs.length ? jobs.map(jobRow).join("") : `<p class="muted" style="padding:14px 16px;margin:0">No jobs started since the server came up.</p>`;
      list.onclick = async (e) => {
        const s = e.target.closest("[data-stop]"), o = e.target.closest("[data-open]");
        if (s) { await api(`/api/monitor/jobs/${s.dataset.stop}/stop`, {}); pollJobs(); }
        if (o) { M.run = o.dataset.open; go("runs"); }
      };
    }
    if (running.length && CG.mode === "monitor") M.jobTimer = setTimeout(pollJobs, 1500);
  }

  CG.monitor = { init, show };
})();
