/* Dispatch · study tools on each story: the static concepts behind the news (Wikipedia-grounded, with practice
   questions), your own note, and the monthly revision PDF. Uses the page's globals (lastData, newsParams) and window.dtoast. */
(() => {
  const css = `
  .strow { display:flex; flex-wrap:wrap; gap:6px; margin:6px 0 2px; }
  .stbtn { font:inherit; font-family:var(--mono); font-size:.64rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase; border:1px solid var(--a1);
           background:transparent; color:var(--a1); padding:4px 9px; border-radius:2px; cursor:pointer; }
  .stbtn:hover { background:var(--a1); color:var(--on); }
  .stbtn.note { border-color:var(--mute); color:var(--mute); } .stbtn.note:hover { background:var(--ink); color:var(--bg); border-color:var(--ink); }
  .stnote { margin:6px 0 2px; padding:8px 10px; background:var(--warnbg); color:var(--ink); border-left:3px solid var(--warn); font-size:.88rem; white-space:pre-wrap; }
  .stnote b { font-family:var(--mono); font-size:.62rem; letter-spacing:.1em; text-transform:uppercase; color:var(--warn); display:block; margin-bottom:2px; }
  .stedit textarea { width:100%; font:inherit; font-size:.9rem; color:var(--ink); background:var(--bg); border:1px solid var(--ink); border-radius:2px; padding:8px; min-height:80px; }
  .stedit .row { display:flex; gap:6px; margin-top:6px; }
  .stedit button { font:inherit; font-family:var(--mono); font-size:.64rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase; border:1px solid var(--ink);
                   border-radius:2px; padding:5px 10px; cursor:pointer; background:var(--ink); color:var(--bg); }
  .stedit button.ghost { background:transparent; color:var(--ink); }
  .cpm { max-width:860px !important; }
  .cpbody { overflow-y:auto; padding:14px 20px 20px; }
  .cpnews { font-size:.86rem; color:var(--mute); padding-bottom:10px; border-bottom:1px solid var(--line); }
  .cpnews a { color:var(--a1); }
  .cpc { padding:14px 0; border-bottom:1px solid var(--line); }
  .cpc h4 { margin:0; font:700 1.25rem var(--serif); } .cpc h4 a { font-family:var(--mono); font-size:.64rem; letter-spacing:.08em; text-transform:uppercase; color:var(--a1); margin-left:8px; }
  .cpc .why { font-size:.88rem; color:var(--mute); margin:4px 0 6px; } .cpc ul { margin:6px 0; padding-left:20px; } .cpc li { margin:3px 0; }
  .cpc .link { background:var(--surface2); border-left:3px solid var(--a2); padding:8px 10px; font-size:.9rem; }
  .cpq { padding:14px 0; border-bottom:1px solid var(--line); }
  .cpq .stem { font:600 1.05rem/1.45 var(--serif); margin:6px 0; } .cpq ol { margin:4px 0 6px; padding-left:22px; }
  .cpq .opt { display:flex; gap:8px; padding:9px 11px; border:1px solid var(--line); border-radius:2px; margin:6px 0; cursor:pointer; background:var(--bg); }
  .cpq .opt:hover { border-color:var(--ink); } .cpq.done .opt { cursor:default; }
  .cpq .opt.right { border-color:#1c8a4b; background:color-mix(in srgb, #1c8a4b 12%, transparent); }
  .cpq .opt.wrong { border-color:var(--bad); background:color-mix(in srgb, var(--bad) 10%, transparent); }
  .cpq .why { display:none; background:var(--surface2); border-left:3px solid var(--a2); padding:9px 11px; font-size:.9rem; margin-top:8px; }
  .cpq.done .why { display:block; } .cpq .src { font-size:.8rem; color:var(--mute); margin-top:6px; } .cpq .src a { color:var(--a1); }
  .cplab { font-family:var(--mono); font-size:.64rem; letter-spacing:.14em; text-transform:uppercase; color:var(--mute); font-weight:700; margin:18px 0 0; }
  .cpwait { text-align:center; padding:60px 10px; color:var(--mute); font-family:var(--serif); }
  .rpbody { padding:16px 20px 20px; }
  .rpbody .qrow { padding:10px 0; border-bottom:1px dashed var(--line); }
  .rpbody label.t { display:block; font-family:var(--mono); font-size:.64rem; letter-spacing:.14em; text-transform:uppercase; font-weight:700; color:var(--mute); margin-bottom:8px; }
  .rpbody input[type=month], .rpbody input[type=date] { font:inherit; color:var(--ink); background:var(--bg); border:1px solid var(--line); border-radius:2px; padding:7px 9px; }
  .rpseg { display:flex; gap:6px; flex-wrap:wrap; } .rpseg button { font:inherit; font-size:.86rem; border:1px solid var(--line); background:var(--surface); color:var(--ink); padding:7px 12px; border-radius:2px; cursor:pointer; }
  .rpseg button.on { background:var(--ink); color:var(--bg); border-color:var(--ink); }
  .rpgo { margin-top:14px; font:inherit; font-family:var(--mono); font-weight:700; font-size:.8rem; letter-spacing:.12em; text-transform:uppercase; color:var(--on);
          background:var(--a1); border:0; border-radius:2px; padding:13px 20px; cursor:pointer; }
  .rpgo:disabled { opacity:.55; }
  `;
  const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
  const H = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const link = u => /^https?:\/\//i.test(u || "") ? u : "#";
  const noop = () => {};
  const T = () => window.dtoast || { success: noop, error: noop, info: noop, loading: noop, dismiss: noop };
  async function call(method, path, body) {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : r.statusText);
    return d;
  }
  const items = () => (typeof lastData !== "undefined" && lastData?.items) || [];
  const findItem = aid => items().find(x => x.aid === aid);
  const L = ["a", "b", "c", "d"];

  // ---------- the row on each story ----------
  window.studyRow = it => `<div class="strow" data-said="${H(it.aid)}">
      <button class="stbtn" data-concepts="1" title="The static syllabus concepts behind this story, with practice questions">🧠 Concepts behind this</button>
      <button class="stbtn note" data-note="1">${it.my_note ? "Edit note" : "+ Note"}</button></div>
    ${it.my_note ? `<div class="stnote" data-snote="${H(it.aid)}"><b>My note</b>${H(it.my_note)}</div>` : ""}`;

  function repaint(aid) {
    const it = findItem(aid); if (!it) return;
    document.querySelectorAll(`.strow[data-said="${CSS.escape(aid)}"]`).forEach(row => {
      const next = row.nextElementSibling;
      if (next && (next.classList.contains("stnote") || next.classList.contains("stedit"))) next.remove();
      row.outerHTML = window.studyRow(it);
    });
  }

  function editNote(row) {
    const aid = row.dataset.said, it = findItem(aid); if (!it) return;
    const next = row.nextElementSibling;
    if (next && next.classList.contains("stnote")) next.remove();
    row.insertAdjacentHTML("afterend", `<div class="stedit"><textarea maxlength="4000" placeholder="Your own note — why it matters, a link to the syllabus, a fact to remember…">${H(it.my_note || "")}</textarea>
      <div class="row"><button data-save="1">Save note</button><button class="ghost" data-cancel="1">Cancel</button>${it.my_note ? '<button class="ghost" data-clear="1">Delete note</button>' : ""}</div></div>`);
    const box = row.nextElementSibling, ta = box.querySelector("textarea");
    ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
    const save = async text => {
      try {
        const r = await call("PUT", `/api/articles/${aid}/note`, { note: text, title: it.title || "", url: it.url || "", source: it.source || "", published: it.published || null });
        it.my_note = r.note; repaint(aid);
        T().success(r.note ? "Note saved" : "Note deleted", { body: (it.title || "").slice(0, 90), duration: 2500 });
      } catch (e) { T().error("Couldn't save the note", { body: e.message }); }
    };
    box.querySelector("[data-save]").onclick = () => save(ta.value);
    box.querySelector("[data-cancel]").onclick = () => repaint(aid);
    box.querySelector("[data-clear]") && (box.querySelector("[data-clear]").onclick = () => save(""));
    ta.addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) save(ta.value); if (e.key === "Escape") repaint(aid); });
  }

  // ---------- concepts modal ----------
  const ov = document.createElement("div");
  ov.className = "overlay"; ov.id = "cpv"; ov.hidden = true;
  ov.innerHTML = `<div class="modal cpm" role="dialog" aria-label="Concepts behind this news"><div class="mh"><b>🧠 Concepts behind this news</b><button class="x" id="cpClose" aria-label="Close">✕</button></div>
    <div class="cpbody" id="cpBody"></div><div class="mfoot">Concept notes come only from the linked Wikipedia articles; questions are fact-checked against them and the news report.</div></div>`;
  document.body.appendChild(ov);
  const close = () => { ov.hidden = true; };
  document.getElementById("cpClose").onclick = close;
  ov.addEventListener("mousedown", e => { if (e.target === ov) close(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !ov.hidden) close(); });

  function drawConcepts(d, it) {
    const body = document.getElementById("cpBody");
    if (!d.concepts?.length) { body.innerHTML = `<div class="cpwait">No static concepts could be grounded for this story.</div>`; return; }
    body.innerHTML = `<div class="cpnews">News: <a href="${H(link(d.news?.url || it?.url))}" target="_blank" rel="noopener">${H(d.news?.title || it?.title || "")}</a> · ${H(d.news?.source || it?.source || "")}</div>
      ${d.concepts.map(c => `<div class="cpc"><h4>${H(c.name)}<a href="${H(link(c.url))}" target="_blank" rel="noopener">Wikipedia: ${H(c.title)} ↗</a></h4>
        ${c.why ? `<div class="why">${H(c.why)}</div>` : ""}<ul>${(c.notes || []).map(n => `<li>${H(n)}</li>`).join("")}</ul>
        ${c.link ? `<div class="link"><b>Link to the news:</b> ${H(c.link)}</div>` : ""}</div>`).join("")}
      ${d.questions?.length ? `<div class="cplab">Practice — click an option</div>` + d.questions.map((q, i) => `<div class="cpq" data-q="${i}">
        <div class="stem">${i + 1}. ${H(q.question)}</div>${q.statements?.length ? `<ol>${q.statements.map(s => `<li>${H(s)}</li>`).join("")}</ol>` : ""}${q.tail ? `<div><b>${H(q.tail)}</b></div>` : ""}
        ${q.options.map((o, k) => `<div class="opt" data-k="${k}"><b>(${L[k]})</b><span>${H(o)}</span></div>`).join("")}
        <div class="why">${H(q.explanation)}</div>
        <div class="src">${(q.sources || []).map(s => `${s.date ? H(s.date) + " · " : ""}${H(s.source)} — <a href="${H(link(s.url))}" target="_blank" rel="noopener">${H(s.title)}</a>`).join("<br>")}</div></div>`).join("")
      : `<div class="cplab">No practice questions passed the fact-check for this story.</div>`}`;
    body.onclick = e => {
      const opt = e.target.closest(".opt"), box = e.target.closest(".cpq"); if (!opt || !box || box.classList.contains("done")) return;
      const q = d.questions[+box.dataset.q], k = +opt.dataset.k;
      box.classList.add("done");
      box.querySelectorAll(".opt").forEach(o => { const j = +o.dataset.k; if (j === q.answer) o.classList.add("right"); else if (j === k) o.classList.add("wrong"); });
      if (k === q.answer) T().success("Correct!", { duration: 1500 }); else T().info("Not quite — see the explanation", { icon: "📘", duration: 2000 });
    };
  }

  async function openConcepts(aid) {
    const it = findItem(aid);
    ov.hidden = false;
    const body = document.getElementById("cpBody");
    body.innerHTML = `<div class="cpwait">Finding the static concepts behind this story…<br><small>Reading reference articles and writing practice questions — about 20–40 seconds the first time.</small></div>`;
    const tid = T().loading("Finding the concepts behind this news", { body: (it?.title || "").slice(0, 90) });
    try {
      let d = await call("GET", `/api/concepts/${aid}`);
      if (d.missing) d = await call("POST", `/api/concepts/${aid}`);
      T().success("Concepts ready", { id: tid, body: `${d.concepts.length} concept${d.concepts.length === 1 ? "" : "s"} · ${d.questions.length} practice question${d.questions.length === 1 ? "" : "s"}`, duration: 2500 });
      if (!ov.hidden) drawConcepts(d, it);
    } catch (e) {
      T().error("Couldn't find the concepts", { id: tid, body: e.message });
      body.innerHTML = `<div class="cpwait">${H(e.message)}</div>`;
    }
  }

  document.addEventListener("click", e => {
    const t = e.target.closest("[data-concepts],[data-note]"); if (!t) return;
    const row = t.closest(".strow"); if (!row) return;
    e.preventDefault();
    if (t.dataset.concepts) openConcepts(row.dataset.said); else editNote(row);
  });

  // ---------- revision PDF ----------
  const rp = document.createElement("div");
  rp.className = "overlay"; rp.id = "rpv"; rp.hidden = true;
  const now = new Date(), thisMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  const R = { range: "month", month: thisMonth, start: "", end: "", group: "keywords", scope: "tagged" };
  rp.innerHTML = `<div class="modal" role="dialog" aria-label="Revision PDF" style="max-width:600px"><div class="mh"><b>📄 Revision PDF</b><button class="x" id="rpClose" aria-label="Close">✕</button></div>
    <div class="rpbody"><p style="margin:0 0 6px;color:var(--mute);font-size:.9rem">Your tagged and annotated articles as a printable PDF — summary, key points, Prelims facts, Mains angle, the static concepts you opened, your notes and keywords.</p>
      <div class="qrow"><label class="t">Period</label><div class="rpseg" id="rpRange"><button data-r="month" class="on">A month</button><button data-r="custom">Custom dates</button></div>
        <div style="margin-top:10px" id="rpMonthBox"><input type="month" id="rpMonth" value="${thisMonth}" max="${thisMonth}"></div>
        <div style="margin-top:10px" id="rpCustomBox" hidden><input type="date" id="rpStart"> to <input type="date" id="rpEnd"></div></div>
      <div class="qrow"><label class="t">Group by</label><div class="rpseg" id="rpGroup"><button data-g="keywords" class="on">My keywords</button><button data-g="syllabus">UPSC syllabus tag</button></div></div>
      <div class="qrow"><label class="t">Include</label><div class="rpseg" id="rpScope"><button data-s="tagged" class="on">Only articles I tagged or annotated</button><button data-s="all">Every article I viewed</button></div></div>
      <button class="rpgo" id="rpGo">Download PDF</button></div></div>`;
  document.body.appendChild(rp);
  const seg = (id, key, attr) => document.getElementById(id).onclick = e => { const b = e.target.closest(`[data-${attr}]`); if (!b) return;
    R[key] = b.dataset[attr]; document.getElementById(id).querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    if (key === "range") { document.getElementById("rpMonthBox").hidden = R.range !== "month"; document.getElementById("rpCustomBox").hidden = R.range === "month"; } };
  seg("rpRange", "range", "r"); seg("rpGroup", "group", "g"); seg("rpScope", "scope", "s");
  document.getElementById("rpClose").onclick = () => { rp.hidden = true; };
  rp.addEventListener("mousedown", e => { if (e.target === rp) rp.hidden = true; });
  document.getElementById("rpGo").onclick = async () => {
    const q = new URLSearchParams({ group: R.group, scope: R.scope });
    if (R.range === "month") q.set("month", document.getElementById("rpMonth").value);
    else { q.set("start", document.getElementById("rpStart").value); q.set("end", document.getElementById("rpEnd").value); }
    const go = document.getElementById("rpGo"); go.disabled = true;
    const tid = T().loading("Building your revision PDF", { body: "Collecting your articles, notes and concepts…" });
    try {
      const r = await fetch("/api/export/pdf?" + q);
      if (r.status === 401) { location.href = "/login"; return; }
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(typeof d.detail === "string" ? d.detail : r.statusText); }
      const blob = await r.blob(), name = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "dispatch-revision.pdf";
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
      document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      T().success("Revision PDF downloaded", { id: tid, body: name });
    } catch (e) { T().error("Couldn't build the PDF", { id: tid, body: e.message }); }
    go.disabled = false;
  };
  window.openRevisionPdf = () => { rp.hidden = false; };
  document.getElementById("openPdf")?.addEventListener("click", () => { document.getElementById("drop").hidden = true; rp.hidden = false; });

  // cards drawn before this script loaded get their study rows
  if (typeof lastData !== "undefined" && lastData && typeof render === "function") render(lastData);
})();
