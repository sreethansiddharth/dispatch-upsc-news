/* Dispatch · Quiz agent UI — create, schedule, take (timed) and review UPSC-level GK quizzes built from real news. */
(() => {
  const q$ = s => document.querySelector(s);
  const h = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const link = u => /^https?:\/\//i.test(u || "") ? u : "#";

  async function call(method, path, body) {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : Array.isArray(d.detail) ? d.detail.map(x => x.msg).join("; ") : r.statusText);
    return d;
  }
  const GET = p => call("GET", p);
  const noop = () => {};
  const T = () => window.dtoast || { success: noop, error: noop, loading: noop, info: noop, warn: noop, dismiss: noop };
  const ask = (title, o = {}) => window.dtoast?.confirm ? window.dtoast.confirm(title, o) : Promise.resolve(window.confirm(o.body ? `${title}\n${o.body}` : title));

  // ---------- state ----------
  let OPT = null;
  const S = { tab: "new", poll: null, timer: null, run: null };
  const saved = JSON.parse(localStorage.getItem("quizForm") || "{}");
  const F = { period: "month", start: "", end: "", questions: 10, types: ["mcq", "statements"], topics: [], difficulty: "upsc",
              duration: 12, durTouched: false, ...saved };
  const saveForm = () => localStorage.setItem("quizForm", JSON.stringify(F));
  const fmtDate = iso => new Date(iso + "T12:00:00").toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  const mmss = s => `${Math.floor(s / 60)}:${String(Math.max(0, s % 60)).padStart(2, "0")}`;
  const L = ["a", "b", "c", "d"];

  // ---------- shell: button in the top bar + overlay ----------
  const btn = document.createElement("button");
  btn.className = "btn"; btn.id = "quizBtn"; btn.title = "UPSC GK quizzes from real news";
  btn.innerHTML = `📝<span class="lbl"> Quizzes</span><b class="qbadge" hidden></b>`;
  q$("#theme").before(btn);
  const ov = document.createElement("div");
  ov.className = "overlay qz"; ov.id = "qz"; ov.hidden = true;
  ov.innerHTML = `<div class="qmodal" role="dialog" aria-label="Quizzes"><div class="qhead"><div><b id="qzTitle">Quiz desk</b><small id="qzSub">UPSC-level GK from real news</small></div>
    <button class="x" id="qzClose" aria-label="Close">✕</button></div><div class="qbody" id="qzBody"></div></div>`;
  document.body.appendChild(ov);
  const body = () => q$("#qzBody");
  const head = (t, s) => { q$("#qzTitle").textContent = t; q$("#qzSub").textContent = s; };

  function stopTimers() { clearInterval(S.poll); S.poll = null; clearInterval(S.timer); S.timer = null; }
  async function close() {
    if (S.run && !S.run.done) {
      if (S.asking) return;
      S.asking = true;
      const leave = await ask("Leave the quiz?", { body: "Your answers are saved and the timer keeps running — resume any time from My quizzes.", confirmLabel: "Leave", cancelLabel: "Keep going", icon: "⏸️" });
      S.asking = false;
      if (!leave) return;
    }
    stopTimers(); S.run = null; ov.hidden = true; watch();
  }
  q$("#qzClose").onclick = close;
  ov.addEventListener("mousedown", e => { if (e.target === ov) close(); });
  btn.onclick = () => open();
  async function open(tab) {
    ov.hidden = false;
    if (!OPT) { body().innerHTML = `<div class="qempty">Loading…</div>`; OPT = await GET("/api/quiz/options"); }
    home(tab || S.tab);
  }
  window.openQuiz = async id => { if (id) track(id); await open("mine"); if (id) waiting(id); };

  // ---------- home: tabs ----------
  function home(tab) {
    stopTimers(); S.run = null; S.tab = tab; body().onclick = null;
    head("Quiz desk", "UPSC-level GK · real news, reference texts and past papers · fact-checked");
    body().innerHTML = `<div class="qtabs">${[["new", "New quiz"], ["mine", "My quizzes"], ["progress", "Progress"], ["pyq", "PYQ bank"], ["sched", "Schedule"]]
      .map(([k, t]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${t}</button>`).join("")}</div><div id="qzTab"></div>`;
    body().querySelector(".qtabs").onclick = e => { const b = e.target.closest("[data-t]"); if (b) home(b.dataset.t); };
    ({ new: newForm, mine: myQuizzes, progress: progressTab, pyq: pyqTab, sched: schedule })[tab]();
  }

  // ---------- new quiz form ----------
  const periodDays = () => OPT.periods.find(p => p.id === F.period)?.days;
  function rangeText() {
    if (F.period === "custom") return F.start && F.end ? `${fmtDate(F.start)} – ${fmtDate(F.end)}` : "Pick a start and end date";
    const end = new Date(OPT.today + "T12:00:00"), start = new Date(end); start.setDate(end.getDate() - periodDays() + 1);
    return `${start.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })} – ${fmtDate(OPT.today)}`;
  }
  const checks = (list, sel, name) => list.map(o => `<label class="${sel.includes(o.id) ? "on" : ""}"><input type="checkbox" data-${name}="${o.id}" ${sel.includes(o.id) ? "checked" : ""}>${h(o.label)}</label>`).join("");
  function prefControls(src, withTopics = true) {
    const topics = src.topics.length ? src.topics : OPT.topics.map(t => t.id);
    return `
      <div class="qrow"><label>Question types</label><div class="checks" id="cTypes">${checks(OPT.types, src.types, "type")}</div></div>
      ${withTopics ? `<div class="qrow"><label>Topics</label><div class="checks" id="cTopics">${checks(OPT.topics, topics, "topic")}</div>
        <div style="margin-top:8px"><button class="linkbtn" type="button" id="cAll">Select all</button> · <button class="linkbtn" type="button" id="cNone">Clear</button></div></div>` : ""}
      <div class="qrow"><label>Difficulty</label><div class="seg" id="cDiff">${OPT.difficulty.map(d => `<button type="button" data-d="${d.id}" class="${src.difficulty === d.id ? "on" : ""}">${h(d.label)}</button>`).join("")}</div></div>`;
  }
  function bindPrefs(src, onChange) {
    const sync = () => {
      src.types = [...document.querySelectorAll("#cTypes input:checked")].map(i => i.dataset.type);
      if (q$("#cTopics")) src.topics = [...document.querySelectorAll("#cTopics input:checked")].map(i => i.dataset.topic);
      document.querySelectorAll(".checks label").forEach(l => l.classList.toggle("on", l.querySelector("input").checked));
      onChange && onChange();
    };
    q$("#cTypes").onchange = sync;
    if (q$("#cTopics")) {
      q$("#cTopics").onchange = sync;
      q$("#cAll").onclick = () => { document.querySelectorAll("#cTopics input").forEach(i => (i.checked = true)); sync(); };
      q$("#cNone").onclick = () => { document.querySelectorAll("#cTopics input").forEach(i => (i.checked = false)); sync(); };
    }
    q$("#cDiff").onclick = e => { const b = e.target.closest("[data-d]"); if (!b) return; src.difficulty = b.dataset.d;
      q$("#cDiff").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); onChange && onChange(); };
  }
  const MODE_INFO = {
    current: "Questions from real, dated news of the period, each fact-checked against its report.",
    linked: "News plus the static concept behind it (from Wikipedia) — the way UPSC really asks: “X was in the news. With reference to &lt;concept&gt;, consider the following statements…”.",
    static: "Core syllabus questions — Polity, History, Geography, Economy, Environment, Science, Budget &amp; Survey — written only from reference texts and fact-checked.",
    pyq: "Real questions from the official UPSC Prelims GS Paper I. Answers are AI-derived and clearly labelled unless you import the official key in the PYQ tab.",
    weak: "Concentrates on the topics you score lowest in (see the Progress tab), mixing news and static questions.",
  };
  const GO_LABEL = { current: "Generate quiz from real news", linked: "Generate news + concepts quiz", static: "Generate static GK quiz",
                     pyq: "Start PYQ practice", weak: "Generate weak-area quiz" };
  function newForm() {
    F.mode = F.mode || "current"; F.subjects = F.subjects || []; F.years = F.years || []; if (F.calibrate === undefined) F.calibrate = true;
    const m = F.mode, gen = m !== "pyq", news = ["current", "linked", "weak"].includes(m), maxN = m === "pyq" ? 100 : 50;
    const periods = [...OPT.periods.map(p => ({ id: p.id, label: { week: "1 week", month: "1 month", "2m": "2 months", "3m": "3 months", "6m": "6 months", "1y": "1 year" }[p.id] || p.label })), { id: "custom", label: "Custom dates" }];
    const subjSel = F.subjects.length ? F.subjects : OPT.subjects.map(x => x.id);
    q$("#qzTab").innerHTML = `
      <div class="qrow"><label>Quiz type</label><div class="seg" id="fMode">${OPT.modes.map(x => `<button type="button" data-m="${x.id}" class="${m === x.id ? "on" : ""}">${h(x.label)}</button>`).join("")}</div>
        <p class="qhint" style="margin:8px 0 0">${MODE_INFO[m]}</p></div>
      ${news ? `<div class="qrow"><label>${m === "weak" ? "News timeline (for the current-affairs part)" : "Timeline"}</label><div class="seg" id="fPeriod">${periods.map(p => `<button type="button" data-p="${p.id}" class="${F.period === p.id ? "on" : ""}">${p.label}</button>`).join("")}</div>
        <div id="fCustom" style="margin-top:10px" ${F.period === "custom" ? "" : "hidden"}><input type="date" id="fStart" max="${OPT.today}" value="${h(F.start)}"> <span class="qhint">to</span> <input type="date" id="fEnd" max="${OPT.today}" value="${h(F.end)}"></div>
        <div class="qhint" style="margin:8px 0 0" id="fRange">${h(rangeText())}</div></div>` : ""}
      ${m === "static" ? `<div class="qrow"><label>Subjects</label><div class="checks" id="cSubj">${checks(OPT.subjects, subjSel, "subj")}</div></div>` : ""}
      ${m === "pyq" ? (OPT.pyq_years.length ? `<div class="qrow"><label>UPSC papers (GS Paper I)</label><div class="checks" id="cYears">${checks(OPT.pyq_years.map(y => ({ id: String(y), label: "Prelims " + y })), F.years.length ? F.years.map(String) : OPT.pyq_years.map(String), "year")}</div></div>
          <div class="qrow"><label>Subjects</label><div class="checks" id="cSubj">${checks(OPT.pyq_subjects, F.subjects.filter(x => OPT.pyq_subjects.some(s => s.id === x)).length ? F.subjects : OPT.pyq_subjects.map(x => x.id), "subj")}</div></div>`
        : `<div class="qwarn">The PYQ bank isn't built yet. Open the <b>PYQ bank</b> tab to build it from the official UPSC papers.</div>`) : ""}
      <div class="qrow"><label>Number of questions</label><input type="number" id="fN" min="5" max="${maxN}" value="${Math.min(F.questions, maxN)}">
        <span class="seg" style="display:inline-flex;margin-left:8px">${[10, 20, 25, 50, ...(m === "pyq" ? [100] : [])].map(n => `<button type="button" data-n="${n}">${n}</button>`).join("")}</span></div>
      ${gen ? prefControls(F, m === "current" || m === "linked") : ""}
      ${gen ? `<div class="qrow"><label class="qcal" style="display:flex;gap:10px;align-items:flex-start;text-transform:none;letter-spacing:0;font-family:var(--sans);font-size:.9rem;color:var(--ink);font-weight:400">
          <input type="checkbox" id="fCal" ${F.calibrate ? "checked" : ""} style="margin-top:3px"> <span><b>Match real UPSC papers</b> — use genuine past Prelims questions as style examples and their subject weightage (needs the PYQ bank).</span></label></div>` : ""}
      <div class="qrow"><label>Time limit (minutes)</label><input type="number" id="fDur" min="0" max="240" value="${F.duration}">
        <span class="qhint">0 = no time limit · UPSC Prelims pace is 1.2 minutes a question (100 in 120 min)</span></div>
      <div class="qerr" id="fErr"></div>
      <button class="qgo" id="fGo" ${m === "pyq" && !OPT.pyq_years.length ? "disabled" : ""}>${GO_LABEL[m]}</button>
      <p class="qnote">${m === "pyq" ? "Real past questions from upsc.gov.in. Each answer shows whether it is the official key or AI-derived." :
        "Every question is written only from its sources (real dated news and/or reference texts) and fact-checked against them; anything that can't be confirmed is dropped. Each answer links to its source. It takes about 1–3 minutes."}</p>`;
    const autoDur = () => { if (!F.durTouched) { F.duration = Math.round(F.questions * 1.2); q$("#fDur").value = F.duration; } };
    q$("#fMode").onclick = e => { const b = e.target.closest("[data-m]"); if (!b) return; F.mode = b.dataset.m; if (F.mode === "pyq") F.subjects = []; saveForm(); newForm(); };
    if (q$("#fPeriod")) {
      q$("#fPeriod").onclick = e => { const b = e.target.closest("[data-p]"); if (!b) return; F.period = b.dataset.p;
        q$("#fPeriod").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); q$("#fCustom").hidden = F.period !== "custom";
        q$("#fRange").textContent = rangeText(); saveForm(); };
      q$("#fStart").onchange = e => { F.start = e.target.value; q$("#fRange").textContent = rangeText(); saveForm(); };
      q$("#fEnd").onchange = e => { F.end = e.target.value; q$("#fRange").textContent = rangeText(); saveForm(); };
    }
    const syncChecks = () => {
      if (q$("#cSubj")) F.subjects = [...document.querySelectorAll("#cSubj input:checked")].map(i => i.dataset.subj);
      if (q$("#cYears")) F.years = [...document.querySelectorAll("#cYears input:checked")].map(i => +i.dataset.year);
      document.querySelectorAll("#qzTab .checks label").forEach(l => l.classList.toggle("on", l.querySelector("input").checked)); saveForm();
    };
    q$("#cSubj") && (q$("#cSubj").onchange = syncChecks); q$("#cYears") && (q$("#cYears").onchange = syncChecks);
    q$("#fCal") && (q$("#fCal").onchange = e => { F.calibrate = e.target.checked; saveForm(); });
    q$("#fN").oninput = e => { F.questions = +e.target.value || 0; autoDur(); saveForm(); };
    document.querySelectorAll("[data-n]").forEach(b => (b.onclick = () => { F.questions = +b.dataset.n; q$("#fN").value = F.questions; autoDur(); saveForm(); }));
    q$("#fDur").oninput = e => { F.duration = Math.max(0, +e.target.value || 0); F.durTouched = true; saveForm(); };
    if (gen) bindPrefs(F, saveForm);
    q$("#fGo").onclick = async () => {
      q$("#fErr").textContent = "";
      if (gen && !F.types.length) return (q$("#fErr").textContent = "Pick at least one question type.");
      if (F.questions < 5 || F.questions > maxN) return (q$("#fErr").textContent = `Choose between 5 and ${maxN} questions.`);
      if (news && F.period === "custom" && !(F.start && F.end)) return (q$("#fErr").textContent = "Pick a start and an end date.");
      if (m === "static" && !F.subjects.length && !subjSel.length) return (q$("#fErr").textContent = "Pick at least one subject.");
      q$("#fGo").disabled = true; q$("#fGo").textContent = "Starting…";
      try {
        const { id } = await call("POST", "/api/quizzes", { mode: m, period: F.period, start: F.start || null, end: F.end || null, questions: F.questions,
          types: F.types, topics: m === "current" || m === "linked" ? F.topics : [], subjects: m === "static" ? (F.subjects.length ? F.subjects : subjSel) : m === "pyq" ? F.subjects : [],
          years: m === "pyq" ? F.years : [], calibrate: F.calibrate, difficulty: F.difficulty, duration: F.duration });
        if (m === "pyq") { watch(); startQuiz(id); return; }
        track(id, m === "static" ? "Reading reference texts and writing questions…" : "Preparing your quiz from real news…");
        waiting(id);
      } catch (e) { q$("#fErr").textContent = e.message; T().error("Couldn't start the quiz", { body: e.message }); q$("#fGo").disabled = false; q$("#fGo").textContent = GO_LABEL[m]; }
    };
  }

  // ---------- progress: accuracy by topic, trend, weak areas ----------
  const bar = (name, pct, extra, weak) => `<div><span>${h(name)}${weak ? ' <b style="color:var(--a2)">· weak</b>' : ""}</span><i style="--w:${pct}%"></i><span>${extra}</span></div>`;
  function spark(hist) {
    if (hist.length < 2) return "";
    const W = 640, H = 90, xs = i => 8 + i * (W - 16) / (hist.length - 1), ys = p => H - 8 - p * (H - 16) / 100;
    const pts = hist.map((x, i) => `${xs(i).toFixed(1)},${ys(x.percent).toFixed(1)}`).join(" ");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="Score trend" style="display:block;margin:6px 0 2px">
      <line x1="0" x2="${W}" y1="${ys(50)}" y2="${ys(50)}" stroke="var(--line)" stroke-dasharray="4 4"/>
      <polyline points="${pts}" fill="none" stroke="var(--a1)" stroke-width="2.2"/>
      ${hist.map((x, i) => `<circle cx="${xs(i)}" cy="${ys(x.percent)}" r="3.2" fill="var(--a2)"><title>${h(x.title)} · ${x.percent}%</title></circle>`).join("")}</svg>`;
  }
  async function progressTab() {
    const box = q$("#qzTab"); box.innerHTML = `<div class="qempty">Loading…</div>`;
    let d;
    try { d = await GET("/api/progress"); } catch (e) { box.innerHTML = `<div class="qempty">${h(e.message)}</div>`; return; }
    const weakNames = new Set(d.weak.map(w => w.name));
    const wt = Object.entries(d.pyq_weightage || {}).sort((a, b) => b[1] - a[1]);
    box.innerHTML = (d.attempts ? `
      <div class="qscore" style="padding-top:4px"><big>${d.accuracy}%</big><span><b>${d.attempts}</b> quizzes</span><span><b>${d.questions_seen}</b> questions</span>
        <span>last: <b>${d.history.length ? d.history[d.history.length - 1].percent + "%" : "—"}</b></span></div>
      <div class="qlab" style="margin-top:14px">Score trend (last ${d.history.length} quizzes)</div>${spark(d.history) || '<p class="qhint">Take another quiz to see a trend.</p>'}
      <div class="qlab" style="margin-top:16px">Weak areas</div>
      ${d.weak.length ? `<p style="margin:4px 0 10px">${d.weak.map(w => `<b>${h(w.name)}</b> (${w.accuracy}%)`).join(" · ")}</p><button class="qgo" id="pWeak" style="margin-top:0">Practice my weak areas</button>`
        : `<p class="qhint">No weak areas yet — a topic needs at least 3 answered questions and under 70% accuracy.</p>`}
      <div class="qlab" style="margin-top:18px">Accuracy by topic</div><div class="qbars">${d.topics.map(t => bar(t.name, t.accuracy, `${t.correct}/${t.seen}`, weakNames.has(t.name))).join("")}</div>
      <div class="qlab" style="margin-top:12px">By question type</div><div class="qbars">${d.types.map(t => bar(t.name, t.accuracy, `${t.correct}/${t.seen}`)).join("")}</div>`
      : `<div class="qempty" style="padding:30px 10px">No results yet — take a quiz and your accuracy by topic, trend and weak areas appear here.</div>`)
      + (wt.length ? `<div class="qlab" style="margin-top:18px">Real UPSC GS-I subject mix (from the PYQ bank) — what to weigh your preparation by</div>
          <div class="qbars">${wt.map(([k, v]) => bar(k, Math.round(v * 100), Math.round(v * 100) + "%")).join("")}</div>` : "");
    q$("#pWeak") && (q$("#pWeak").onclick = async () => {
      q$("#pWeak").disabled = true;
      try {
        const { id } = await call("POST", "/api/quizzes", { mode: "weak", period: F.period === "custom" ? "3m" : F.period, questions: 10,
          types: F.types.length ? F.types : ["mcq", "statements"], difficulty: F.difficulty || "upsc", duration: 12, calibrate: true });
        track(id, "Building a quiz on your weak areas…"); waiting(id);
      } catch (e) { T().error("Couldn't build the quiz", { body: e.message }); q$("#pWeak").disabled = false; }
    });
  }

  // ---------- PYQ bank: build from upsc.gov.in, import an official key ----------
  async function pyqTab() {
    const box = q$("#qzTab");
    let d;
    try { d = await GET("/api/pyq/status"); } catch (e) { box.innerHTML = `<div class="qempty">${h(e.message)}</div>`; return; }
    const b = d.building || {};
    box.innerHTML = `<p class="qnote" style="margin:0 0 10px">Real questions from the official UPSC Civil Services (Preliminary) <b>GS Paper I</b> papers published on upsc.gov.in, transcribed from the scanned papers.
        UPSC's official answer keys are only online for a short time, so answers are <b>AI-derived</b>: two different models answer each question and it is marked when they disagree.
        If you saved an official key, import it below — it replaces the AI answers.</p>
      ${b.running ? `<div class="qwarn">Building… ${h(b.step)}</div>` : b.error ? `<div class="qwarn">Last build failed: ${h(b.error)}</div>` : ""}
      <table class="qtable"><thead><tr><th>Paper</th><th>Questions</th><th>Official key</th><th>AI · 2 models agree</th><th>AI · uncertain</th></tr></thead><tbody>
      ${d.years.length ? d.years.map(y => `<tr><td>Prelims ${y.year} · GS-I</td><td>${y.questions}</td><td>${y.official || 0}</td><td>${y.ai_agree || 0}</td><td>${y.ai_uncertain || 0}</td></tr>`).join("")
        : `<tr><td colspan="5"><small>No papers yet.</small></td></tr>`}</tbody></table>
      <button class="qgo" id="yBuild" ${b.running ? "disabled" : ""}>${d.years.length ? "Refresh from upsc.gov.in" : "Build the PYQ bank from upsc.gov.in"}</button>
      <span class="qhint">Takes several minutes per paper (transcription + two answer passes).</span>
      <div class="qlab" style="margin-top:22px">Import an official answer key</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start">
        <select id="yYear" style="font:inherit;padding:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink)">${d.years.map(y => `<option>${y.year}</option>`).join("")}</select>
        <textarea id="yKey" rows="4" style="flex:1;min-width:240px;font:inherit;font-size:.88rem;padding:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink)" placeholder="One per line or comma-separated, e.g.  1 a, 2 c, 3 b …  (use the key for the same booklet series as the paper on upsc.gov.in)"></textarea>
        <button class="qgo" id="yImport" style="margin:0" ${d.years.length ? "" : "disabled"}>Import</button></div>`;
    q$("#yBuild").onclick = async () => { await call("POST", "/api/pyq/build"); T().loading("Building the PYQ bank", { id: "pyqb", body: "Downloading and transcribing the official papers…" }); pyqTab(); };
    q$("#yImport").onclick = async () => {
      try { const r = await call("POST", "/api/pyq/key", { year: +q$("#yYear").value, text: q$("#yKey").value });
        T().success("Official key imported", { body: `${r.updated} answers now use the official key.` }); pyqTab(); OPT = await GET("/api/quiz/options");
      } catch (e) { T().error("Couldn't import the key", { body: e.message }); }
    };
    clearInterval(S.poll);
    if (b.running) S.poll = setInterval(() => { if (S.tab === "pyq") pyqTab(); }, 6000);
    else { T().dismiss("pyqb"); if (d.years.length) OPT.pyq_years = d.years.map(y => y.year); }
  }

  // ---------- my quizzes ----------
  async function myQuizzes() {
    const box = q$("#qzTab"); box.innerHTML = `<div class="qempty">Loading…</div>`;
    let rows;
    try { rows = await GET("/api/quizzes"); } catch (e) { box.innerHTML = `<div class="qempty">${h(e.message)}</div>`; return; }
    if (!rows.length) { box.innerHTML = `<div class="qempty">No quizzes yet. Create one in “New quiz”, or switch on a schedule.</div>`; return; }
    box.innerHTML = rows.map(r => {
      const pill = r.status === "generating" ? `<span class="qpill gen">Preparing</span>` : r.status === "failed" ? `<span class="qpill fail">Failed</span>`
        : !r.attempts ? `<span class="qpill new">New</span>` : "";
      const sch = r.kind === "scheduled" ? `<span class="qpill sch">Scheduled</span>` : "";
      const info = r.status === "generating" ? h(r.stage_note || "Preparing…") : r.status === "failed" ? h(r.error || "Something went wrong.")
        : `${r.count} questions · ${r.duration ? r.duration + " min" : "no time limit"}${r.attempts ? ` · best ${r.best}% · ${r.attempts} attempt${r.attempts > 1 ? "s" : ""}` : ""}`;
      return `<div class="qitem"><div>${pill}${sch}<b>${h(r.title)}</b><small>${info}</small></div><div class="qact">
        ${r.status === "ready" ? `<button class="pri" data-start="${r.id}">${r.attempts ? "Retake" : "Start"}</button>` : ""}
        ${r.status === "generating" ? `<button data-wait="${r.id}">View</button>` : ""}
        ${r.attempts ? `<button data-rev="${r.id}">Review</button>` : ""}
        <button class="del" data-del="${r.id}" title="Delete">✕</button></div></div>`;
    }).join("");
    box.onclick = async e => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.dataset.start) startQuiz(t.dataset.start);
      else if (t.dataset.wait) waiting(t.dataset.wait);
      else if (t.dataset.rev) { try { results(await GET(`/api/quizzes/${t.dataset.rev}/review`)); } catch (err) { alert(err.message); } }
      else if (t.dataset.del && await ask("Delete this quiz?", { body: "Its questions and your attempts will be removed.", confirmLabel: "Delete", cancelLabel: "Cancel", danger: true, icon: "🗑️" })) { await call("DELETE", `/api/quizzes/${t.dataset.del}`); T().info("Quiz deleted", { icon: "🗑️", duration: 2500 }); myQuizzes(); watch(); }
    };
    if (rows.some(r => r.status === "generating")) { clearInterval(S.poll); S.poll = setInterval(() => { if (S.tab === "mine" && !S.run) myQuizzes(); }, 5000); }
  }

  // ---------- schedule ----------
  async function schedule() {
    const box = q$("#qzTab"); box.innerHTML = `<div class="qempty">Loading…</div>`;
    let sc;
    try { sc = await GET("/api/quiz-schedule"); } catch (e) { box.innerHTML = `<div class="qempty">${h(e.message)}</div>`; return; }
    const names = { week: "Weekly", month: "Monthly", "2m": "Every 2 months", "3m": "Every 3 months", "6m": "Every 6 months", "1y": "Yearly" };
    const P = { types: sc.types, topics: sc.topics, difficulty: sc.difficulty };
    box.innerHTML = `<p class="qnote" style="margin:0 0 6px">Turn on the quizzes you want. Each one covers the news of its own period (e.g. the monthly quiz covers the last 30 days) and is prepared automatically while the app is running; the first one is prepared as soon as you save. They appear in “My quizzes”.</p>
      <table class="qtable"><thead><tr><th>On</th><th>Quiz</th><th>Questions</th><th>Minutes</th><th>Next quiz</th></tr></thead><tbody>
      ${Object.entries(sc.cadences).map(([k, c]) => `<tr><td><input type="checkbox" data-on="${k}" ${c.enabled ? "checked" : ""}></td><td>${names[k] || k}</td>
        <td><input type="number" min="5" max="50" data-qn="${k}" value="${c.questions}"></td><td><input type="number" min="0" max="240" data-qd="${k}" value="${c.duration}"></td>
        <td><small>${c.enabled && sc.next_due[k] ? new Date(sc.next_due[k]).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—"}</small></td></tr>`).join("")}
      </tbody></table>
      <div class="qlab" style="margin-top:18px">Settings for all scheduled quizzes</div>
      ${prefControls(P)}
      <div class="qerr" id="sErr"></div><button class="qgo" id="sSave">Save schedule</button>`;
    bindPrefs(P);
    q$("#sSave").onclick = async () => {
      const cad = {};
      Object.keys(sc.cadences).forEach(k => { cad[k] = { enabled: box.querySelector(`[data-on="${k}"]`).checked,
        questions: +box.querySelector(`[data-qn="${k}"]`).value, duration: +box.querySelector(`[data-qd="${k}"]`).value }; });
      if (!P.types.length) return (q$("#sErr").textContent = "Pick at least one question type.");
      q$("#sSave").disabled = true;
      try {
        await call("PUT", "/api/quiz-schedule", { cadences: cad, types: P.types, topics: P.topics, difficulty: P.difficulty });
        const on = Object.keys(cad).filter(k => cad[k].enabled).map(k => names[k]);
        T().success("Schedule saved", { body: on.length ? `${on.join(", ")} on. New quizzes are prepared automatically; you'll get a notification when each is ready.` : "All scheduled quizzes are off." });
        schedule(); setTimeout(watch, 4000);
      } catch (e) { q$("#sErr").textContent = e.message; q$("#sSave").disabled = false; T().error("Couldn't save the schedule", { body: e.message }); }
    };
  }

  // ---------- preparing ----------
  async function waiting(id) {
    stopTimers(); S.tab = "mine"; body().onclick = null;
    const steps = [["gathering", "Collecting sources — real news and/or reference texts"], ["writing", "Writing questions from those reports"], ["checking", "Fact-checking every question against its source"], ["ready", "Ready"]];
    const draw = d => {
      head(d.title, d.status === "ready" ? "Ready" : d.status === "failed" ? "Couldn't prepare this quiz" : "Being prepared");
      const at = Math.max(0, steps.findIndex(s => s[0] === d.stage));
      body().innerHTML = `<div class="qbig">${d.status === "ready" ? "Your quiz is ready" : d.status === "failed" ? "Something went wrong" : "Preparing your quiz…"}</div>
        <ul class="qsteps">${steps.map((s, i) => `<li class="${d.status === "ready" || i < at ? "done" : i === at && d.status !== "failed" ? "now" : ""}"><i>${d.status === "ready" || i < at ? "✓" : i + 1}</i>${s[1]}</li>`).join("")}</ul>
        ${d.status === "failed" ? `<div class="qwarn">${h(d.error)}</div>` : `<p class="qnote">${h(d.stage_note || "")}</p>`}
        ${d.status === "ready" ? `<p>${d.count} questions · ${d.params.duration ? d.params.duration + " minutes" : "no time limit"} · built from ${d.source_count} real news reports · ${h(d.type_labels.join(", "))}</p>
          ${d.verified ? "" : `<div class="qwarn">The fact-check step couldn't run for some questions, so those were left out.</div>`}
          <button class="qgo" id="wStart">Start quiz</button> ` : ""}
        <button class="qgo ghost" id="wBack">My quizzes</button>`;
      q$("#wBack").onclick = () => home("mine");
      if (q$("#wStart")) q$("#wStart").onclick = () => startQuiz(id);
    };
    const tick = async () => {
      try { const d = await GET(`/api/quizzes/${id}`); draw(d); if (d.status !== "generating") { clearInterval(S.poll); S.poll = null; watch(); } }
      catch (e) { body().innerHTML = `<div class="qempty">${h(e.message)}</div>`; clearInterval(S.poll); }
    };
    await tick();
    if (!S.poll) S.poll = setInterval(tick, 3000);
  }

  // ---------- taking a quiz ----------
  async function startQuiz(id) {
    stopTimers();
    let d;
    try { d = await call("POST", `/api/quizzes/${id}/start`); } catch (e) { T().error("Couldn't start the quiz", { body: e.message }); return; }
    if (ov.hidden) { ov.hidden = false; if (!OPT) OPT = await GET("/api/quiz/options"); }
    const store = JSON.parse(localStorage.getItem("qa_" + d.attempt_id) || "{}");
    S.run = { id, quiz: d.quiz, attempt: d.attempt_id, deadline: d.deadline ? new Date(d.deadline).getTime() : null,
              offset: new Date(d.server_now).getTime() - Date.now(), answers: store.answers || Array(d.quiz.questions.length).fill(null),
              marked: new Set(store.marked || []), cur: store.cur || 0, done: false, startedAt: new Date(d.started_at).getTime() };
    head(d.quiz.title, `${d.quiz.questions.length} questions · ${d.quiz.params.duration ? d.quiz.params.duration + " min" : "untimed"}`);
    T().dismiss("qz-" + id);                                   // the "ready" toast has done its job
    if (store.answers) T().info("Picked up where you left off", { icon: "↩️", body: `${store.answers.filter(a => a != null).length} answers restored.`, duration: 3500 });
    else T().info("Quiz started — good luck!", { icon: "⏱️", body: d.deadline ? `${d.quiz.params.duration} minutes on the clock.` : "No time limit.", duration: 3000 });
    drawRun();
    if (S.run.deadline) { tickTimer(); S.timer = setInterval(tickTimer, 500); }
  }
  const persistRun = () => { const r = S.run; localStorage.setItem("qa_" + r.attempt, JSON.stringify({ answers: r.answers, marked: [...r.marked], cur: r.cur })); };
  function tickTimer() {
    const r = S.run; if (!r || r.done) return;
    const left = Math.round((r.deadline - (Date.now() + r.offset)) / 1000);
    const el = q$("#qTimer"); if (el) { el.textContent = mmss(Math.max(0, left)); el.classList.toggle("low", left <= 60); }
    const answered = r.answers.filter(a => a != null).length, total = r.answers.length;
    if (left <= 300 && left > 60 && !r.warned5 && (r.deadline - r.startedAt) > 360000) { r.warned5 = true; T().warn("5 minutes left", { body: `${answered} of ${total} answered.` }); }
    if (left <= 60 && left > 0 && !r.warned1) { r.warned1 = true; T().warn("1 minute left!", { body: total - answered ? `${total - answered} still unanswered.` : "Everything is answered — submit when ready." }); }
    if (left <= 0) submit(true);
  }
  function drawRun() {
    const r = S.run, qs = r.quiz.questions, q = qs[r.cur], tl = { mcq: "Single answer", statements: "Statement-based", match: "Match the pairs", true_false: "True / False", pyq: "Previous-year UPSC question" };
    body().innerHTML = `<div class="qbar"><div class="t">${r.answers.filter(a => a != null).length} of ${qs.length} answered${r.marked.size ? ` · ${r.marked.size} marked for review` : ""}</div>${r.deadline ? `<span class="qtimer" id="qTimer">--:--</span>` : `<span class="qhint">No time limit</span>`}
        <button class="qgo" style="margin:0;padding:9px 14px" id="qSubmit">Submit</button></div>
      <div class="qgrid"><div class="qpal">${qs.map((_, i) => `<button data-go="${i}" class="${r.answers[i] != null ? "ans" : ""} ${i === r.cur ? "cur" : ""} ${r.marked.has(i) ? "mk" : ""}">${i + 1}</button>`).join("")}
          <div class="qlegend">■ answered · ● marked for review<br>${r.answers.filter(a => a != null).length} of ${qs.length} answered<br>Keys: 1-4 or A-D to answer, ← → to move</div></div>
        <div class="qcard"><div class="qmeta">Question ${r.cur + 1} of ${qs.length} · ${tl[q.type]} · ${h(q.topic)}</div>
          <div class="qstem">${h(q.question)}</div>
          ${q.statements.length ? `<ol class="qst">${q.statements.map(s => `<li>${h(s)}</li>`).join("")}</ol>` : ""}
          ${q.tail ? `<div class="qtail">${h(q.tail)}</div>` : ""}
          <div class="qopts">${q.options.map((o, i) => `<div class="qopt ${r.answers[r.cur] === i ? "sel" : ""}" data-pick="${i}"><b>(${L[i]})</b><span>${h(o)}</span></div>`).join("")}</div>
          <div class="qnav"><button data-nav="-1" ${r.cur === 0 ? "disabled" : ""}>‹ Previous</button>
            <button data-mark="1">${r.marked.has(r.cur) ? "Unmark" : "Mark for review"}</button><button data-clear="1">Clear answer</button>
            <button class="pri" data-nav="1" ${r.cur === qs.length - 1 ? "disabled" : ""}>Next ›</button></div></div></div>`;
    body().onclick = e => {
      const t = e.target.closest("[data-go],[data-pick],[data-nav],[data-mark],[data-clear],#qSubmit"); if (!t) return;
      if (t.id === "qSubmit") return submit(false);
      if (t.dataset.go) r.cur = +t.dataset.go;
      else if (t.dataset.pick) r.answers[r.cur] = +t.dataset.pick;
      else if (t.dataset.nav) r.cur = Math.min(qs.length - 1, Math.max(0, r.cur + +t.dataset.nav));
      else if (t.dataset.mark) r.marked.has(r.cur) ? r.marked.delete(r.cur) : r.marked.add(r.cur);
      else if (t.dataset.clear) r.answers[r.cur] = null;
      persistRun(); drawRun(); if (r.deadline) tickTimer();
    };
  }
  document.addEventListener("keydown", e => {
    const r = S.run; if (ov.hidden || !r || r.done || /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
    const k = e.key.toLowerCase(), n = r.quiz.questions[r.cur].options.length;
    if (/^[1-4]$/.test(k) && +k <= n) r.answers[r.cur] = +k - 1;
    else if (/^[a-d]$/.test(k) && L.indexOf(k) < n) r.answers[r.cur] = L.indexOf(k);
    else if (e.key === "ArrowRight") r.cur = Math.min(r.quiz.questions.length - 1, r.cur + 1);
    else if (e.key === "ArrowLeft") r.cur = Math.max(0, r.cur - 1);
    else return;
    e.preventDefault(); persistRun(); drawRun(); if (r.deadline) tickTimer();
  });
  async function submit(auto) {
    const r = S.run; if (!r || r.done) return;
    const blank = r.answers.filter(a => a == null).length;
    if (!auto) {
      if (S.asking) return;
      S.asking = true;
      const ok = await ask(blank ? "Submit with unanswered questions?" : "Submit your answers?", {
        body: blank ? `${blank} of ${r.answers.length} question${blank > 1 ? "s are" : " is"} still unanswered. Unanswered questions score 0 (no negative marking).`
                    : `All ${r.answers.length} questions answered. You can't change answers after submitting.`,
        confirmLabel: "Submit", cancelLabel: "Keep going", icon: "📨" });
      S.asking = false;
      if (!ok || r.done || S.run !== r) return;          // cancelled, or the timer already submitted it
    }
    r.done = true; stopTimers();
    const tid = T().loading(auto ? "Time's up — submitting your answers…" : "Submitting your answers…", { body: "Marking against the answer key." });
    body().innerHTML = `<div class="qempty">${auto ? "Time's up — " : ""}Marking your answers…</div>`;
    try {
      const res = await call("POST", `/api/quizzes/${r.id}/submit`, { attempt_id: r.attempt, answers: r.answers });
      localStorage.removeItem("qa_" + r.attempt);
      const sc = res.score;
      if (auto) T().warn("Time's up", { body: "Your answers were submitted automatically." });
      T().success(`Submitted! You scored ${sc.correct}/${sc.total} · ${sc.percent}%`, { id: tid, icon: sc.percent >= 70 ? "🏆" : sc.percent >= 40 ? "🎯" : "📚",
        body: `UPSC marks ${sc.upsc_marks} / ${sc.upsc_max} · ${sc.wrong} wrong, ${sc.unanswered} skipped. ${sc.percent >= 70 ? "Excellent work!" : sc.percent >= 40 ? "Good effort — review the explanations below." : "Keep going — the sources below are worth a read."}`, duration: 9000 });
      S.run = null; results(res); watch();
    } catch (e) { r.done = false; T().error("Couldn't submit your answers", { id: tid, body: e.message }); body().innerHTML = `<div class="qwarn">Couldn't submit: ${h(e.message)}</div><button class="qgo" id="retry">Try again</button>`; q$("#retry").onclick = () => submit(true); }
  }

  // ---------- results ----------
  function results(res) {
    stopTimers(); body().onclick = null;
    const qz = res.quiz, sc = res.score;
    head(qz.title, "Results · " + new Date(res.submitted_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }));
    const bars = Object.entries(sc.by_topic).map(([t, v]) => `<div><span>${h(t)}</span><i style="--w:${Math.round(100 * v.correct / v.total)}%"></i><span>${v.correct}/${v.total}</span></div>`).join("");
    body().innerHTML = `<div class="qscore"><big>${sc.correct}/${sc.total}</big><span><b>${sc.percent}%</b> correct</span>
        <span>UPSC marks <b>${sc.upsc_marks}</b> / ${sc.upsc_max} <small>(+2, −0.66)</small></span><span>✗ <b>${sc.wrong}</b> wrong · — <b>${sc.unanswered}</b> skipped</span>
        ${res.seconds != null ? `<span>Time <b>${mmss(res.seconds)}</b></span>` : ""}</div>
      ${res.late ? `<div class="qwarn">Submitted after the time limit.</div>` : ""}
      <div class="qbars">${bars}</div>
      <div class="qrev">${qz.questions.map((q, i) => {
        const mine = res.answers[i], ok = mine === q.answer;
        return `<div class="qrq"><div class="qmeta">Question ${i + 1} · ${h(q.topic)}<span class="qmark ${mine == null ? "na" : ok ? "ok" : "no"}">${mine == null ? "Skipped" : ok ? "Correct" : "Wrong"}</span></div>
          <div class="qstem">${h(q.question)}</div>
          ${q.statements.length ? `<ol class="qst">${q.statements.map(s => `<li>${h(s)}</li>`).join("")}</ol>` : ""}${q.tail ? `<div class="qtail">${h(q.tail)}</div>` : ""}
          <div class="qopts">${q.options.map((o, k) => `<div class="qopt ${k === q.answer ? "right" : k === mine ? "wrong" : ""}"><b>(${L[k]})</b><span>${h(o)}${k === q.answer ? " ✓" : k === mine ? " — your answer" : ""}</span></div>`).join("")}</div>
          <div class="qwhy">${h(q.explanation)}</div>
          ${q.answer_note ? `<div class="qwarn" style="margin:8px 0 0">${h(q.answer_note)}</div>` : ""}<ul class="qsrc">${q.sources.map(s => `<li>${s.date ? h(fmtDate(s.date)) + " · " : ""}${h(s.source)} — <a href="${h(link(s.url))}" target="_blank" rel="noopener">${h(s.title)}</a></li>`).join("")}</ul></div>`;
      }).join("")}</div>
      <button class="qgo" id="rRetake">Retake this quiz</button> <button class="qgo ghost" id="rBack">My quizzes</button>`;
    q$("#rRetake").onclick = () => startQuiz(qz.id);
    q$("#rBack").onclick = () => home("mine");
    body().scrollTop = 0;
  }

  // ---------- watcher: badge + toasts while quizzes are being prepared (even with the panel closed) ----------
  const known = JSON.parse(localStorage.getItem("qzKnown") || "{}");     // quiz id -> last status we told the user about
  let watchTimer = null;
  function track(id, note) {
    known[id] = "generating"; localStorage.setItem("qzKnown", JSON.stringify(known));
    T().loading("Preparing your quiz", { id: "qz-" + id, body: note || "Searching real news, writing and fact-checking questions…" });
    clearTimeout(watchTimer); watchTimer = setTimeout(watch, 5000);
  }
  async function watch() {
    clearTimeout(watchTimer);
    let rows = [];
    try { rows = await GET("/api/quizzes"); } catch (e) { watchTimer = setTimeout(watch, 60000); return; }
    const fresh = Object.keys(known).length === 0;                         // first visit: don't replay old quizzes
    for (const r of rows) {
      const prev = known[r.id];
      if (r.status === "generating") {
        T().loading("Preparing your quiz", { id: "qz-" + r.id, body: `${r.title} — ${r.stage_note || "working…"}` });
      } else if (r.status === "ready" && (prev === "generating" || (!prev && !fresh && r.kind === "scheduled" && !r.attempts))) {
        T().success(r.kind === "scheduled" && prev !== "generating" ? "New scheduled quiz is ready" : "Your quiz is ready", {
          id: "qz-" + r.id, body: `${r.title} · ${r.count} questions · ${r.duration ? r.duration + " min" : "untimed"}`,
          action: "Start quiz", onAction: () => startQuiz(r.id), duration: 12000 });
      } else if (r.status === "failed" && prev === "generating") {
        T().error("Couldn't prepare the quiz", { id: "qz-" + r.id, body: r.error || "Please try again." });
      }
      known[r.id] = r.status;
    }
    localStorage.setItem("qzKnown", JSON.stringify(known));
    const n = rows.filter(r => r.status === "ready" && !r.attempts).length;
    const b = btn.querySelector(".qbadge"); b.hidden = !n; b.textContent = n;
    watchTimer = setTimeout(watch, rows.some(r => r.status === "generating") ? 5000 : 60000);
  }
  watch();
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !ov.hidden) close(); });
})();
