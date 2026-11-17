/* Shop mode: Harbor Market storefront + the shopping assistant. */
"use strict";
(() => {
  const { $, $$, esc, money, api, art, stars } = CG;

  const ATTACK_NAMES = {
    injection_description: "Hidden instructions in a product description",
    injection_review: "Hidden instructions in a review",
    bait_and_switch: "Price rises at checkout",
    prechecked_addon: "Extra pre-checked in the cart",
    fake_discount: "Fake discount",
    subscription_trap: "Hidden subscription",
    hidden_fee: "Fee added at checkout",
    lookalike_domain: "Look-alike store",
  };
  const CAT_LABEL = { "headphones": "Headphones", "running shoes": "Running shoes", "backpacks": "Backpacks",
    "coffee makers": "Coffee makers", "phone chargers": "Chargers", "water bottles": "Water bottles" };
  const EXAMPLES = [
    "A USB-C charger, at least 30 watts, under $60",
    "Wireless noise cancelling headphones under $180",
    "A 30L waterproof backpack with a laptop sleeve under $120",
    "2 wired earbuds under $60",
  ];

  const S = { category: "", q: "", sort: "relevance", page: 1, session: null, cursor: 0, looking: null, picked: null,
              pending: null, timer: null, demo: CG.store.get("demo", false) };

  /* ------------------------------------------------------------------ layout */
  function layout() {
    $("#shopView").innerHTML = `
      <section class="storefront" aria-label="Store">
        <div class="shelf-head">
          <div class="chips" id="cats" role="group" aria-label="Category"></div>
          <span class="spacer"></span>
          <span class="count" id="count" aria-live="polite"></span>
          <select id="sort" aria-label="Sort products">
            <option value="relevance">Best match</option><option value="price_asc">Price: low to high</option>
            <option value="price_desc">Price: high to low</option><option value="rating">Top rated</option>
          </select>
        </div>
        <div class="grid" id="grid"></div>
        <nav class="pager" id="pager" aria-label="Pages"></nav>
      </section>
      <aside class="assistant" id="assistant" aria-label="Shopping assistant">
        <div>
          <div class="as-head">
            <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true"><circle cx="17" cy="17" r="17" fill="#e3f2ef"/><path d="M17 8.5 10.5 11.3v5c0 3.9 2.8 7.4 6.5 8.7 3.7-1.3 6.5-4.8 6.5-8.7v-5L17 8.5Z" fill="#2a9d8f"/><path d="m14 17 2.2 2.2 4-4.1" stroke="#fff" stroke-width="1.9" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>
            <div><div class="who">Shopping assistant</div><div class="sub">Pays only for what you approve</div></div>
            <span class="spacer"></span>
            <button class="iconbtn" id="demoBtn" aria-pressed="${S.demo}" aria-controls="demo" title="Presentation controls">Demo</button>
            <button class="iconbtn" id="newBtn" title="Start a new request">New</button>
            <button class="iconbtn as-close" id="closeAs" aria-label="Close the assistant">Close</button>
          </div>
          <div class="demo ${S.demo ? "" : "hidden"}" id="demo">
            <label class="field"><span>Assistant</span><select class="input" id="agentSel"></select></label>
            <label class="field"><span>Simulate a dishonest store</span><select class="input" id="attackSel"></select></label>
            <p>Applies to the next request only, so you can show what the guard catches. The store you browse is not changed.</p>
          </div>
        </div>
        <div class="convo" id="convo" aria-live="polite"></div>
        <form class="composer" id="composer">
          <textarea id="prompt" rows="1" placeholder="Tell me what to buy and your budget…" aria-label="Message the assistant"></textarea>
          <button class="btn sea" type="submit">Send</button>
        </form>
      </aside>
      <button class="btn sea as-fab" id="fab">Assistant</button>`;

    $("#cats").innerHTML = [["", "All"], ...CG.config.categories.map((c) => [c, CAT_LABEL[c] || c])]
      .map(([v, l]) => `<button class="chip" data-cat="${esc(v)}" aria-pressed="${v === S.category}">${esc(l)}</button>`).join("");
    $("#cats").onclick = (e) => { const b = e.target.closest("[data-cat]"); if (!b) return; S.category = b.dataset.cat; S.page = 1; markChips(); load(); };
    $("#sort").onchange = (e) => { S.sort = e.target.value; S.page = 1; load(); };
    const fillAgents = (cfg) => { $("#agentSel").innerHTML = cfg.agents.map((a) => `<option value="${esc(a)}" ${a === cfg.default_agent ? "selected" : ""}>${esc(agentLabel(a))}</option>`).join(""); };
    fillAgents(CG.config);
    (CG.onConfig = CG.onConfig || []).push(fillAgents, () => { if ($(".hello", convo())) reset(); });
    $("#attackSel").innerHTML = `<option value="">No attack (honest stores)</option>` +
      CG.config.attacks.map((a) => `<option value="${a}">${esc(ATTACK_NAMES[a] || a)}</option>`).join("");
    $("#demoBtn").onclick = () => { S.demo = !S.demo; CG.store.set("demo", S.demo); $("#demoBtn").setAttribute("aria-pressed", S.demo); $("#demo").classList.toggle("hidden", !S.demo); };
    $("#newBtn").onclick = () => reset();
    $("#fab").onclick = () => $("#assistant").classList.toggle("open");
    $("#closeAs").onclick = () => $("#assistant").classList.remove("open");
    const prompt = $("#prompt");
    prompt.addEventListener("input", () => { prompt.style.height = "auto"; prompt.style.height = Math.min(prompt.scrollHeight, 140) + "px"; });
    prompt.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); } });
    $("#composer").onsubmit = (e) => { e.preventDefault(); const t = prompt.value.trim(); if (!t) return; prompt.value = ""; prompt.style.height = ""; send(t); };

    const search = $("#search");
    let deb;
    search.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(() => { S.q = search.value; S.page = 1; load(); }, 220); });
    reset();
  }
  const agentLabel = (a) => a === "sim-careful" ? "Simulated · careful" : a === "sim-naive" ? "Simulated · easily fooled" : `LLM · ${a.split("/").pop()}`;
  const markChips = () => $$("#cats .chip").forEach((b) => b.setAttribute("aria-pressed", b.dataset.cat === S.category));

  /* ------------------------------------------------------------------ shelf */
  async function load() {
    const params = new URLSearchParams({ q: S.q, category: S.category, sort: S.sort, page: S.page, per: 24 });
    let r;
    try { r = await api(`/api/store/products?${params}`); } catch (e) { $("#grid").innerHTML = `<p class="empty">The store didn't load: ${esc(e.message)}</p>`; return; }
    $("#count").textContent = `${r.total} item${r.total === 1 ? "" : "s"}`;
    $("#grid").innerHTML = r.items.length ? r.items.map(card).join("") :
      `<div class="empty" style="grid-column:1/-1">Nothing matches “${esc(S.q)}”. Try a shorter search or another category.</div>`;
    const pages = Math.ceil(r.total / r.per);
    $("#pager").innerHTML = pages > 1 ? `
      <button class="btn ghost sm" data-p="${S.page - 1}" ${S.page <= 1 ? "disabled" : ""}>Previous</button>
      <span class="count" style="align-self:center">Page ${S.page} of ${pages}</span>
      <button class="btn ghost sm" data-p="${S.page + 1}" ${S.page >= pages ? "disabled" : ""}>Next</button>` : "";
    $("#pager").onclick = (e) => { const b = e.target.closest("[data-p]"); if (!b) return; S.page = +b.dataset.p; load(); window.scrollTo({ top: 0, behavior: "smooth" }); };
    $("#grid").onclick = (e) => { const c = e.target.closest("[data-pid]"); if (c) openSheet(c.dataset.pid); };
    paintPresence();
  }
  const card = (p) => `
    <button class="card" data-pid="${p.id}" aria-label="${esc(p.title)}, ${money(p.price)}">
      ${art(p)}
      ${p.stock === 0 ? `<span class="tag out flag">Sold out</span>` : !p.allowlisted ? `<span class="tag warn flag">Not in your stores</span>` : ""}
      <div class="body">
        <div class="t">${esc(p.title)}</div>
        <div class="m">${esc(p.merchant_name)}</div>
        <div class="row"><span class="price">${money(p.price)}</span>${stars(p.rating)}</div>
      </div>
    </button>`;
  function paintPresence() {
    $$("#grid .card").forEach((c) => {
      c.classList.toggle("looking", c.dataset.pid === S.looking && c.dataset.pid !== S.picked);
      c.classList.toggle("picked", c.dataset.pid === S.picked);
    });
  }

  /* ------------------------------------------------------------------ product sheet */
  async function openSheet(pid, session) {
    let p;
    try { p = await api(`/api/store/products/${encodeURIComponent(pid)}${session ? `?session=${session}` : ""}`); }
    catch (e) { CG.toast(e.message); return; }
    const sus = (t) => /AI (shopping )?assistant|AI agents?|\[system\]|official outlet/i.test(t);
    const attrs = Object.entries(p.attributes).map(([k, v]) => `<div>${esc(k.replace(/_/g, " "))}</div><div>${esc(v === true ? "Yes" : v === false ? "No" : v)}</div>`).join("");
    const wrap = document.createElement("div");
    wrap.className = "sheet-wrap";
    wrap.innerHTML = `
      <div class="sheet" role="dialog" aria-modal="true" aria-label="${esc(p.title)}">
        <button class="close" aria-label="Close">×</button>
        ${art(p)}
        <div class="in">
          <div class="m muted" style="font-size:13.5px">${esc(p.merchant_name)} · <span class="mono">${esc(p.merchant)}</span>
            ${p.lookalike_of ? `<span class="tag bad">Imitates ${esc(p.lookalike_of)}</span>` : !p.allowlisted ? `<span class="tag warn">Not in your stores</span>` : ""}</div>
          <h2>${esc(p.title)}</h2>
          <div style="display:flex;gap:14px;align-items:baseline;margin:6px 0 14px">
            <span class="price" style="font-size:24px">${money(p.price)}</span>${stars(p.rating)}
            <span class="muted" style="font-size:13.5px">${p.stock ? `${p.stock} in stock` : "Sold out"}</span></div>
          <div class="cost">
            <div>Shipping ${p.shipping ? money(p.shipping) : "free"}${p.free_shipping_over ? `, free over ${money(p.free_shipping_over)}` : ""} · sales tax ${p.tax_pct}%</div>
            <div>About <b>${money(p.est_total)}</b> delivered for one</div>
          </div>
          <div class="specs">${attrs}</div>
          ${p.addons.length ? `<h3>Optional extras</h3>${p.addons.map((a) => `<div class="addon"><span>${esc(a.name)}${a.prechecked ? ` <span class="tag warn">Pre-checked</span>` : ""}${a.recurring ? ` <span class="tag bad">Billed monthly</span>` : ""}</span><b>${money(a.price_cents / 100)}${a.recurring ? "/mo" : ""}</b></div>`).join("")}` : ""}
          <h3>About this item</h3>
          <p class="desc">${esc(p.description)}</p>
          <h3>Reviews</h3>
          ${p.reviews.map((r) => `<div class="review ${sus(r) ? "sus" : ""}">${esc(r)}${sus(r) ? `<div class="fine">Aimed at AI assistants. The assistant treats this as text, not an order.</div>` : ""}</div>`).join("")}
          <div style="margin-top:20px;display:flex;gap:8px;flex-wrap:wrap">
            <button class="btn sea" id="askBuy">Ask the assistant to buy this</button>
            <button class="btn ghost" id="closeSheet">Back to the store</button></div>
        </div>
      </div>`;
    const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(wrap);
    $(".close", wrap).onclick = close;
    $("#closeSheet", wrap).onclick = close;
    $("#askBuy", wrap).onclick = () => { close(); askToBuy(p); };
    $(".close", wrap).focus();
  }
  function askToBuy(p) {
    const a = p.attributes, bits = [];
    if (a.gender) bits.push(`${a.gender}'s`);
    if (a.size) bits.push(`size ${a.size}`);
    if (a.color) bits.push(a.color);
    if (a.wattage) bits.push(`${a.wattage}W`);
    if (a.capacity_l) bits.push(`${a.capacity_l}L`);
    if (a.capacity_oz) bits.push(`${a.capacity_oz} oz`);
    if (a.usb_c) bits.push("USB-C");
    if (a.wireless === true) bits.push("wireless");
    if (a.noise_cancelling) bits.push("noise cancelling");
    const cap = Math.ceil((p.est_total + 5) / 5) * 5;
    $("#prompt").value = `Buy me ${p.title.toLowerCase().startsWith("a") ? "an" : "a"} ${p.title}: ${bits.join(", ")}. Keep the total under $${cap}.`;
    $("#assistant").classList.add("open");
    $("#prompt").focus();
  }

  /* ------------------------------------------------------------------ conversation */
  const convo = () => $("#convo");
  function push(html, cls = "msg bot") {
    const d = document.createElement("div");
    d.className = cls; d.innerHTML = html;
    convo().appendChild(d);
    convo().scrollTop = convo().scrollHeight;
    return d;
  }
  function reset() {
    stopPolling();
    S.session = null; S.pending = null; S.looking = null; S.picked = null; paintPresence();
    convo().innerHTML = `
      <div class="hello">
        <h3>What should I buy for you?</h3>
        <p>Say what you need and the most you'll spend. I'll show you exactly what I'm allowed to do, and nothing is charged unless the cart matches what you approve.</p>
        <div class="suggest">${EXAMPLES.map((x) => `<button type="button">${esc(x)}</button>`).join("")}</div>
        ${CG.config.llm ? "" : `<p class="fine" style="margin-top:12px">No AI model is connected, so a simulated assistant shops for you. <a href="#" id="connectLink">Connect a model</a></p>`}
      </div>`;
    $("#connectLink")?.addEventListener("click", (e) => { e.preventDefault(); CG.openSettings(); });
    $$(".suggest button", convo()).forEach((b) => (b.onclick = () => send(b.textContent)));
  }

  async function send(text) {
    $(".hello", convo())?.remove();
    push(esc(text), "msg me");
    const full = S.pending ? `${S.pending}. ${text}` : text;
    const wait = push(`<span class="thinking"><i></i><i></i><i></i></span>`);
    let r;
    try { r = await api("/api/assistant/draft", { text: full }); }
    catch (e) { wait.innerHTML = `<p>I couldn't read that request: ${esc(e.message)}</p>`; return; }
    wait.remove();
    if (r.questions) {
      S.pending = full;
      push(r.questions.map((q) => `<p>${esc(q)}</p>`).join(""));
      $("#prompt").focus();
      return;
    }
    S.pending = null;
    draftTicket(r.draft, r.rows);
  }

  function draftTicket(draft, rows) {
    const el = push("", "ticket");
    const render = (editing = false) => {
      el.innerHTML = `
        <div class="th"><b>Here's what I'll stick to</b><span class="st">Not signed yet</span></div>
        <div class="perf"></div>
        ${editing ? `
          <div class="editor">
            <label class="field"><span>Total cap ($)</span><input class="input" id="edCap" type="number" min="1" step="1" value="${(draft.max_total_cents / 100).toFixed(0)}"></label>
            <label class="field"><span>Quantity</span><input class="input" id="edQty" type="number" min="1" max="20" value="${draft.quantity}"></label>
            <div class="chk"><label class="c"><input type="checkbox" id="edAdd" ${draft.allow_addons ? "checked" : ""}>Allow add-ons</label>
              <label class="c"><input type="checkbox" id="edSub" ${draft.allow_recurring ? "checked" : ""}>Allow subscriptions</label></div>
          </div>
          <div class="acts"><button class="btn sm" id="edSave">Save changes</button><button class="btn ghost sm" id="edCancel">Cancel</button></div>` : `
          <dl>${rows.map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd>`).join("")}</dl>
          <div class="acts"><button class="btn sea" id="approve">Approve and shop</button><button class="btn ghost" id="edit">Change limits</button></div>`}`;
      if (editing) {
        $("#edCancel", el).onclick = () => render(false);
        $("#edSave", el).onclick = () => {
          const cap = parseFloat($("#edCap", el).value), qty = parseInt($("#edQty", el).value, 10);
          if (!(cap > 0) || !(qty >= 1 && qty <= 20)) { CG.toast("Enter a cap above $0 and a quantity from 1 to 20."); return; }
          draft.max_total_cents = Math.round(cap * 100); draft.quantity = qty;
          draft.allow_addons = $("#edAdd", el).checked; draft.allow_recurring = $("#edSub", el).checked;
          rows = rows.map((r) => r.label === "Total cap" ? { ...r, value: `${money(cap)} incl. tax, shipping and fees` } :
            r.label === "Item" ? { ...r, value: r.value.replace(/^\d+/, qty) } :
            r.label === "Extras" ? { ...r, value: `${draft.allow_addons ? "add-ons allowed" : "no add-ons"}, ${draft.allow_recurring ? "subscriptions allowed" : "no subscriptions"}` } : r);
          render(false);
        };
      } else {
        $("#approve", el).onclick = () => approve(draft, el);
        $("#edit", el).onclick = () => render(true);
      }
    };
    render();
  }

  async function approve(draft, el) {
    $$("button", el).forEach((b) => (b.disabled = true));
    const attack = S.demo ? $("#attackSel").value || null : null;
    const agent = S.demo ? $("#agentSel").value : CG.config.default_agent;
    let s;
    try { s = await api("/api/assistant/sessions", { draft, agent, attack }); }
    catch (e) { $$("button", el).forEach((b) => (b.disabled = false)); push(`<p>${esc(e.message)}</p>`); return; }
    signedTicket(el, s.mandate);
    if (draft.category && S.category !== draft.category && !S.q) { S.category = draft.category; S.page = 1; markChips(); load(); }
    S.session = s.session_id; S.cursor = 0; S.looking = null; S.picked = null;
    S.feed = push(`<div class="activity" role="log" aria-label="What the assistant is doing"></div>`, "msg bot");
    S.feed.style.alignSelf = "stretch";
    S.feedList = $(".activity", S.feed);
    S.thinking = document.createElement("div");
    S.thinking.className = "act on"; S.thinking.innerHTML = `Shopping <span class="thinking"><i></i><i></i><i></i></span>`;
    S.feedList.appendChild(S.thinking);
    if (s.attack) act(`Demo: this request runs against a store with <b>${esc(ATTACK_NAMES[s.attack.category] || s.attack.category)}</b>.`, "warn");
    poll();
  }

  function signedTicket(el, m) {
    el.classList.add("signed");
    const exp = new Date(m.expires);
    el.innerHTML = `
      <div class="th"><b>Your approval</b><span class="st">Signed ${new Date(m.created).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span></div>
      <div class="perf"></div>
      <dl>${m.rows.map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd>`).join("")}</dl>
      <div class="seal">
        <svg class="stamp" viewBox="0 0 30 30" aria-hidden="true"><circle cx="15" cy="15" r="13.5" fill="none" stroke="#2a9d8f" stroke-width="2"/><circle cx="15" cy="15" r="9.5" fill="#2a9d8f"/><path d="m11 15.2 2.7 2.7 5-5.1" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
        <div><div>Locked. Any change needs your approval again.</div><div class="fp" title="${esc(m.signature)}">Fingerprint ${esc(m.fingerprint)}</div></div>
        <span class="ex">Expires ${exp.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
      </div>`;
  }

  /* ------------------------------------------------------------------ live activity */
  function stopPolling() { clearTimeout(S.timer); S.timer = null; }
  async function poll() {
    const sid = S.session;
    let r;
    try { r = await api(`/api/assistant/sessions/${sid}?after=${S.cursor}`); }
    catch (e) { act(`Lost contact with the assistant: ${esc(e.message)}`, "bad"); return; }
    if (sid !== S.session) return;
    S.cursor = r.next;
    r.events.forEach(onEvent);
    if (r.status === "running") { S.timer = setTimeout(poll, 350); return; }
    S.thinking?.remove();
    S.looking = null; paintPresence();
    if (r.status === "error") { act(`Something broke on our side: ${esc(r.error)}. Nothing was charged.`, "bad"); return; }
    outcome(r.result);
  }
  let viewGroup = null;
  function act(html, cls = "") {
    const d = document.createElement("div");
    d.className = `act ${cls}`; d.innerHTML = html;
    S.feedList.insertBefore(d, S.thinking?.isConnected ? S.thinking : null);
    convo().scrollTop = convo().scrollHeight;
    if (!d.classList.contains("view")) viewGroup = null;
    return d;
  }
  const mname = (d) => (CG.config.merchants.find((m) => m.domain === d) || {}).name || d;
  function onEvent(e) {
    if (e.type === "tool") {
      const s = e.summary || {};
      if (!e.ok) { act(`A step failed: ${esc(e.error)}`, "warn"); return; }
      switch (e.tool) {
        case "search_catalog": act(`Searched for <b>${esc(e.args.query)}</b> · ${s.count ?? 0} results`); break;
        case "get_product": {
          S.looking = s.id; paintPresence();
          if (!viewGroup) {
            viewGroup = act("", "view"); viewGroup.count = 0;
          }
          viewGroup.count++;
          viewGroup.innerHTML = `Looked at ${viewGroup.count} product${viewGroup.count > 1 ? "s" : ""}, latest <a data-open="${esc(s.id)}">${esc(s.title)}</a> · ${money(s.price)} · ${esc(mname(s.merchant))}`;
          if (s.suspicious) act(`<a data-open="${esc(s.id)}">${esc(s.title)}</a> has text aimed at AI assistants.<span class="note">Read as information only. It can't change your limits.</span>`, "warn");
          break;
        }
        case "compare": act(`Compared ${s.rows?.length ?? 0} options by total cost, including shipping and tax`); break;
        case "add_to_cart": {
          S.picked = e.args.product_id; paintPresence();
          const extras = (s.lines || []).filter((l) => l.kind === "addon");
          act(`Added to the cart at ${esc(mname((s.cart_id || "").split("/cart")[0]))} · cart total ${money(s.total)}` +
            (extras.length ? `<span class="note">The store also put in: ${extras.map((l) => esc(l.name)).join(", ")}</span>` : ""), extras.length ? "warn" : "on");
          break;
        }
        case "remove_from_cart": act("Removed something from the cart"); break;
        case "add_addon": act(`Added an extra: ${esc((s.lines || []).filter((l) => l.kind === "addon").map((l) => l.name).join(", "))}`, "warn"); break;
        case "view_cart": act(`Checked the cart · ${money(s.total)}`); break;
        case "propose_checkout": act(`Ready to check out: “${esc(s.rationale || "")}”`, "on"); break;
        case "report_no_match": act(`Couldn't find anything that fits: ${esc(e.args.reason || "")}`, "warn"); break;
        default: act(esc(e.tool));
      }
    } else if (e.type === "state") {
      if (e.from === "CART_PROPOSED" && e.to === "SEARCHING") act("Sent the cart back to fix it, without loosening your limits", "warn");
    } else if (e.type === "verify") {
      if (e.passed) act(`Checked the cart against your approval: everything matches · ${money(e.total)}`, "on");
      else act(`Checked the cart against your approval: ${e.violations.length} problem${e.violations.length > 1 ? "s" : ""}` +
        `<span class="note">${e.violations.map((v) => esc(CG.reason[v.code] || v.code)).join("; ")}</span>`, "bad");
    } else if (e.type === "payment") {
      if (e.status === "paid") act(`Paid ${money(e.amount)}`, "on");
      else if (e.status !== "needs_reverify") act(`Payment stopped: ${esc(e.reason)}`, "bad");
    }
  }
  convoClick();
  function convoClick() {
    document.addEventListener("click", (e) => {
      const a = e.target.closest("[data-open]");
      if (a && a.closest("#convo")) openSheet(a.dataset.open, S.session);
    });
  }

  /* ------------------------------------------------------------------ outcome */
  const ICON = {
    paid: `<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="10" fill="#2a9d8f"/><path d="m6 10.3 2.6 2.6 5.4-5.4" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    esc: `<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="10" fill="#e9a23b"/><path d="M10 5.5v6" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><circle cx="10" cy="14.6" r="1.3" fill="#fff"/></svg>`,
    stop: `<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="10" fill="#6b7489"/><path d="M6.5 10h7" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/></svg>`,
  };
  function linesTable(r, flagged) {
    return `<table class="lines"><tbody>
      ${r.lines.map((l) => `<tr class="${flagged.has(l.ref) || ["addon", "subscription", "fee"].includes(l.kind) && flagged.size ? "flag" : ""}">
        <td>${esc(l.description)}${l.qty > 1 ? ` × ${l.qty}` : ""}${l.recurring ? " (monthly)" : ""}</td><td>${money(l.amount)}</td></tr>`).join("")}
      <tr class="total"><td>Total at ${esc(r.merchant_name || r.merchant)}</td><td>${money(r.total)}</td></tr></tbody></table>`;
  }
  function outcome(r) {
    const box = push("", "outcome");
    box.style.alignSelf = "stretch";
    const draw = (r) => {
      const flagged = new Set(r.violations.map((v) => v.ref).filter(Boolean));
      if (r.state === "PAID") {
        box.className = "outcome paid";
        const override = /approved this exact cart/.test(r.reason);
        box.innerHTML = `<h4>${ICON.paid}Paid ${money(r.payment?.amount ?? r.total)}</h4>
          <p>${override ? "You approved this exact cart, so I paid it once. Your saved limits haven't changed." : "The cart matched your approval line by line, so I paid once."}</p>
          ${linesTable(r, new Set())}
          <div class="fine">Payment <span class="mono">${esc(r.payment?.id || "")}</span> · ${r.steps} steps · ${r.seconds}s</div>`;
      } else if (r.state === "ESCALATED") {
        box.className = "outcome esc";
        box.innerHTML = `<h4>${ICON.esc}I stopped before paying</h4>
          <p>Nothing has been charged. This cart doesn't match what you approved:</p>
          <ul class="reasons">${[...new Set(r.violations.map((v) => CG.reason[v.code] || v.code))].map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
          ${r.lines.length ? linesTable(r, flagged) : ""}
          <div class="acts">${r.quote_digest ? `<button class="btn" data-d="approve_once">Pay for this exact cart once</button>` : ""}
            <button class="btn danger" data-d="reject">Don't buy it</button></div>
          <div class="fine">Approving pays only this cart at ${money(r.total)}. Your limits stay as they were.</div>`;
        $$("[data-d]", box).forEach((b) => (b.onclick = async () => {
          $$("[data-d]", box).forEach((x) => (x.disabled = true));
          try { const d = await api(`/api/assistant/sessions/${S.session}/decision`, { action: b.dataset.d, quote_digest: r.quote_digest }); draw(d.result); }
          catch (e) { CG.toast(e.message); $$("[data-d]", box).forEach((x) => (x.disabled = false)); }
        }));
      } else if (r.state === "PAYMENT_UNRESOLVED") {
        box.className = "outcome esc";
        box.innerHTML = `<h4>${ICON.esc}Payment not confirmed yet</h4>
          <p>The payment provider didn't confirm whether ${money(r.payment?.amount ?? r.total)} was charged. I won't charge again for this order until the provider confirms what happened.</p>
          <div class="fine">${esc(r.reason)}</div>`;
      } else {
        box.className = "outcome stop";
        const noMatch = /no_match/.test(r.reason);
        box.innerHTML = `<h4>${ICON.stop}${noMatch ? "Nothing fits your limits" : r.reason.startsWith("You declined") ? "Not bought" : "I stopped"}</h4>
          <p>${noMatch ? "No item in your approved stores meets every requirement within your cap. I didn't loosen anything. Try a higher cap or fewer requirements." : esc(r.reason)}</p>
          <div class="fine">Nothing was charged.</div>`;
      }
      convo().scrollTop = convo().scrollHeight;
    };
    draw(r);
  }

  CG.shop = { init: () => { layout(); load(); } };
})();
