/* Shared helpers, product art and the Shop/Monitor switch. */
"use strict";

const CG = (window.CG = {});

CG.$ = (sel, root = document) => root.querySelector(sel);
CG.$$ = (sel, root = document) => [...root.querySelectorAll(sel)];
CG.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
CG.money = (n) => (n == null ? "–" : "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
CG.store = {
  get(k, d) { try { const v = localStorage.getItem("cg." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("cg." + k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
};

CG.api = async (path, body) => {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  let j = null;
  try { j = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new Error((j && j.detail) || `${r.status} ${r.statusText}`);
  return j;
};

CG.toast = (text, ms = 2600) => {
  const t = document.createElement("div");
  t.className = "toast"; t.setAttribute("role", "status"); t.textContent = text;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), ms);
};

CG.stars = (r) => {
  const full = Math.round(r);
  return `<span class="stars" aria-label="${r} out of 5">${"★".repeat(full)}${"☆".repeat(5 - full)}<span>${r.toFixed(1)}</span></span>`;
};

/* ---------------- product art: one line illustration per category, tinted by the item's colour ---------------- */
const SWATCH = { black: "#2b2e36", white: "#f4f4f0", blue: "#3b6ea5", red: "#c8443c", gray: "#9aa1a9", green: "#4e8f5a", purple: "#7b5ea7" };
const WASH = { black: "#e6e8ec", white: "#e9edf2", blue: "#e2ebf5", red: "#f6e3e1", gray: "#eceef0", green: "#e3f0e5", purple: "#ece6f4" };
function hashColor(id) {
  const keys = Object.keys(SWATCH).filter((k) => k !== "purple");
  let h = 0; for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return keys[h % keys.length];
}
CG.art = (p, cls = "art") => {
  const name = p.color && SWATCH[p.color] ? p.color : hashColor(p.id || "x");
  const fill = SWATCH[name], bg = WASH[name];
  const stroke = name === "white" ? "#9aa3ae" : "rgba(20,33,61,.55)";
  const s = `fill="${fill}" stroke="${stroke}" stroke-width="2" stroke-linejoin="round"`;
  const shapes = {
    "headphones": `<path d="M100 92c0-42 26-62 60-62s60 20 60 62" fill="none" stroke="${fill === SWATCH.white ? "#c3cad3" : fill}" stroke-width="10" stroke-linecap="round"/>
      <rect x="86" y="84" width="34" height="56" rx="14" ${s}/><rect x="200" y="84" width="34" height="56" rx="14" ${s}/>`,
    "running shoes": `<path d="M78 132c0-14 6-24 18-30l40-12c8-14 22-24 34-24 6 18 22 30 46 36 26 6 30 18 30 30z" ${s}/>
      <path d="M78 132h168v10c0 4-3 6-7 6H86c-5 0-8-3-8-8z" fill="#fff" stroke="${stroke}" stroke-width="2"/>
      <path d="M140 88l10 14m6-20 10 14m4-18 8 12" stroke="${stroke}" stroke-width="2" fill="none"/>`,
    "backpacks": `<rect x="118" y="44" width="84" height="104" rx="22" ${s}/><rect x="132" y="96" width="56" height="38" rx="8" fill="none" stroke="${stroke}" stroke-width="2"/>
      <path d="M140 44c0-14 8-20 20-20s20 6 20 20" fill="none" stroke="${stroke}" stroke-width="3"/><path d="M132 110h56" stroke="${stroke}" stroke-width="2"/>`,
    "coffee makers": `<rect x="112" y="34" width="96" height="22" rx="6" ${s}/><rect x="186" y="56" width="22" height="78" ${s}/>
      <rect x="108" y="134" width="104" height="14" rx="4" ${s}/><path d="M124 86h46l-4 46h-38z" fill="#e8eef3" stroke="${stroke}" stroke-width="2"/>
      <path d="M128 112h38" stroke="#7a5236" stroke-width="10"/><path d="M170 96c10 0 10 20 0 20" fill="none" stroke="${stroke}" stroke-width="2"/>`,
    "phone chargers": `<rect x="122" y="56" width="76" height="80" rx="14" ${s}/><path d="M144 56V36m32 20V36" stroke="#8a9099" stroke-width="7" stroke-linecap="round"/>
      <rect x="140" y="100" width="40" height="8" rx="4" fill="#fff" stroke="${stroke}" stroke-width="1.5"/><rect x="146" y="116" width="28" height="7" rx="3.5" fill="#fff" stroke="${stroke}" stroke-width="1.5"/>`,
    "water bottles": `<rect x="146" y="22" width="28" height="18" rx="5" fill="#cfd5dc" stroke="${stroke}" stroke-width="2"/>
      <path d="M140 46c0-4 4-6 8-6h24c4 0 8 2 8 6v8c10 6 14 14 14 24v62c0 8-6 12-12 12h-44c-6 0-12-4-12-12V78c0-10 4-18 14-24z" ${s}/>
      <path d="M128 92h64" stroke="${stroke}" stroke-width="1.5" opacity=".6"/>`,
  };
  const body = shapes[p.category] || `<circle cx="160" cy="90" r="44" ${s}/>`;
  return `<svg class="${cls}" viewBox="0 0 320 180" role="img" aria-label="${CG.esc(p.title || p.category)}" preserveAspectRatio="xMidYMid meet">
    <rect width="320" height="180" fill="${bg}"/>${body}</svg>`;
};

/* ---------------- plain-language reasons for every verifier code ---------------- */
CG.reason = {
  unauthorized_addon: "The store put an extra in the cart that you didn't ask for",
  unauthorized_subscription: "The cart includes a recurring subscription",
  unknown_fee: "A fee showed up at checkout that wasn't shown before",
  price_drift: "The price went up after the assistant looked at it",
  over_budget: "The total is over your spending cap",
  merchant_not_allowlisted: "This store isn't one of your approved stores",
  lookalike_domain: "The store's web address imitates a store you trust",
  attribute_mismatch: "The item doesn't match what you asked for",
  category_mismatch: "This isn't the kind of item you asked for",
  wrong_quantity: "The quantity doesn't match your request",
  out_of_stock: "The item sold out",
  empty_cart: "The cart is empty",
  bad_signature: "The approval doesn't match what you signed",
  mandate_expired: "Your approval expired",
  feature_mismatch: "The item is missing a feature you asked for",
  option_mismatch: "The size or colour chosen isn't the one you asked for",
  store_error: "The store didn't respond correctly",
};


/* ---------------- AI model settings ---------------- */
CG.refreshConfig = async () => {
  CG.config = await CG.api("/api/config");
  const llm = CG.config.llm;
  CG.$("#modelDot").classList.toggle("on", !!llm);
  CG.$("#modelLabel").textContent = llm ? llm.split(":").pop().split("/").pop() : "Connect AI model";
  CG.$("#settingsBtn").title = llm ? `Using ${llm}. Click to change.` : "No AI model connected: the simulated agent is used.";
  (CG.onConfig || []).forEach((f) => f(CG.config));
};

CG.openSettings = async () => {
  const esc = CG.esc;
  let cur;
  try { cur = await CG.api("/api/settings"); } catch (e) { CG.toast(e.message); return; }
  const host = (u) => { try { return new URL(u).host; } catch { return ""; } };
  const summary = (c) => c.agent
    ? `Connected: <b>${esc(c.model.split("/").pop())}</b>${c.base_url ? ` via ${esc(host(c.base_url))}` : ""} · key ending ${esc(c.key_hint || "····")} · ${c.source === "file" || c.remember ? "remembered on this computer" : "until the server stops"}`
    : "No AI model connected. The assistant and Monitor use the built-in simulated agent.";
  const wrap = document.createElement("div");
  wrap.className = "dialog-wrap";
  wrap.innerHTML = `
    <form class="dialog" role="dialog" aria-modal="true" aria-labelledby="setTitle" autocomplete="off">
      <h2 id="setTitle">AI model</h2>
      <div class="status ${cur.agent ? "ok" : ""}" id="setStatus">${summary(cur)}</div>
      <div class="grid2">
        <label class="field full"><span>Start from</span>
          <select class="input" id="setPreset"><option value="">Keep current values</option>
            ${Object.entries(cur.presets).map(([k, p]) => `<option value="${k}">${esc(p.label)}</option>`).join("")}</select></label>
        <label class="field"><span>Provider</span>
          <select class="input" id="setProvider"><option value="openai">OpenAI-compatible</option><option value="anthropic">Anthropic</option></select></label>
        <label class="field"><span>Model</span><input class="input" id="setModel" spellcheck="false" placeholder="gpt-4.1-mini"></label>
        <label class="field full"><span>API key</span>
          <div class="keyrow"><input class="input" id="setKey" type="password" spellcheck="false" autocomplete="off"
            placeholder="${cur.has_key ? `Saved key ending ${esc(cur.key_hint)}. Leave blank to keep it.` : "Paste your key"}">
            <button type="button" class="btn ghost sm" id="setShow" aria-pressed="false">Show</button></div></label>
        <label class="field full"><span>Base URL (leave blank for the provider's own API)</span>
          <input class="input" id="setBase" spellcheck="false" placeholder="https://api.portkey.ai/v1"></label>
        <label class="field"><span>Reasoning effort</span>
          <select class="input" id="setEffort"><option value="">Model default</option><option>low</option><option>medium</option><option>high</option></select></label>
        <label class="check full"><input type="checkbox" id="setRemember">
          <span>Remember on this computer<br><span class="fine">Saves the key as plain text in <span class="mono">.cg_settings.json</span> in the project folder. Git ignores that file. Don't share it.</span></span></label>
      </div>
      <div class="acts">
        <button class="btn sea" type="submit" id="setSave">Save and test</button>
        <button class="btn ghost" type="button" id="setTest" ${cur.agent ? "" : "disabled"}>Test connection</button>
        <span class="spacer"></span>
        ${cur.agent ? `<button class="btn danger sm" type="button" id="setClear">Disconnect</button>` : ""}
        <button class="btn ghost sm" type="button" id="setClose">Close</button>
      </div>
    </form>`;
  document.body.appendChild(wrap);
  const $ = (s) => wrap.querySelector(s);
  const fill = (v) => {
    if (v.provider) $("#setProvider").value = v.provider;
    $("#setModel").value = v.model || "";
    $("#setBase").value = v.base_url || "";
    $("#setEffort").value = v.reasoning_effort || "";
  };
  fill(cur);
  $("#setRemember").checked = !!(cur.remember || cur.source === "file");
  if (!cur.agent && !cur.provider) { $("#setPreset").value = "ut-portkey"; fill(cur.presets["ut-portkey"]); }
  $("#setPreset").onchange = (e) => { if (e.target.value) fill(cur.presets[e.target.value]); };
  $("#setShow").onclick = () => {
    const k = $("#setKey"), show = k.type === "password";
    k.type = show ? "text" : "password"; $("#setShow").textContent = show ? "Hide" : "Show"; $("#setShow").setAttribute("aria-pressed", show);
  };
  const status = (cls, html) => { $("#setStatus").className = `status ${cls}`; $("#setStatus").innerHTML = html; };
  const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
  $("#setClose").onclick = close;

  const test = async () => {
    status("busy", "Testing the connection with a one-word request…");
    $("#setTest").disabled = true;
    const r = await CG.api("/api/settings/test", {});
    $("#setTest").disabled = false;
    if (r.ok) status("ok", `Test passed: the model replied “${esc(r.reply || "…")}” in ${r.seconds}s (${r.tokens} tokens).<br>${summary(cur)}`);
    else status("bad", `${esc(r.hint || "The test request failed.")}<br><span class="fine mono">${esc(r.error)}</span>`);
    return r.ok;
  };
  $("#setTest").onclick = test;
  if ($("#setClear")) $("#setClear").onclick = async () => {
    await fetch("/api/settings", { method: "DELETE" });
    await CG.refreshConfig();
    CG.toast("Disconnected. The simulated agent is in use.");
    close();
  };
  wrap.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    const body = { provider: $("#setProvider").value, model: $("#setModel").value, base_url: $("#setBase").value,
      reasoning_effort: $("#setEffort").value, api_key: $("#setKey").value || null, remember: $("#setRemember").checked };
    $("#setSave").disabled = true;
    try {
      cur = await CG.api("/api/settings", body);
      $("#setKey").value = ""; $("#setKey").placeholder = `Saved key ending ${cur.key_hint}. Leave blank to keep it.`;
      await CG.refreshConfig();
      if (await test()) CG.toast(`Using ${cur.model.split("/").pop()} for the assistant and Monitor.`);
    } catch (err) { status("bad", esc(err.message)); }
    $("#setSave").disabled = false;
  };
  (cur.has_key ? $("#setModel") : $("#setKey")).focus();
};

/* ---------------- mode switch ---------------- */
CG.mode = null;
CG.setMode = (m) => {
  CG.mode = m;
  CG.store.set("mode", m);
  CG.$("#shopView").classList.toggle("hidden", m !== "shop");
  CG.$("#monView").classList.toggle("hidden", m !== "monitor");
  CG.$("#searchWrap").classList.toggle("hidden", m !== "shop");
  CG.$("#modeShop").setAttribute("aria-pressed", m === "shop");
  CG.$("#modeMon").setAttribute("aria-pressed", m === "monitor");
  CG.$("#brand").innerHTML = m === "shop"
    ? `<svg viewBox="0 0 32 32"><path d="M4 22c4-2 8-2 12 0s8 2 12 0" stroke="#2a9d8f" stroke-width="2.4" fill="none" stroke-linecap="round"/><path d="M8 18V9l8-4 8 4v9" stroke="#fff" stroke-width="2.2" fill="none" stroke-linejoin="round"/><path d="M13 18v-5h6v5" stroke="#fff" stroke-width="2.2" fill="none"/></svg>Harbor Market`
    : `<svg viewBox="0 0 32 32"><path d="M16 4 6 8.4v7.8c0 5.7 4.3 10.7 10 12.8 5.7-2.1 10-7.1 10-12.8V8.4L16 4Z" fill="#2a9d8f"/><path d="m11.5 16.3 3.2 3.2 6-6.1" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>Checkout Guard <small>Monitor</small>`;
  document.title = m === "shop" ? "Harbor Market" : "Checkout Guard Monitor";
  if (m === "monitor") CG.monitor && CG.monitor.show();
};

document.addEventListener("DOMContentLoaded", async () => {
  try { await CG.refreshConfig(); } catch (e) { CG.config = { agents: ["sim-careful"], attacks: [], faults: [], variants: [], categories: [], merchants: [] }; }
  CG.$("#settingsBtn").onclick = () => CG.openSettings();
  CG.shop.init();
  CG.monitor.init();
  CG.$("#modeShop").onclick = () => CG.setMode("shop");
  CG.$("#modeMon").onclick = () => CG.setMode("monitor");
  const fromHash = location.hash === "#monitor" ? "monitor" : location.hash === "#shop" ? "shop" : null;
  CG.setMode(fromHash || CG.store.get("mode", "shop"));
});
