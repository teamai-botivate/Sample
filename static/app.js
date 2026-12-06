(() => {
  const $ = (id) => document.getElementById(id);
  const SID = (localStorage.sid ||= Math.random().toString(36).slice(2) + Date.now().toString(36));
  let META = null, STATUS = null;

  const api = async (url, opts = {}) => {
    const r = await fetch(url, { ...opts, headers: { "Content-Type": "application/json", "X-Session": SID, ...(opts.headers || {}) } });
    return r;
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // ── pages ──
  const TITLES = { assign: "Assign Task", tasks: "All Tasks", employees: "Employees" };
  function openPage(p, opts = {}) {
    document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === p));
    ["assign", "tasks", "employees"].forEach((n) => $("page-" + n).classList.toggle("hidden", n !== p));
    $("pageTitle").textContent = TITLES[p];
    if (p === "tasks") loadTasks();
    if (p === "employees") loadEmployees(opts.department_id || 0, opts.employee_id || 0);
  }

  // ── employees (the agent opens this page when it checks people, so you see what it sees) ──
  let empSeq = 0;
  async function loadEmployees(deptId, empId) {
    const mySeq = ++empSeq;
    $("empDept").value = deptId || "";
    const r = await (await api("/api/employees" + (deptId ? "?department_id=" + deptId : ""))).json();
    if (mySeq !== empSeq) return;
    $("empCount").textContent = `${r.department}: ${r.count} people`;
    $("empRows").innerHTML = r.employees.map((e) => `<tr data-id="${e.id}" class="${e.id === empId ? "sel" : ""}"><td><b>${esc(e.name)}</b></td><td>${esc(e.department)}</td><td>${e.role.toLowerCase()}</td><td>${e.open_tasks}</td><td><span class="pill ${e.on_leave_today ? "leave" : "ok"}">${e.on_leave_today ? "On leave" : "Available"}</span></td></tr>`).join("");
    $("empRows").querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => showEmployee(+tr.dataset.id, tr)));
    if (empId) { const tr = $("empRows").querySelector(`tr[data-id="${empId}"]`); showEmployee(empId, tr); tr?.scrollIntoView({ block: "nearest" }); }
  }
  let selSeq = 0;
  async function showEmployee(id, tr) {
    $("empRows").querySelectorAll("tr").forEach((x) => x.classList.toggle("sel", x === tr));
    const mySel = ++selSeq;
    const d = await (await api("/api/employees/" + id)).json();
    if (mySel !== selSeq) return;
    $("empDetail").innerHTML = `<h3>${esc(d.name)}</h3><dl class="kv"><dt>Department</dt><dd>${esc(d.department)}</dd><dt>Role</dt><dd>${d.role.toLowerCase()}</dd><dt>Email</dt><dd>${esc(d.email)}</dd><dt>Today</dt><dd>${d.on_leave_today ? "On leave" : "Available"}</dd><dt>Tasks</dt><dd>${d.tasks_open} open, ${d.tasks_overdue} overdue</dd>${d.upcoming_leaves.length ? `<dt>Leave</dt><dd>${d.upcoming_leaves.map((l) => `${l.from_date} → ${l.to_date}`).join(", ")}</dd>` : ""}</dl>${d.open_tasks.map((t) => `<div class="mini-task"><b>${esc(t.title)}</b><br><small>${t.code} · due ${t.due} · ${t.status}</small></div>`).join("")}`;
  }
  $("empDept").addEventListener("change", () => loadEmployees(+$("empDept").value, 0));
  document.querySelectorAll("nav a").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); openPage(a.dataset.page); }));

  // ── form ──
  const F = (n) => $("f_" + n);
  function fillSelects() {
    F("department").innerHTML = META.departments.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
    $("empDept").innerHTML = `<option value="">All departments</option>` + META.departments.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
    F("frequency").innerHTML = META.frequencies.map((f) => `<option value="${f}">${f.replace("_", " ")}</option>`).join("");
    fillPeople();
    F("due_date").min = META.today;
  }
  function fillPeople(keep) {
    const dep = +F("department").value;
    F("employee").innerHTML = META.people.filter((p) => p.department_id === dep).map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
    if (keep) F("employee").value = keep;
  }
  F("department").addEventListener("change", () => fillPeople());

  async function loadRecent() {
    const { tasks } = await (await api("/api/tasks")).json();
    $("recent").innerHTML = tasks.slice(0, 6).map((t) => `<div class="recent-item" data-code="${t.code}"><b>${esc(t.title)}</b><small>${esc(t.assignee)} · ${esc(t.department)} · due ${t.due_date} · ${t.code}</small></div>`).join("");
  }
  async function loadTasks() {
    const { tasks } = await (await api("/api/tasks")).json();
    $("taskRows").innerHTML = tasks.map((t) => `<tr data-code="${t.code}"><td>${t.code}</td><td>${esc(t.title)}</td><td>${esc(t.assignee)}</td><td>${esc(t.department)}</td><td>${t.due_date} ${t.due_time}</td><td>${t.frequency.replace("_", " ")}</td><td><span class="pill ${t.status}">${t.status}</span></td><td>${t.created_via.startsWith("agent") ? "AI Agent" : esc(t.given_by)}</td></tr>`).join("");
  }
  function flashRow(code) {
    setTimeout(() => document.querySelectorAll(`[data-code="${code}"]`).forEach((n) => n.classList.add("new")), 50);
  }
  function msg(text, cls) { $("formMsg").textContent = text; $("formMsg").className = "msg " + (cls || ""); }
  function clearForm() { ["title", "description", "due_date"].forEach((n) => (F(n).value = "")); F("due_time").value = "09:00"; F("frequency").value = "one_time"; }
  $("taskForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { employee_id: +F("employee").value, title: F("title").value, description: F("description").value, due_date: F("due_date").value, due_time: F("due_time").value, frequency: F("frequency").value };
    const r = await api("/api/tasks", { method: "POST", body: JSON.stringify(body) });
    const j = await r.json();
    if (r.ok) { msg(`Task ${j.task.code} assigned to ${j.task.assignee}.`, "ok"); clearForm(); await loadRecent(); flashRow(j.task.code); }
    else msg(j.detail || "Could not assign", "bad");
  });
  $("resetBtn").addEventListener("click", async () => { if (!confirm("Reset the dummy data?")) return; await api("/api/reset", { method: "POST" }); chatClear(); await boot(); });

  // the agent fills the real form, field by field, so the user watches it happen
  let fillQueue = Promise.resolve();
  const queueFill = (f, partial) => { const ep = fillEpoch; return (fillQueue = fillQueue.then(() => (ep === fillEpoch ? animateFill(f, partial, ep) : 0)).catch(() => {})); };
  async function animateFill(f, partial, ep) {
    openPage("assign");
    const set = async (el, v) => { if (ep !== fillEpoch) throw new Error("stale"); el.value = v; el.classList.add("filled"); el.scrollIntoView({ block: "nearest", behavior: "smooth" }); await wait(380); };
    if (!partial) { clearForm(); document.querySelectorAll(".filled").forEach((n) => n.classList.remove("filled")); }
    if (f.department_id != null) { F("department").value = f.department_id; fillPeople(f.employee_id); F("department").classList.add("filled"); await wait(300); }
    if (f.employee_id != null) await set(F("employee"), f.employee_id);
    if (f.title != null) await set(F("title"), f.title);
    if (f.description && f.description !== f.title) await set(F("description"), f.description);
    if (f.due_date != null) await set(F("due_date"), f.due_date);
    if (f.due_time != null) await set(F("due_time"), f.due_time);
    if (f.frequency != null) await set(F("frequency"), f.frequency);
  }

  // ── agent panel ──
  const panel = $("agentPanel");
  let busy = false, live = false, speaking = false;
  function setOpen(on) { panel.classList.toggle("hidden", !on); document.body.classList.toggle("agent-open", on); if (on) { panel.classList.remove("min"); document.body.classList.remove("agent-min"); } }
  // one tap on the agent = the live agent starts: mic on, it greets and listens (no second button needed)
  $("agentBtn").addEventListener("click", () => {
    unlockAudio();
    setOpen(true);
    const first = !$("chat").children.length;
    if (first) greet();
    if (!live) startLive(first ? "Hi! I'm listening. Tell me who to give a task to, or ask me anything about your team." : "");
  });
  $("agentClose").addEventListener("click", () => { setOpen(false); stopLive(); });
  $("agentMin").addEventListener("click", () => { const m = panel.classList.toggle("min"); document.body.classList.toggle("agent-min", m); $("agentMin").textContent = m ? "+" : "–"; });
  function greet() { bubble("ai", "Hi! Tell me who to give a task to, what, and by when. English, हिन्दी or Hinglish.", true); setChips(["Roshan ko kal GST return ka task do", "Assign a task to Neha Singh for tomorrow", "Roshan Kumar ke kitne pending tasks hain?"]); }
  function bubble(cls, text) {
    const d = document.createElement("div"); d.className = "bubble " + cls; d.dataset.raw = text;
    if (cls === "ai") d.innerHTML = AR.md(text); else d.textContent = text;
    $("chat").appendChild(d); $("chat").scrollTop = 1e6; return d;
  }
  function chatClear() { $("chat").innerHTML = ""; $("steps").innerHTML = ""; $("steps").classList.add("hidden"); $("approval").classList.add("hidden"); setChips([]); }
  function setChips(list) { $("chips").innerHTML = ""; list.forEach((t) => { const b = document.createElement("button"); b.type = "button"; b.className = "chip"; b.textContent = t; b.onclick = () => send(t); $("chips").appendChild(b); }); }
  $("agentClear").addEventListener("click", async () => { await api("/api/agent/reset", { method: "POST" }); chatClear(); greet(); });

  function setOrb(mode, label) {
    $("orb").className = "orb big " + (mode === "idle" ? "" : mode);
    $("agentState").textContent = label || { idle: "Ready", listening: "Listening… speak now", speaking: "Speaking… bolo ya tap karo", thinking: "Working on it…" }[mode];
  }
  const mode = () => (speaking ? "speaking" : busy ? "thinking" : live ? "listening" : "idle");
  const refreshOrb = () => setOrb(mode());
  $("orb").addEventListener("click", () => { if (busy) stopWork(false, "Stop"); else if (speaking) interrupt(); });

  const ICON = { active: "◌", done: "✓", warn: "!", error: "✕" };
  function renderStep(ev) {
    $("steps").classList.remove("hidden");
    let el = document.getElementById("st-" + ev.id);
    if (!el) { el = document.createElement("div"); el.id = "st-" + ev.id; $("steps").appendChild(el); }
    el.className = "step " + ev.status;
    el.innerHTML = `<i>${ICON[ev.status] || "•"}</i><span>${esc(ev.label)}${ev.detail ? `<small>${esc(ev.detail)}</small>` : ""}</span>`;
    $("steps").scrollTop = 1e6;
  }
  function renderApproval(c) {
    const a = $("approval");
    a.classList.remove("hidden");
    a.innerHTML = `<h4>${esc(c.heading)}: ${esc(c.title)}</h4><dl>${c.rows.map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd>`).join("")}</dl>${c.warnings.map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("")}<div class="btns"><button class="btn primary" id="apOk" ${c.blocked ? "disabled" : ""}>Confirm</button><button class="btn" id="apNo">Cancel</button></div>`;
    $("apOk").onclick = async () => {
      $("apOk").disabled = true;
      const r = await api("/api/agent/confirm", { method: "POST" });
      const j = await r.json();
      if (r.ok) onCreated(j.task); else { bubble("err", j.detail || "Could not create"); $("apOk").disabled = false; }
    };
    $("apNo").onclick = async () => { await api("/api/agent/cancel", { method: "POST" }); a.classList.add("hidden"); bubble("ai", "Okay, cancelled. Nothing was created."); };
  }
  async function onCreated(t) {
    $("approval").classList.add("hidden");
    clearForm(); document.querySelectorAll(".filled").forEach((n) => n.classList.remove("filled"));
    bubble("ai", `Done. ${t.code} is assigned to ${t.assignee}, due ${t.due_date}. They have been notified.`);
    msg(`Task ${t.code} assigned to ${t.assignee} by the AI Agent.`, "ok");
    await loadRecent(); flashRow(t.code); if (!$("page-tasks").classList.contains("hidden")) loadTasks();
  }

  // ── what the user said: a stop/cancel command acts at once, anything else goes to the agent (and cuts in if it is still working) ──
  const CANCEL_RE = /(cancel|rehne do|rahne do|chhod do|chod do|chhodo|mat karo|nahi chahiye|forget it|never mind|रहने दो|छोड़ दो|कैंसिल|मत करो)/;
  const STOP_RE = /^(stop|ruk|ruko|rukiye|ruk jao|ruk ja|band karo|band kar do|bas|bas karo|bas kar|wait|hold on|ek minute|ek second|thehro|रुको|रुक|बंद करो|बस|ठहरो)( |$)/;
  function handleUtterance(raw) {
    const text = (raw || "").trim();
    if (!text) return;
    const w = words(text).join(" "), n = words(text).length;
    if (n <= 6 && CANCEL_RE.test(w)) return stopWork(true, text);
    if (n <= 5 && STOP_RE.test(w)) return stopWork(false, text);
    return send(text);
  }
  async function stopWork(cancelDraft, text) {
    bubble("user", text); $("agentText").value = "";
    interrupt(); fillEpoch++; curTurn++; curAbort?.abort(); busy = false;
    api("/api/agent/stop", { method: "POST", body: JSON.stringify({ cancel_draft: cancelDraft }) }).catch(() => {});
    if (cancelDraft) { $("approval").classList.add("hidden"); document.querySelectorAll(".filled").forEach((x) => x.classList.remove("filled")); clearForm(); }
    const ack = cancelDraft ? "Theek hai, cancel kar diya. Aur kuch?" : "Theek hai, ruk gaya. Bolo, kya karna hai?";
    bubble("ai", ack); refreshOrb();
    if (live) say(ack);
  }

  let curTurn = 0, curAbort = null, fillEpoch = 0, progressTimer = null;
  async function send(text) {
    text = (text || "").trim();
    if (!text) return;
    if (busy) { curAbort?.abort(); interrupt(); fillEpoch++; } // you cut in while it was working: the old work stops, the new request starts
    const my = ++curTurn;
    curAbort = new AbortController();
    busy = true; refreshOrb(); setChips([]);
    bubble("user", text); $("agentText").value = ""; $("steps").innerHTML = "";
    const fills = [];
    const stale = () => my !== curTurn;
    try {
      const r = await api("/api/agent/message", { method: "POST", body: JSON.stringify({ text }), signal: curAbort.signal });
      if (!r.ok) { const j = await r.json().catch(() => ({})); bubble("err", j.detail || "The agent could not answer."); return; }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done || stale()) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i).replace(/^data: /, ""); buf = buf.slice(i + 2);
          if (!line || stale()) continue;
          const ev = JSON.parse(line);
          if (ev.type === "step") renderStep(ev);
          else if (ev.type === "page") openPage(ev.page, ev);
          else if (ev.type === "choices") setChips(ev.options);
          else if (ev.type === "fill") fills.push(queueFill(ev.fields, ev.partial));
          else if (ev.type === "approval") { await Promise.all(fills); if (!stale()) renderApproval(ev.card); }
          else if (ev.type === "say" && ev.part) { // the reply arrives sentence by sentence: shown and spoken at once
            let b = document.getElementById("say-" + ev.id);
            if (!b) { b = bubble("ai", ""); b.id = "say-" + ev.id; }
            AR.addPart(b, ev.text); $("chat").scrollTop = 1e6;
            if (live) say(AR.plain(ev.text));
          }
          else if (ev.type === "say") {
            bubble("ai", ev.text);
            if (ev.progress) { if (live) progressTimer = setTimeout(() => say(ev.text), 1800); } // a progress line is spoken only if the work is really slow
            else { clearTimeout(progressTimer); if (live) say(AR.plain(ev.text)); }
          }
          else if (ev.type === "created") { await Promise.all(fills); if (!stale()) onCreated(ev.task); }
          else if (ev.type === "cancelled") $("approval").classList.add("hidden");
          else if (ev.type === "error") bubble("err", ev.message);
        }
      }
      await Promise.all(fills);
    } catch (e) { if (e.name !== "AbortError" && !stale()) bubble("err", "Connection problem. Please try again."); }
    finally { clearTimeout(progressTimer); if (!stale()) { busy = false; refreshOrb(); } }
  }
  $("agentForm").addEventListener("submit", (e) => { e.preventDefault(); handleUtterance($("agentText").value); });

  // ── speaking: every line is queued in order, its audio starts downloading at once; the agent can talk while it works ──
  let audio = null, audioDone = null, speakEpoch = 0, speechPending = 0, speechChain = Promise.resolve();
  function fetchClip(text) {
    return (async () => {
      for (let n = 0; n < 3; n++) {
        try { const r = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json", "X-Session": SID }, body: JSON.stringify({ text }) }); if (r.ok) return await r.blob(); } catch {}
        await wait(400 * (n + 1));
      }
      return null;
    })();
  }
  function say(text) {
    const ep = speakEpoch;
    speechPending++; speaking = true; lastSpoken = (lastSpoken + " " + text).slice(-600); refreshOrb();
    const clip = fetchClip(text);
    speechChain = speechChain
      .then(async () => { const blob = await clip; if (ep !== speakEpoch) return; await (blob ? playBlob(blob, text) : browserSpeak(text)); })
      .catch(() => {})
      .finally(() => { speechPending--; if (!speechPending) { speaking = false; spokeAt = Date.now(); refreshOrb(); } });
  }
  const player = new Audio();
  const SILENT = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
  function unlockAudio() { try { player.src = SILENT; player.play().catch(() => {}); } catch {} } // inside a tap: later play() calls are then allowed on phones
  function playBlob(blob, text) {
    return new Promise((res) => {
      audioDone = res; audio = player;
      const url = URL.createObjectURL(blob);
      const done = () => { URL.revokeObjectURL(url); res(); };
      player.onended = player.onerror = done;
      player.src = url;
      player.play().catch(() => { URL.revokeObjectURL(url); browserSpeak(text || "").then(res); });
    });
  }
  function browserSpeak(t) { return new Promise((res) => { if (!window.speechSynthesis) return res(); const u = new SpeechSynthesisUtterance(t); u.lang = /[ऀ-ॿ]/.test(t) ? "hi-IN" : "en-IN"; u.onend = u.onerror = res; speechSynthesis.speak(u); }); }
  function interrupt() { speakEpoch++; speaking = false; spokeAt = Date.now(); audio?.pause(); audioDone?.(); window.speechSynthesis?.cancel(); refreshOrb(); }

  // ── live listening (AssemblyAI, direct from the browser with a short-lived token) ──
  let ws = null, ctx = null, stream = null, node = null, pending = "", timer = null;
  let lastSpoken = "", spokeAt = 0;
  const words = (t) => (t || "").toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
  function isEcho(t) {
    if (!lastSpoken || (!speaking && Date.now() - spokeAt > 3000)) return false;
    const w = words(t); if (w.length < 2) return false;
    const heard = new Set(words(lastSpoken));
    return w.filter((x) => heard.has(x)).length / w.length >= 0.6;
  }
  $("liveBtn").addEventListener("click", () => (live ? stopLive() : startLive()));
  let starting = false;
  async function startLive(hello) {
    if (live || starting) return;
    starting = true;
    $("agentNote").textContent = "Connecting the microphone…";
    try {
      ctx = new AudioContext(); ctx.resume(); // created inside the tap, so the browser lets it run
      const r = await api("/api/voice/token");
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Voice is not available");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
      await ctx.audioWorklet.addModule("/static/voice-worklet.js");
      ws = new WebSocket(j.url);
      const mine = ws;
      ws.binaryType = "arraybuffer";
      ws.onmessage = (m) => {
        if (ws !== mine) return;
        const d = JSON.parse(m.data);
        if (d.type !== "Turn" || !d.transcript?.trim()) return;
        if (isEcho(d.transcript)) return; // the agent's own voice coming back through the speaker
        if (speaking && words(d.transcript).length >= 2) interrupt(); // you started talking: the agent stops and listens (barge-in)
        if (!d.end_of_turn || !d.turn_is_formatted) return;
        pending = (pending + " " + d.transcript).trim();
        clearTimeout(timer);
        timer = setTimeout(() => { const t = pending; pending = ""; if (!t) return; handleUtterance(t); }, 900);
      };
      ws.onclose = () => { if (ws === mine && live) { stopLive(); $("agentNote").textContent = "The listening connection closed. Tap Live to start again."; } };
      await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("Could not open the listening connection")); });
      const src = ctx.createMediaStreamSource(stream);
      node = new AudioWorkletNode(ctx, "voice-pcm");
      node.port.onmessage = (e) => { if (ws?.readyState === 1) ws.send(e.data); };
      src.connect(node);
      const mute = ctx.createGain(); mute.gain.value = 0; node.connect(mute); mute.connect(ctx.destination);
      live = true; $("liveBtn").classList.add("on"); $("liveBtn").textContent = "■ Stop";
      $("agentNote").textContent = "Live: just talk. Tap the orb to interrupt the agent.";
      refreshOrb();
      if (hello) say(hello);
    } catch (e) { stopLive(); $("agentNote").textContent = e.message || "Could not start live voice"; }
    finally { starting = false; }
  }
  function stopLive() {
    const wasLive = live; live = false; clearTimeout(timer); pending = "";
    try { ws?.readyState === 1 && ws.send(JSON.stringify({ type: "Terminate" })); ws?.close(); } catch {}
    try { node?.disconnect(); ctx?.close(); stream?.getTracks().forEach((t) => t.stop()); } catch {}
    ws = ctx = stream = node = null; interrupt();
    $("liveBtn").classList.remove("on"); $("liveBtn").textContent = "🎙 Live";
    if (wasLive) $("agentNote").textContent = ""; refreshOrb();
  }

  // ── boot ──
  async function boot() {
    STATUS = await (await fetch("/api/status")).json();
    META = await (await api("/api/meta")).json();
    fillSelects(); await loadRecent();
    if (!STATUS.ai) $("agentNote").textContent = "AI key not set on the server: the agent cannot answer yet.";
    if (!STATUS.listen) $("liveBtn").style.display = "none";
    const q = new URLSearchParams(location.search); // ?page=employees&open=1&demo=1 : open a page / the agent (no mic) / sample content, for screenshots and demos
    if (q.get("page")) openPage(q.get("page"));
    if (q.get("open")) { setOpen(true); greet(); }
    if (q.get("demo")) {
      bubble("user", "Roshan Kumar ko kal GST return ka task do");
      [["a", "Understanding your request", "done", ""], ["b", "Finding the employee", "done", "Roshan Kumar (Accounts)"], ["c", "Checking availability", "warn", "Roshan Kumar is on leave on Wed, 09 Dec."]].forEach(([id, label, status, detail]) => renderStep({ id, label, status, detail }));
      bubble("ai", "Roshan Kumar kal leave pe hai. Agle din Thursday free hai, wo chalega?");
      renderApproval({ heading: "Assign task", title: "GST return", rows: [{ label: "Assign to", value: "Roshan Kumar" }, { label: "Department", value: "Accounts" }, { label: "Due", value: "Thu, 10 Dec, 09:00" }, { label: "Repeats", value: "One time" }], warnings: ["Roshan Kumar already has an open task with the same title (T-0001)."], blocked: false });
      setChips(["Haan, Thursday", "Nahi, Friday"]);
      if (q.get("page") !== "employees") { F("title").value = "GST return"; }
    }
  }
  boot();
})();
