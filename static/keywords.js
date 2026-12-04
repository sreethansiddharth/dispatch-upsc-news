/* Dispatch · personal keywords — tag any story with your own words and browse them later.
   Uses the main page's globals (lastData, esc, api, render) and react-hot-toast via window.dtoast. */
(() => {
  const css = `
  .kwrow { display:flex; flex-wrap:wrap; align-items:center; gap:5px; margin:8px 0 2px; }
  .kw { display:inline-flex; align-items:center; border:1px solid var(--ink); border-radius:2px; background:var(--surface); }
  .kw button { font:inherit; background:none; border:0; cursor:pointer; color:var(--ink); }
  .kw .kwn { font-family:var(--mono); font-size:.66rem; font-weight:700; letter-spacing:.04em; padding:3px 4px 3px 7px; }
  .kw .kwn:hover { color:var(--a1); }
  .kw .kwx { font-size:.8rem; padding:1px 6px 1px 2px; color:var(--mute) !important; }
  .kw .kwx:hover { color:var(--a2) !important; }
  .kwadd { font:inherit; font-family:var(--mono); font-size:.64rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase;
           border:1px dashed var(--mute); background:none; color:var(--mute); padding:3px 8px; border-radius:2px; cursor:pointer; }
  .kwadd:hover { border-color:var(--a1); color:var(--a1); }
  .kwedit { display:inline-flex; gap:5px; align-items:center; flex-wrap:wrap; }
  .kwin { font:inherit; font-size:.82rem; color:var(--ink); background:var(--bg); border:1px solid var(--ink); border-radius:2px; padding:4px 8px; width:220px; outline:none; }
  .kwok, .kwno { font:inherit; font-family:var(--mono); font-size:.64rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase; border:1px solid var(--ink);
                 border-radius:2px; padding:4px 8px; cursor:pointer; background:var(--ink); color:var(--bg); }
  .kwno { background:transparent; color:var(--ink); }
  .kwsug { display:flex; flex-wrap:wrap; gap:4px; align-items:center; width:100%; margin-top:4px; font-size:.72rem; color:var(--mute); }
  .kwsug button { font:inherit; font-size:.72rem; border:1px solid var(--line); background:var(--surface2); color:var(--ink); border-radius:2px; padding:2px 7px; cursor:pointer; }
  .kwsug button:hover { border-color:var(--a1); color:var(--a1); }
  .kwcard .kwchips { display:flex; flex-wrap:wrap; gap:5px; padding:8px 0 4px; }
  .kwcard .hint { font-size:.84rem; color:var(--mute); padding:8px 0 4px; }
  .kwcard .kwn i { font-style:normal; opacity:.55; margin-left:4px; }
  /* manager modal */
  .kwm { max-width:960px !important; height:min(780px, 92vh); }
  .kwgrid { flex:1; display:grid; grid-template-columns:260px minmax(0,1fr); min-height:0; }
  @media (max-width:760px) { .kwgrid { grid-template-columns:1fr; } .kwside { max-height:220px; } }
  .kwside { border-right:1px solid var(--line); overflow-y:auto; padding:10px 12px; }
  .kwside input { width:100%; font:inherit; font-size:.88rem; color:var(--ink); background:var(--bg); border:1px solid var(--line); border-radius:2px; padding:7px 9px; margin-bottom:8px; outline:none; }
  .kwside input:focus { border-color:var(--ink); }
  .kwli { display:flex; justify-content:space-between; width:100%; text-align:left; font:inherit; font-size:.92rem; border:0; background:none; color:var(--ink);
          padding:8px 8px; border-radius:2px; cursor:pointer; }
  .kwli:hover { background:var(--surface2); } .kwli.on { background:var(--ink); color:var(--bg); }
  .kwli span { font-family:var(--mono); font-size:.72rem; opacity:.7; }
  .kwmain { overflow-y:auto; padding:12px 18px 18px; }
  .kwhead { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; padding-bottom:10px; border-bottom:3px double var(--rule); }
  .kwhead h3 { margin:0; font:700 1.5rem var(--serif); }
  .kwhead small { display:block; font-family:var(--mono); font-size:.66rem; letter-spacing:.1em; text-transform:uppercase; color:var(--mute); }
  .kwacts { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
  .kwacts button { font:inherit; font-family:var(--mono); font-size:.66rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; border:1px solid var(--ink);
                   background:transparent; color:var(--ink); padding:7px 10px; border-radius:2px; cursor:pointer; }
  .kwacts button.danger { border-color:var(--a2); color:var(--a2); }
  .kwart { padding:14px 0; border-bottom:1px solid var(--line); display:grid; grid-template-columns:minmax(0,1fr) auto; gap:4px 12px; }
  .kwart a.t { font:700 1.05rem/1.3 var(--serif); color:var(--ink); text-decoration:none; } .kwart a.t:hover { color:var(--a1); }
  .kwart .m { font-family:var(--mono); font-size:.66rem; letter-spacing:.08em; text-transform:uppercase; color:var(--mute); grid-column:1; }
  .kwart p { grid-column:1; margin:4px 0 0; font-size:.9rem; color:var(--mute); display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .kwart .kwrow { grid-column:1; }
  .kwart .rm { grid-column:2; grid-row:1; align-self:start; font:inherit; font-family:var(--mono); font-size:.62rem; letter-spacing:.06em; text-transform:uppercase;
               border:1px solid var(--line); background:none; color:var(--mute); padding:5px 8px; border-radius:2px; cursor:pointer; white-space:nowrap; }
  .kwart .rm:hover { border-color:var(--a2); color:var(--a2); }
  .kwempty { text-align:center; color:var(--mute); padding:60px 10px; font-family:var(--serif); }
  `;
  const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
  const dl = document.createElement("datalist"); dl.id = "kwlist"; document.body.appendChild(dl);

  const H = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const noop = () => {};
  const T = () => window.dtoast || { success: noop, error: noop, info: noop, confirm: async t => window.confirm(t) };
  async function call(method, path, body) {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : r.statusText);
    return d;
  }
  const KW = { counts: [] };
  const items = () => (typeof lastData !== "undefined" && lastData?.items) || [];
  const findItem = aid => items().find(x => x.aid === aid);
  const extra = {};                                     // aid -> item, for articles shown in the manager (not on the page)

  // ---------- the row of chips on each story ----------
  window.kwRow = it => `<div class="kwrow" data-kaid="${H(it.aid)}">${(it.my_keywords || []).map(k =>
      `<span class="kw"><button class="kwn" data-kw="${H(k)}" title="See every article tagged ${H(k)}">#${H(k)}</button><button class="kwx" data-kwdel="${H(k)}" title="Remove">×</button></span>`).join("")}
    <button class="kwadd" data-kwadd="1" title="Add your own keywords to this story">+ Keyword</button></div>`;

  window.myKeywordsCard = () => `<section class="wordesk kwcard" id="kwRail"><div class="rail-h">Your keywords <span style="cursor:pointer" data-kwmanage="1">Manage ›</span></div>${
      KW.counts.length ? `<div class="kwchips">${KW.counts.slice(0, 12).map(c => `<span class="kw"><button class="kwn" data-kw="${H(c.keyword)}">#${H(c.keyword)}<i>${c.count}</i></button></span>`).join("")}</div>`
        : `<div class="hint">Tag any story with your own words — revision topics, GS papers, “Essay ideas” — using <b>+ Keyword</b> on its card. They're saved to your account.</div>`}</section>`;

  function refreshUI() {
    const rail = document.getElementById("kwRail"); if (rail) rail.outerHTML = window.myKeywordsCard();
    dl.innerHTML = KW.counts.map(c => `<option value="${H(c.keyword)}">`).join("");
  }
  async function loadCounts() { try { KW.counts = await call("GET", "/api/keywords"); } catch (e) { /* keep the old list */ } refreshUI(); }

  function repaint(aid) {
    const it = findItem(aid) || extra[aid]; if (!it) return;
    document.querySelectorAll(`.kwrow[data-kaid="${CSS.escape(aid)}"]`).forEach(row => { row.outerHTML = window.kwRow(it); });
  }
  async function save(aid, list, how) {
    const it = findItem(aid) || extra[aid]; if (!it) return;
    const before = [...(it.my_keywords || [])];
    try {
      const res = await call("PUT", `/api/articles/${aid}/keywords`, { keywords: list, title: it.title || "", url: it.url || "", source: it.source || "", published: it.published || null });
      it.my_keywords = res.keywords;
      const f = findItem(aid); if (f && f !== it) f.my_keywords = res.keywords;
      repaint(aid); loadCounts();
      if (how?.added?.length) T().success(`Added ${how.added.map(k => "#" + k).join(" ")}`, { body: (it.title || "").slice(0, 90), duration: 2500 });
      if (how?.removed) T().info(`Removed #${how.removed}`, { icon: "🏷️", body: (it.title || "").slice(0, 90), action: "Undo", onAction: () => save(aid, before), duration: 6000 });
      if (window.__kwRefreshManager) window.__kwRefreshManager();
      return res.keywords;
    } catch (e) { T().error("Couldn't save keywords", { body: e.message }); repaint(aid); }
  }

  function openEditor(row) {
    const aid = row.dataset.kaid, it = findItem(aid) || extra[aid]; if (!it) return;
    const have = new Set((it.my_keywords || []).map(k => k.toLowerCase()));
    const sug = [...(it.ai?.upsc?.topics || []), ...(it.ai?.tags || []), ...KW.counts.slice(0, 8).map(c => c.keyword)]
      .filter((k, i, a) => k && !have.has(k.toLowerCase()) && a.findIndex(x => x.toLowerCase() === k.toLowerCase()) === i).slice(0, 8);
    row.querySelector(".kwadd").outerHTML = `<span class="kwedit"><input class="kwin" list="kwlist" maxlength="200" placeholder="e.g. Delimitation, GS2 revision" aria-label="New keywords">
      <button class="kwok">Add</button><button class="kwno">Cancel</button></span>
      ${sug.length ? `<div class="kwsug">Suggestions: ${sug.map(k => `<button data-kwsug="${H(k)}">+ ${H(k)}</button>`).join("")}</div>` : ""}`;
    const inp = row.querySelector(".kwin"); inp.focus();
    const commit = () => {
      const add = inp.value.split(",").map(s => s.trim()).filter(Boolean);
      if (!add.length) return repaint(aid);
      save(aid, [...(it.my_keywords || []), ...add], { added: add });
    };
    inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); commit(); } else if (e.key === "Escape") repaint(aid); });
    row.querySelector(".kwok").onclick = commit;
    row.querySelector(".kwno").onclick = () => repaint(aid);
  }

  // one click handler for every keyword row on the page (cards, sidebar and the manager)
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-kwadd],[data-kwdel],[data-kw],[data-kwsug],[data-kwmanage]"); if (!t) return;
    const row = t.closest(".kwrow");
    if (t.dataset.kwmanage) { openManager(); return; }
    if (t.dataset.kwadd && row) openEditor(row);
    else if (t.dataset.kwdel && row) { const aid = row.dataset.kaid, it = findItem(aid) || extra[aid]; save(aid, (it.my_keywords || []).filter(k => k !== t.dataset.kwdel), { removed: t.dataset.kwdel }); }
    else if (t.dataset.kwsug && row) { const aid = row.dataset.kaid, it = findItem(aid) || extra[aid]; save(aid, [...(it.my_keywords || []), t.dataset.kwsug], { added: [t.dataset.kwsug] }); }
    else if (t.dataset.kw) openManager(t.dataset.kw);
    e.preventDefault();
  });

  // ---------- manager: all keywords + their articles ----------
  const ov = document.createElement("div");
  ov.className = "overlay"; ov.id = "kwv"; ov.hidden = true;
  ov.innerHTML = `<div class="modal kwm" role="dialog" aria-label="My keywords"><div class="mh"><b>🏷️ My keywords</b><button class="x" id="kwClose" aria-label="Close">✕</button></div>
    <div class="kwgrid"><aside class="kwside"><input id="kwFind" placeholder="Filter keywords…"><div id="kwList"></div></aside><section class="kwmain" id="kwMain"></section></div>
    <div class="mfoot">Your keywords are private to your account and saved in MongoDB.</div></div>`;
  document.body.appendChild(ov);
  let current = null;
  const close = () => { ov.hidden = true; window.__kwRefreshManager = null; };
  document.getElementById("kwClose").onclick = close;
  ov.addEventListener("mousedown", e => { if (e.target === ov) close(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !ov.hidden) close(); });
  document.getElementById("kwFind").oninput = drawList;

  function drawList() {
    const q = document.getElementById("kwFind").value.trim().toLowerCase();
    const rows = KW.counts.filter(c => c.keyword.toLowerCase().includes(q));
    document.getElementById("kwList").innerHTML = rows.length ? rows.map(c => `<button class="kwli${c.keyword === current ? " on" : ""}" data-pick="${H(c.keyword)}">#${H(c.keyword)}<span>${c.count}</span></button>`).join("")
      : `<div class="hint" style="color:var(--mute);font-size:.86rem;padding:6px">${KW.counts.length ? "No match." : "No keywords yet."}</div>`;
  }
  document.getElementById("kwList").onclick = e => { const b = e.target.closest("[data-pick]"); if (b) showKeyword(b.dataset.pick); };

  async function showKeyword(k) {
    current = k; drawList();
    const main = document.getElementById("kwMain");
    main.innerHTML = `<div class="kwempty">Loading…</div>`;
    let rows;
    try { rows = await call("GET", "/api/keywords/articles?k=" + encodeURIComponent(k)); } catch (e) { main.innerHTML = `<div class="kwempty">${H(e.message)}</div>`; return; }
    rows.forEach(r => { extra[r.aid] = { ...(extra[r.aid] || {}), ...r, my_keywords: r.keywords }; });
    main.innerHTML = `<div class="kwhead"><div><h3>#${H(k)}</h3><small>${rows.length} article${rows.length === 1 ? "" : "s"}</small></div>
        <div class="kwacts"><span class="kwedit" id="kwRen" hidden><input class="kwin" value="${H(k)}" maxlength="40" aria-label="New name"><button class="kwok">Save</button><button class="kwno">Cancel</button></span>
        <button id="kwRenBtn">Rename</button><button class="danger" id="kwDelBtn">Delete keyword</button></div></div>
      ${rows.length ? rows.map(r => `<div class="kwart"><a class="t" href="${H(/^https?:/.test(r.url || "") ? r.url : "#")}" target="_blank" rel="noopener" data-aid="${H(r.aid)}" data-title="${H(r.title)}">${H(r.title)}</a>
          <button class="rm" data-rm="${H(r.aid)}" title="Remove #${H(k)} from this article">Remove #${H(k)}</button>
          <div class="m">${H(r.source || "")}${r.published ? " · " + H(new Date(r.published).toLocaleDateString([], { dateStyle: "medium" })) : ""}${(r.tags || []).length ? " · " + H(r.tags.join(", ")) : ""}</div>
          ${r.summary ? `<p>${H(r.summary)}</p>` : ""}${window.kwRow({ ...r, my_keywords: r.keywords })}</div>`).join("")
        : `<div class="kwempty">No articles carry this keyword any more.</div>`}`;
    document.getElementById("kwRenBtn").onclick = () => { document.getElementById("kwRen").hidden = false; document.getElementById("kwRenBtn").hidden = true; document.querySelector("#kwRen .kwin").select(); };
    const ren = document.getElementById("kwRen");
    const doRename = async () => {
      const nv = ren.querySelector(".kwin").value.trim(); if (!nv || nv === k) return showKeyword(k);
      try { const r = await call("POST", "/api/keywords/rename?k=" + encodeURIComponent(k), { new: nv });
        T().success(`Renamed #${k} → #${nv}`, { body: `${r.renamed} article${r.renamed === 1 ? "" : "s"} updated.`, duration: 3000 });
        await afterBulkChange(); showKeyword(KW.counts.find(c => c.keyword.toLowerCase() === nv.toLowerCase())?.keyword || nv);
      } catch (e) { T().error("Couldn't rename", { body: e.message }); }
    };
    ren.querySelector(".kwok").onclick = doRename;
    ren.querySelector(".kwin").onkeydown = e => { if (e.key === "Enter") doRename(); if (e.key === "Escape") showKeyword(k); };
    ren.querySelector(".kwno").onclick = () => showKeyword(k);
    document.getElementById("kwDelBtn").onclick = async () => {
      const ok = await T().confirm(`Delete #${k}?`, { body: `It will be removed from ${rows.length} article${rows.length === 1 ? "" : "s"}. The articles themselves stay.`, confirmLabel: "Delete", cancelLabel: "Cancel", danger: true, icon: "🏷️" });
      if (!ok) return;
      try { await call("DELETE", "/api/keywords?k=" + encodeURIComponent(k)); T().info(`Deleted #${k}`, { icon: "🗑️", duration: 2500 });
        current = null; await afterBulkChange(); if (KW.counts[0]) showKeyword(KW.counts[0].keyword); else document.getElementById("kwMain").innerHTML = `<div class="kwempty">No keywords left.</div>`;
      } catch (e) { T().error("Couldn't delete", { body: e.message }); }
    };
    main.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => { const it = extra[b.dataset.rm]; save(b.dataset.rm, (it.my_keywords || []).filter(x => x !== k), { removed: k }); });
  }
  async function afterBulkChange() {
    await loadCounts(); drawList();
    if (typeof lastData !== "undefined" && lastData) {       // keyword chips on the page may have changed: reload them
      try { const fresh = await api("/api/news", { ...newsParams(), poll: 1 }); fresh.items.forEach(f => { const it = findItem(f.aid); if (it) { it.my_keywords = f.my_keywords; repaint(f.aid); } }); } catch (e) { /* ignore */ }
    }
  }
  async function openManager(k) {
    ov.hidden = false;
    window.__kwRefreshManager = () => { if (!ov.hidden && current) { loadCounts().then(drawList); showKeyword(current); } };
    await loadCounts(); drawList();
    const pick = k || current || KW.counts[0]?.keyword;
    if (pick) showKeyword(pick);
    else document.getElementById("kwMain").innerHTML = `<div class="kwempty">You haven't added any keywords yet.<br>Use <b>+ Keyword</b> on any story to tag it with your own words.</div>`;
  }
  window.openKeywords = openManager;

  // the menu item, then a first load; re-render once so cards drawn before this script loaded get their keyword rows
  document.getElementById("openKw")?.addEventListener("click", () => { document.getElementById("drop").hidden = true; openManager(); });
  loadCounts().then(() => { if (typeof lastData !== "undefined" && lastData && typeof render === "function") render(lastData); });
})();
