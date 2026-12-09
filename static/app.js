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
  const TITLES = { assign: "Assign Task", tasks: "All Tasks", employees: "Employees", departments: "Departments", leaves: "Leaves", calendar: "Calendar" };
  let curPage = "assign", curOpts = {};
  function openPage(p, opts = {}) {
    if (!TITLES[p]) p = "assign";
    curPage = p; curOpts = opts || {};
    document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === p));
    Object.keys(TITLES).forEach((n) => $("page-" + n).classList.toggle("hidden", n !== p));
    $("pageTitle").textContent = TITLES[p];
    if (p === "employees") { $("empDept").value = opts.department_id || ""; selEmp = +opts.employee_id || 0; }
    if (p === "leaves") { $("leaveEmp").value = opts.employee_id || ""; leaveDate = opts.date || ""; }
    loadPage();
  }
  // (re)load whatever is on screen
  function loadPage() {
    if (curPage === "tasks") return loadTasks();
    if (curPage === "employees") return loadEmployees(+$("empDept").value || 0, selEmp);
    if (curPage === "departments") return loadDepartments();
    if (curPage === "leaves") return loadLeaves();
    if (curPage === "calendar") return loadCalendar();
  }
  let selEmp = 0, leaveDate = "";

  // ── small helpers: toast, rows that flash when they change, modal dialog ──
  let toastT = null, flashing = false;
  function toast(text, bad) { const t = $("toast"); t.textContent = text; t.className = "toast" + (bad ? " bad" : ""); clearTimeout(toastT); toastT = setTimeout(() => t.classList.add("hidden"), 4500); }
  // sets table rows; after a change, the rows that are new or different flash
  function setRows(tb, html) {
    const prev = tb._prev || {};
    tb.innerHTML = html;
    const now = {};
    tb.querySelectorAll("tr[data-key]").forEach((tr) => { now[tr.dataset.key] = tr.innerHTML; if (flashing && prev[tr.dataset.key] !== tr.innerHTML) setTimeout(() => tr.classList.add("new"), 50); });
    tb._prev = now;
  }
  const opt = (list, sel) => list.map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(sel) ? " selected" : ""}>${esc(l)}</option>`).join("");
  const peopleOpts = (skip) => META.people.filter((p) => p.id !== skip).map((p) => [p.id, `${p.name} (${p.department})`]);
  const deptOpts = (skip) => META.departments.filter((d) => d.id !== skip).map((d) => [d.id, d.name]);

  // modal(title, html, buttons) -> {el, body, close, err(text)}; buttons: [{label, cls, onClick(dlg)}]
  function modal(title, html, buttons) {
    const el = document.createElement("div"); el.className = "modal";
    el.innerHTML = `<form class="modal-card" autocomplete="off"><h3>${esc(title)}</h3><div class="modal-body">${html}</div><div class="msg bad modal-err"></div><div class="btns"></div></form>`;
    const d = { el, body: el.querySelector(".modal-body"), close: () => el.remove(), err: (t) => { el.querySelector(".modal-err").textContent = t || ""; } };
    buttons.forEach((b, i) => {
      const x = document.createElement("button"); x.type = i === 0 && !b.cancel ? "submit" : "button"; x.className = "btn " + (b.cls || ""); x.textContent = b.label;
      if (b.cancel) x.onclick = () => d.close(); else if (x.type === "button") x.onclick = () => b.onClick(d);
      el.querySelector(".btns").appendChild(x); b.el = x;
    });
    const first = buttons.find((b) => !b.cancel);
    el.querySelector("form").addEventListener("submit", async (e) => { e.preventDefault(); if (!first || first.el.disabled) return; first.el.disabled = true; try { await first.onClick(d); } finally { first.el.disabled = false; } });
    el.addEventListener("mousedown", (e) => { if (e.target === el) d.close(); });
    document.body.appendChild(el);
    const f = el.querySelector("input,select,textarea"); if (f && !matchMedia("(max-width:900px)").matches) f.focus();
    return d;
  }
  // a form in a dialog; resolves with {name: value} or null if cancelled
  // field: {n, label, type?, options?, value?, req?, ph?}
  function ask(title, fields, okLabel) {
    return new Promise((res) => {
      const html = fields.map((f) => {
        const lab = `<label>${esc(f.label)}`;
        if (f.type === "select") return `${lab}<select name="${f.n}">${opt(f.options, f.value)}</select></label>`;
        if (f.type === "textarea") return `${lab}<textarea name="${f.n}" rows="2" placeholder="${esc(f.ph || "")}">${esc(f.value || "")}</textarea></label>`;
        return `${lab}<input name="${f.n}" type="${f.type || "text"}" value="${esc(f.value || "")}" placeholder="${esc(f.ph || "")}"></label>`;
      }).join("");
      let done = false;
      const d = modal(title, html, [
        { label: okLabel || "Continue", cls: "primary", onClick: (dd) => {
          const v = {};
          for (const f of fields) { v[f.n] = dd.body.querySelector(`[name="${f.n}"]`).value.trim(); if (f.req && !v[f.n]) return dd.err(`${f.label} is needed.`); }
          done = true; dd.close(); res(v);
        } },
        { label: "Cancel", cancel: true },
      ]);
      new MutationObserver((_, ob) => { if (!document.body.contains(d.el)) { ob.disconnect(); if (!done) res(null); } }).observe(document.body, { childList: true });
    });
  }
  // the confirm step: shows the plan from /api/ops/preview, only then calls /api/ops. Resolves with the result or null.
  async function act(action, params) {
    let pv;
    try { pv = await (await api("/api/ops/preview", { method: "POST", body: JSON.stringify({ action, params }) })).json(); }
    catch { toast("Connection problem. Please try again.", true); return null; }
    return new Promise((res) => {
      const blocked = !pv.ok || (pv.conflicts || []).length || (pv.missing || []).length;
      const html = `<dl class="plan">${(pv.rows || []).map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd>`).join("")}</dl>${(pv.warnings || []).map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("")}${(pv.conflicts || []).map((w) => `<div class="bad-line">✕ ${esc(w)}</div>`).join("")}${(pv.missing || []).map((w) => `<div class="bad-line">Missing: ${esc(w)}</div>`).join("")}`;
      let done = false;
      const d = modal(pv.title || "Confirm", html, [
        { label: "Confirm", cls: pv.danger ? "danger" : "primary", onClick: async (dd) => {
          if (blocked) return dd.err("This cannot be done as it is.");
          dd.err("");
          const r = await api("/api/ops", { method: "POST", body: JSON.stringify({ action, params }) });
          const j = await r.json().catch(() => ({}));
          if (!r.ok) return dd.err(j.detail || "Could not save the change.");
          done = true; dd.close(); res(j);
        } },
        { label: "Cancel", cancel: true },
      ]);
      if (blocked) d.el.querySelector(".btns .btn").disabled = true;
      new MutationObserver((_, ob) => { if (!document.body.contains(d.el)) { ob.disconnect(); if (!done) res(null); } }).observe(document.body, { childList: true });
    });
  }
  // after any change (button or agent): refresh meta + selects, the recent list and the page on screen, flash what changed
  async function refreshAfter(areas, summary) {
    areas = areas || [];
    if (areas.some((a) => ["employees", "departments", "meta"].includes(a)) || !areas.length) await refreshMeta();
    flashing = true;
    try { await Promise.all([loadRecent(), loadPage()]); } finally { setTimeout(() => (flashing = false), 300); }
    if (summary) toast(summary);
  }
  async function change(action, params) { const j = await act(action, params); if (j) await refreshAfter(j.areas, j.summary); return j; }
  async function refreshMeta() {
    const keep = { dep: F("department").value, emp: F("employee").value, ed: $("empDept").value, le: $("leaveEmp").value };
    META = await (await api("/api/meta")).json();
    fillSelects();
    if (META.departments.some((d) => String(d.id) === keep.dep)) { F("department").value = keep.dep; fillPeople(+keep.emp); }
    if (keep.ed) $("empDept").value = keep.ed;
    if (keep.le) $("leaveEmp").value = keep.le;
  }

  // ── employees (the agent opens this page when it checks people, so you see what it sees) ──
  let empSeq = 0;
  async function loadEmployees(deptId, empId) {
    const mySeq = ++empSeq;
    $("empDept").value = deptId || ""; selEmp = empId || 0;
    const r = await (await api("/api/employees" + (deptId ? "?department_id=" + deptId : ""))).json();
    if (mySeq !== empSeq) return;
    $("empCount").textContent = `${r.department}: ${r.count} people`;
    setRows($("empRows"), r.employees.map((e) => `<tr data-key="${e.id}" data-id="${e.id}" class="${e.id === empId ? "sel" : ""}"><td><b>${esc(e.name)}</b></td><td>${esc(e.department)}</td><td>${e.role.toLowerCase()}</td><td>${e.open_tasks}</td><td><span class="pill ${e.on_leave_today ? "leave" : "ok"}">${e.on_leave_today ? "On leave" : "Available"}</span></td></tr>`).join(""));
    $("empRows").querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => showEmployee(+tr.dataset.id, tr)));
    if (empId) { const tr = $("empRows").querySelector(`tr[data-id="${empId}"]`); showEmployee(empId, tr); tr?.scrollIntoView({ block: "nearest" }); }
  }
  let selSeq = 0;
  async function showEmployee(id, tr) {
    $("empRows").querySelectorAll("tr").forEach((x) => x.classList.toggle("sel", x === tr));
    const mySel = ++selSeq; selEmp = id;
    const rr = await api("/api/employees/" + id), d = await rr.json();
    if (mySel !== selSeq) return;
    if (!rr.ok) { selEmp = 0; $("empDetail").innerHTML = `<div class="hint">Pick an employee to see the details.</div>`; return; }
    $("empDetail").innerHTML = `<h3>${esc(d.name)}</h3><div class="actions" data-id="${d.id}"><button class="btn sm" data-a="edit">Edit</button><button class="btn sm" data-a="move">Move department</button><button class="btn sm danger-o" data-a="remove">Remove</button></div><dl class="kv"><dt>Department</dt><dd>${esc(d.department)}</dd><dt>Role</dt><dd>${d.role.toLowerCase()}</dd><dt>Email</dt><dd>${esc(d.email)}</dd><dt>Today</dt><dd>${d.on_leave_today ? "On leave" : "Available"}</dd><dt>Tasks</dt><dd>${d.tasks_open} open, ${d.tasks_overdue} overdue</dd>${d.upcoming_leaves.length ? `<dt>Leave</dt><dd>${d.upcoming_leaves.map((l) => `${l.from_date} → ${l.to_date}`).join(", ")}</dd>` : ""}</dl>${d.open_tasks.map((t) => `<div class="mini-task"><b>${esc(t.title)}</b><br><small>${t.code} · due ${t.due} · ${t.status}</small></div>`).join("")}`;
  }
  $("empDept").addEventListener("change", () => loadEmployees(+$("empDept").value, 0));
  const ROLES = [["EMPLOYEE", "Employee"], ["MANAGER", "Manager"], ["ADMIN", "Admin"]];
  $("empAdd").addEventListener("click", async () => {
    const v = await ask("Add employee", [{ n: "name", label: "Name", req: 1 }, { n: "department", label: "Department", type: "select", options: deptOpts(), value: $("empDept").value }, { n: "role", label: "Role", type: "select", options: ROLES }, { n: "email", label: "Email (optional)", type: "email" }], "Continue");
    if (!v) return;
    const p = { name: v.name, department: +v.department, role: v.role }; if (v.email) p.email = v.email;
    await change("employee.create", p);
  });
  $("empDetail").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const id = +b.parentElement.dataset.id, who = META.people.find((p) => p.id === id); if (!who) return;
    if (b.dataset.a === "edit") {
      const v = await ask("Edit " + who.name, [{ n: "name", label: "Name", value: who.name, req: 1 }, { n: "role", label: "Role", type: "select", options: ROLES, value: who.role }, { n: "email", label: "Email", type: "email", value: $("empDetail").querySelector("dl dd:nth-of-type(3)")?.textContent || "" }], "Continue");
      if (v) await change("employee.update", { employee_id: id, name: v.name, role: v.role, email: v.email });
    } else if (b.dataset.a === "move") {
      const v = await ask("Move " + who.name, [{ n: "department", label: "New department", type: "select", options: deptOpts(who.department_id) }], "Continue");
      if (v) await change("employee.move", { employee_id: id, department: +v.department });
    } else if (b.dataset.a === "remove") {
      const params = { employee_id: id };
      const pv = await (await api("/api/ops/preview", { method: "POST", body: JSON.stringify({ action: "employee.delete", params }) })).json();
      if ((pv.conflicts || []).some((c) => /task/i.test(c))) {
        const v = await ask("Remove " + who.name, [{ n: "to", label: pv.conflicts.join(" ") + " What should happen to them?", type: "select", options: [["", "Delete the open tasks"], ...peopleOpts(id).map(([i, l]) => ["g" + i, "Give them to " + l])] }], "Continue");
        if (!v) return;
        if (v.to) params.reassign_to = +v.to.slice(1); else params.delete_open_tasks = true;
      }
      const j = await act("employee.delete", params);
      if (j) { $("empDetail").innerHTML = `<div class="hint">Pick an employee to see the details.</div>`; selEmp = 0; await refreshAfter(j.areas, j.summary); }
    }
  });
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
  let TASKS = [];
  async function loadTasks() {
    const st = $("taskStatus").value;
    const { tasks } = await (await api("/api/tasks" + (st ? "?status=" + st : ""))).json();
    TASKS = tasks;
    setRows($("taskRows"), tasks.map((t) => `<tr data-key="${t.code}" data-code="${t.code}"><td>${t.code}</td><td>${esc(t.title)}</td><td>${esc(t.assignee)}</td><td>${esc(t.department)}</td><td>${t.due_date} ${t.due_time}</td><td>${t.frequency.replace("_", " ")}</td><td>${esc(t.priority || "normal")}</td><td><span class="pill ${t.status}">${t.status}</span></td><td>${t.created_via.startsWith("agent") ? "AI Agent" : esc(t.given_by)}</td><td class="acts"><button class="btn sm" data-a="status">${t.status === "done" ? "Reopen" : "Done"}</button><button class="btn sm" data-a="edit">Edit</button><button class="btn sm" data-a="reassign">Reassign</button><button class="btn sm danger-o" data-a="delete">Delete</button></td></tr>`).join("") || `<tr><td colspan="10" class="hint">No tasks.</td></tr>`);
  }
  $("taskStatus").addEventListener("change", loadTasks);
  $("taskRows").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const code = b.closest("tr").dataset.code, t = TASKS.find((x) => x.code === code); if (!t) return;
    if (b.dataset.a === "status") await change("task.status", { task_codes: [code], status: t.status === "done" ? "pending" : "done" });
    else if (b.dataset.a === "delete") await change("task.delete", { task_codes: [code] });
    else if (b.dataset.a === "reassign") {
      const v = await ask("Reassign " + code, [{ n: "to", label: "Give it to", type: "select", options: peopleOpts(t.assignee_id) }], "Continue");
      if (v) await change("task.reassign", { task_codes: [code], to_employee_id: +v.to });
    } else if (b.dataset.a === "edit") {
      const v = await ask("Edit " + code, [{ n: "title", label: "Title", value: t.title, req: 1 }, { n: "due_date", label: "Due date", type: "date", value: t.due_date }, { n: "due_time", label: "Time", type: "time", value: t.due_time }, { n: "frequency", label: "Repeats", type: "select", options: META.frequencies.map((f) => [f, f.replace("_", " ")]), value: t.frequency }, { n: "priority", label: "Priority", type: "select", options: [["low", "Low"], ["normal", "Normal"], ["high", "High"]], value: t.priority || "normal" }], "Continue");
      if (v) await change("task.update", { task_code: code, ...v });
    }
  });

  // ── departments ──
  let DEPS = [];
  async function loadDepartments() {
    const { departments } = await (await api("/api/departments")).json();
    DEPS = departments;
    setRows($("depRows"), departments.map((d) => `<tr data-key="${d.id}" data-id="${d.id}"><td><b>${esc(d.name)}</b></td><td>${d.people}</td><td>${d.open_tasks}</td><td class="acts"><button class="btn sm" data-a="rename">Rename</button><button class="btn sm danger-o" data-a="remove">Remove</button></td></tr>`).join(""));
  }
  $("depAdd").addEventListener("click", async () => { const v = await ask("Add department", [{ n: "name", label: "Name", req: 1 }], "Continue"); if (v) await change("department.create", { name: v.name }); });
  $("depRows").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const id = +b.closest("tr").dataset.id, d = DEPS.find((x) => x.id === id); if (!d) return;
    if (b.dataset.a === "rename") { const v = await ask("Rename " + d.name, [{ n: "name", label: "New name", value: d.name, req: 1 }], "Continue"); if (v) await change("department.rename", { department: id, name: v.name }); }
    else {
      const params = { department: id };
      if (d.people > 0) {
        const v = await ask("Remove " + d.name, [{ n: "to", label: `${d.people} people work here. Move them to`, type: "select", options: deptOpts(id) }], "Continue");
        if (!v) return;
        params.move_to = +v.to;
      }
      await change("department.delete", params);
    }
  });

  // ── leaves ──
  let LEAVES = [];
  const LTYPES = [["casual", "Casual"], ["medical", "Medical"], ["half_day", "Half day"], ["other", "Other"]];
  async function loadLeaves() {
    const q = new URLSearchParams(); const emp = $("leaveEmp").value;
    if (emp) q.set("employee_id", emp);
    if (leaveDate) q.set("date", leaveDate);
    if ($("leavePast").checked) q.set("all", "true");
    const { leaves } = await (await api("/api/leaves?" + q)).json();
    LEAVES = leaves;
    $("leaveNote").textContent = leaveDate ? `On leave on ${leaveDate}` : "";
    setRows($("leaveRows"), leaves.map((l) => `<tr data-key="${l.id}" data-id="${l.id}"><td><b>${esc(l.employee)}</b></td><td>${esc(l.department)}</td><td>${l.from_date}</td><td>${l.to_date}</td><td>${esc(String(l.type).replace("_", " "))}</td><td>${esc(l.reason)}</td><td class="acts"><button class="btn sm" data-a="edit">Edit</button><button class="btn sm danger-o" data-a="cancel">Cancel leave</button></td></tr>`).join("") || `<tr><td colspan="7" class="hint">No leaves.</td></tr>`);
  }
  $("leaveEmp").addEventListener("change", () => { leaveDate = ""; loadLeaves(); });
  $("leavePast").addEventListener("change", loadLeaves);
  $("leaveAdd").addEventListener("click", async () => {
    const v = await ask("Add leave", [{ n: "emp", label: "Employee", type: "select", options: peopleOpts(), value: $("leaveEmp").value }, { n: "from", label: "From", type: "date", req: 1, value: META.today }, { n: "to", label: "To", type: "date", req: 1, value: META.today }, { n: "type", label: "Type", type: "select", options: LTYPES }, { n: "reason", label: "Reason", req: 1 }, { n: "give", label: "Give their tasks in these days to (optional)", type: "select", options: [["", "Nobody"], ...peopleOpts().map(([i, l]) => ["g" + i, l])] }], "Continue");
    if (!v) return;
    const p = { employee_id: +v.emp, from_date: v.from, to_date: v.to, type: v.type, reason: v.reason };
    if (v.give) p.reassign_to = +v.give.slice(1);
    await change("leave.create", p);
  });
  $("leaveRows").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const id = +b.closest("tr").dataset.id, l = LEAVES.find((x) => x.id === id); if (!l) return;
    if (b.dataset.a === "cancel") await change("leave.delete", { leave_id: id });
    else {
      const v = await ask(`Edit leave: ${l.employee}`, [{ n: "from", label: "From", type: "date", value: l.from_date, req: 1 }, { n: "to", label: "To", type: "date", value: l.to_date, req: 1 }, { n: "type", label: "Type", type: "select", options: LTYPES, value: l.type }, { n: "reason", label: "Reason", value: l.reason }], "Continue");
      if (v) await change("leave.update", { leave_id: id, from_date: v.from, to_date: v.to, type: v.type, reason: v.reason });
    }
  });

  // ── calendar ──
  let HOLS = [];
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  async function loadCalendar() {
    const c = await (await api("/api/calendar")).json();
    HOLS = c.holidays;
    setRows($("holRows"), c.holidays.map((h) => `<tr data-key="${h.date}" data-date="${h.date}"><td>${h.date}</td><td>${esc(h.name)}</td><td class="acts"><button class="btn sm" data-a="edit">Edit</button><button class="btn sm danger-o" data-a="remove">Remove</button></td></tr>`).join("") || `<tr><td colspan="3" class="hint">No holidays.</td></tr>`);
    $("weekOff").innerHTML = DAYS.map((d) => `<label class="check"><input type="checkbox" value="${d}" ${c.weekly_off.includes(d) ? "checked" : ""}> ${d.slice(0, 3)}</label>`).join("");
    $("weekMsg").textContent = ""; $("weekMsg").className = "msg";
  }
  $("holAdd").addEventListener("click", async () => { const v = await ask("Add holiday", [{ n: "date", label: "Date", type: "date", req: 1 }, { n: "name", label: "Name", req: 1 }], "Continue"); if (v) await change("holiday.create", { date: v.date, name: v.name }); });
  $("holRows").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const date = b.closest("tr").dataset.date, h = HOLS.find((x) => x.date === date); if (!h) return;
    if (b.dataset.a === "remove") await change("holiday.delete", { date });
    else { const v = await ask("Edit holiday", [{ n: "date", label: "Date", type: "date", value: h.date, req: 1 }, { n: "name", label: "Name", value: h.name, req: 1 }], "Continue"); if (v) await change("holiday.update", { date, new_date: v.date, name: v.name }); }
  });
  $("weekOff").addEventListener("change", (e) => {
    const on = [...$("weekOff").querySelectorAll("input:checked")];
    if (on.length > 3) { e.target.checked = false; $("weekMsg").textContent = "At most 3 days."; $("weekMsg").className = "msg bad"; } else $("weekMsg").textContent = "";
  });
  $("weekSave").addEventListener("click", async () => {
    const days = [...$("weekOff").querySelectorAll("input:checked")].map((i) => i.value);
    await change("settings.weekly_off", { days });
  });

  // ── undo: shows the last change, then applies "undo" through the same confirm step ──
  $("undoBtn").addEventListener("click", async () => {
    const { changes } = await (await api("/api/changes")).json();
    const last = (changes || []).find((c) => !c.undone);
    if (!last) return toast("Nothing to undo.");
    const hist = changes.slice(0, 5).map((c) => `<div class="hist${c.undone ? " undone" : ""}">${esc(c.summary)}${c.undone ? " (undone)" : ""}<small>${esc(String(c.ts || "").replace("T", " ").slice(0, 16))}${c.via ? " · " + esc(c.via) : ""}</small></div>`).join("");
    const go = await new Promise((res) => {
      let ok = false;
      const d = modal("Undo last change", `<div class="hist-head">Recent changes (the newest not yet undone is undone)</div>${hist}`, [{ label: "Undo it", cls: "primary", onClick: (dd) => { ok = true; dd.close(); res(true); } }, { label: "Close", cancel: true }]);
      new MutationObserver((_, ob) => { if (!document.body.contains(d.el)) { ob.disconnect(); if (!ok) res(false); } }).observe(document.body, { childList: true });
    });
    if (go) await change("undo", {});
  });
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
    if (!live) startLive(first ? greetText() : "");
  });
  // views: voice (just the orb, chat runs in the background), transcript (read the chat), chat (type + read)
  function setView(v) {
    ["orb", "transcript", "chat"].forEach((k) => { panel.classList.toggle("v-" + k, k === v); document.body.classList.toggle("v-" + k, k === v); });
    document.querySelectorAll(".viewbar button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
    if (v !== "orb") $("chat").scrollTop = 1e6;
    if (v === "chat" && !matchMedia("(max-width:900px)").matches) $("agentText").focus();
  }
  document.querySelectorAll(".viewbar button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  setView("orb");
  $("agentClose").addEventListener("click", () => { setOpen(false); stopLive(); });
  $("agentMin").addEventListener("click", () => { const m = panel.classList.toggle("min"); document.body.classList.toggle("agent-min", m); $("agentMin").textContent = m ? "+" : "–"; });
  function greetText() {
    const h = new Date().getHours(), g = h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
    const ask = { tasks: "Kaunsa task dekhna hai, ya naya assign karna hai?", employees: "Kis employee ki detail dekhni hai, ya kuch badalna hai?", departments: "Kisi department mein kuch badalna hai?", leaves: "Kiski leave lagani ya dekhni hai?", calendar: "Holiday ya weekly off mein kuch badalna hai?" }[curPage] || "Bataiye, kisko task assign karna hai?";
    return `${g} ${(STATUS && STATUS.admin) || ""} Sir! ${ask}`.replace("  ", " ");
  }
  function greet() { bubble("ai", greetText(), true); setChips(["Roshan ko kal GST return ka task do", "Assign a task to Neha Singh for tomorrow", "Roshan Kumar ke kitne pending tasks hain?"]); }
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
  $("orb").addEventListener("click", () => { if (gws) { if (speaking || busy) gemInterrupt(); } else if (busy) stopWork(false, "Stop"); else if (speaking) interrupt(); });

  const ICON = { active: "◌", done: "✓", warn: "!", error: "✕" };
  function renderStep(ev) {
    $("steps").classList.remove("hidden");
    let el = document.getElementById("st-" + ev.id);
    if (!el) { el = document.createElement("div"); el.id = "st-" + ev.id; $("steps").appendChild(el); }
    el.className = "step " + ev.status;
    el.innerHTML = `<i>${ICON[ev.status] || "•"}</i><span>${esc(ev.label)}${ev.detail ? `<small>${esc(ev.detail)}</small>` : ""}</span>`;
    $("steps").scrollTop = 1e6;
  }
  function renderApproval(input) {
    const cards = Array.isArray(input) ? input : [input];
    const a = $("approval"), blocked = cards.some((c) => c.blocked), danger = cards.some((c) => c.danger);
    a.classList.remove("hidden");
    const one = (c) => `<h4>${esc(c.heading)}: ${esc(c.title)}</h4><dl>${c.rows.map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd>`).join("")}</dl>${c.warnings.map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("")}`;
    a.innerHTML = cards.map(one).join('<hr class="apsep">') + `<div class="btns"><button class="btn ${danger ? "danger" : "primary"}" id="apOk" ${blocked ? "disabled" : ""}>${cards.length > 1 ? `Confirm all (${cards.length})` : "Confirm"}</button><button class="btn" id="apNo">Cancel</button></div>`;
    $("apOk").onclick = async () => {
      $("apOk").disabled = true;
      const r = await api("/api/agent/confirm", { method: "POST" });
      const j = await r.json();
      if (!r.ok) { bubble("err", j.detail || "Could not save"); $("apOk").disabled = false; return; }
      if (j.kind === "change") onChanged(j.areas, j.summary); else for (const t of j.created && j.created.length ? j.created : [j.task]) await onCreated(t);
    };
    $("apNo").onclick = async () => { await api("/api/agent/cancel", { method: "POST" }); a.classList.add("hidden"); bubble("ai", "Okay, cancelled. Nothing was changed."); };
  }
  // a change saved through the agent (spoken yes, or the Confirm button): refresh what is on screen and flash what changed
  async function onChanged(areas, summary) {
    $("approval").classList.add("hidden");
    if (summary) bubble("ai", `Done. ${summary}`);
    await refreshAfter(areas, summary);
  }
  async function onCreated(t, quiet) { // quiet: the agent itself says it was done, so no second "Ho gaya" bubble
    $("approval").classList.add("hidden");
    clearForm(); document.querySelectorAll(".filled").forEach((n) => n.classList.remove("filled"));
    if (!quiet) bubble("ai", `Ho gaya sir. ${t.code}: ${t.assignee} ko task assign ho gaya, ${t.due_date} tak. Unhe notification bhej di.`);
    msg(`Task ${t.code} assigned to ${t.assignee} by the AI Agent.`, "ok");
    await loadRecent(); flashRow(t.code); if (!$("page-tasks").classList.contains("hidden")) loadTasks();
  }

  // ── what the user said: a stop/cancel command acts at once, anything else goes to the agent (and cuts in if it is still working) ──
  const CANCEL_RE = /(cancel|rehne do|rahne do|chhod do|chod do|chhodo|mat karo|nahi chahiye|forget it|never mind|रहने दो|छोड़ दो|कैंसिल|मत करो)/;
  const STOP_RE = /^(stop|ruk|ruko|rukiye|ruk jao|ruk ja|band karo|band kar do|bas|bas karo|bas kar|wait|hold on|ek minute|ek second|thehro|रुको|रुक|बंद करो|बस|ठहरो)( |$)/;
  function handleUtterance(raw) {
    const text = (raw || "").trim();
    if (!text) return;
    if (gws) return gemSendText(text); // Gemini live: the model itself decides what "stop" or "cancel" means
    const w = words(text).join(" "), n = words(text).length;
    // "hmm", "ek minute", "sochta hu": the user is thinking. Stay quiet and keep listening (about 5 s of patience), do not answer.
    if (!busy && !speaking && n <= 6 && THINK_RE.test(w)) { patientUntil = Date.now() + 5000; showCaption(""); return; }
    if (n <= 6 && CANCEL_RE.test(w)) return stopWork(true, text);
    if (n <= 5 && STOP_RE.test(w)) return stopWork(false, text);
    // noise or an unreadable scrap (no real word): do not guess, ask again
    if (live && (!/[\p{L}\p{N}]/u.test(text) || (n === 1 && w.replace(/\s/g, "").length <= 2))) return askAgain();
    return send(text);
  }
  function askAgain() {
    const q = ["Sir, awaaz saaf nahi aayi, ek baar phir bolenge?", "Maaf kijiye sir, samajh nahi aaya. Dobara bataiye?", "Sir, theek se sunai nahi diya, phir se boliye."][Math.floor(Math.random() * 3)];
    bubble("ai", q); say(q);
  }
  // nobody speaks for a while after the agent finished: ask once instead of sitting silent
  let nudged = false;
  setInterval(() => {
    if (!live || gws || busy || speaking || !spokeAt) return; // (Gemini mode: the model handles silence)
    const idle = Date.now() - Math.max(spokeAt, lastHeardAt);
    if (idle > 25000 && !nudged) { nudged = true; const q = "Sir, aap wahin hain? Koi task ya kaam bataiye, main sunta hoon."; bubble("ai", q); say(q); }
    if (idle < 25000) nudged = false;
  }, 3000);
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
  let ackNext = false, lastPartial = "";
  async function send(text) {
    text = (text || "").trim();
    if (!text) return;
    if (gws) return gemSendText(text);
    const acked = ackNext; ackNext = false;
    if (busy) { curAbort?.abort(); interrupt(); fillEpoch++; } // you cut in while it was working: the old work stops, the new request starts
    const my = ++curTurn;
    curAbort = new AbortController();
    busy = true; refreshOrb(); setChips([]);
    bubble("user", text); $("agentText").value = ""; $("steps").innerHTML = "";
    const fills = [];
    const stale = () => my !== curTurn;
    try {
      const r = await api("/api/agent/message", { method: "POST", body: JSON.stringify({ text, acked }), signal: curAbort.signal });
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
          await handleAgentEvent(JSON.parse(line), fills, stale);
        }
      }
      await Promise.all(fills);
    } catch (e) { if (e.name !== "AbortError" && !stale()) bubble("err", "Connection problem. Please try again."); }
    finally { clearTimeout(progressTimer); if (!stale()) { busy = false; refreshOrb(); } }
  }
  // one event of the agent (from the SSE stream, or from {"type":"agent_event"} in the Gemini live socket)
  async function handleAgentEvent(ev, fills, stale) {
    const tts = live && !gws; // in a Gemini live session the model speaks itself: no Sarvam voice
    if (ev.type === "step") renderStep(ev);
    else if (ev.type === "page") openPage(ev.page, ev);
    else if (ev.type === "changed") { await Promise.all(fills); if (!stale()) { $("approval").classList.add("hidden"); refreshAfter(ev.areas, ev.summary); } }
    else if (ev.type === "choices") setChips(ev.options);
    else if (ev.type === "fill") fills.push(queueFill(ev.fields, ev.partial));
    else if (ev.type === "approval") { await Promise.all(fills); if (!stale()) renderApproval(ev.cards || ev.card); }
    else if (ev.type === "say" && ev.part) { // the reply arrives sentence by sentence: shown and spoken at once
      if (gws) return; // Gemini mode: the text comes as ai_text
      let b = document.getElementById("say-" + ev.id);
      if (!b) { b = bubble("ai", ""); b.id = "say-" + ev.id; }
      AR.addPart(b, ev.text); $("chat").scrollTop = 1e6;
      if (tts) say(AR.plain(ev.text));
    }
    else if (ev.type === "say") {
      if (gws) return;
      bubble("ai", ev.text);
      if (ev.progress) { if (tts) progressTimer = setTimeout(() => say(ev.text), 1800); } // a progress line is spoken only if the work is really slow
      else { clearTimeout(progressTimer); if (tts) say(AR.plain(ev.text)); }
    }
    else if (ev.type === "created") { await Promise.all(fills); if (!stale()) onCreated(ev.task, true); }
    else if (ev.type === "cancelled") $("approval").classList.add("hidden");
    else if (ev.type === "error") bubble("err", ev.message);
  }
  $("agentForm").addEventListener("submit", (e) => { e.preventDefault(); unlockAudio(); handleUtterance($("agentText").value); });

  // ── speaking: every line is queued in order, its audio starts downloading at once; the agent can talk while it works ──
  let audio = null, audioDone = null, speakEpoch = 0, speechPending = 0, speechChain = Promise.resolve();
  const clipCache = new Map(); // short lines (the quick "Ji sir.") are fetched once and are then instant
  function fetchClip(text) {
    if (clipCache.has(text)) return clipCache.get(text);
    const p = fetchClip1(text);
    if (text.length <= 40) { clipCache.set(text, p); p.then((b) => { if (!b) clipCache.delete(text); }); }
    return p;
  }
  function fetchClip1(text) {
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
    // when nothing is playing, the line is streamed: it starts after the first bytes (about 0.6 s) instead of after the whole clip;
    // lines queued behind a playing one are prepared meanwhile, and the short prepared ones ("Ji sir.") are instant
    const stream = speechPending === 1 && !clipCache.has(text) ? "/api/tts/stream?text=" + encodeURIComponent(text) : null;
    const clip = stream ? null : fetchClip(text);
    speechChain = speechChain
      .then(async () => {
        if (ep !== speakEpoch) return;
        if (stream) {
          if (await playStream(stream)) return;
          const blob = await fetchClip(text); // the stream failed before any sound: make the whole clip instead
          if (ep === speakEpoch && blob) await playBlob(blob, text); // no browser voice fallback: the Sarvam voice only
          return;
        }
        const blob = await clip; if (ep !== speakEpoch || !blob) return; await playBlob(blob, text);
      })
      .catch(() => {})
      .finally(() => { speechPending--; if (!speechPending) { speaking = false; spokeAt = Date.now(); refreshOrb(); } });
  }
  const player = new Audio();
  const SILENT = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
  // a ~20 ms fade in/out on each clip removes the click ("karkar") at clip joins (Sarvam returns each line as its own clip)
  const FADE_MS = 20, fade = { inRAF: 0, outRAF: 0, endTimer: 0 };
  function fadeIn(el) {
    try {
      cancelAnimationFrame(fade.inRAF); cancelAnimationFrame(fade.outRAF); clearTimeout(fade.endTimer);
      const t0 = performance.now(); el.volume = 0;
      const step = () => { const k = Math.min(1, (performance.now() - t0) / FADE_MS); el.volume = k; if (k < 1) fade.inRAF = requestAnimationFrame(step); };
      fade.inRAF = requestAnimationFrame(step);
    } catch {}
  }
  function fadeOut(el) {
    try {
      cancelAnimationFrame(fade.inRAF);
      const t0 = performance.now(), v0 = el.volume || 1;
      const step = () => { const k = Math.min(1, (performance.now() - t0) / FADE_MS); el.volume = Math.max(0, v0 * (1 - k)); if (k < 1) fade.outRAF = requestAnimationFrame(step); };
      fade.outRAF = requestAnimationFrame(step);
    } catch {}
  }
  function planEndFade(el) { try { clearTimeout(fade.endTimer); const d = el.duration; if (isFinite(d) && d > 0.2) fade.endTimer = setTimeout(() => fadeOut(el), Math.max(0, d * 1000 - FADE_MS - 10)); } catch {} }
  const resetVol = () => { try { clearTimeout(fade.endTimer); player.volume = 1; } catch {} };
  function unlockAudio() { try { player.src = SILENT; player.play().catch(() => {}); } catch {} } // inside a tap: later play() calls are then allowed on phones
  function playBlob(blob, text) {
    return new Promise((res) => {
      audioDone = res; audio = player;
      const url = URL.createObjectURL(blob);
      const done = () => { resetVol(); URL.revokeObjectURL(url); res(); };
      player.onended = player.onerror = done;
      player.onloadedmetadata = () => planEndFade(player);
      player.src = url;
      fadeIn(player);
      player.play().catch(() => { resetVol(); URL.revokeObjectURL(url); res(); }); // silent on failure, never the OS voice
    });
  }
  function playStream(url) { // true = it played (or was stopped), false = it failed before any sound
    return new Promise((res) => {
      audioDone = () => res(true); audio = player;
      let started = false;
      player.onplaying = () => { started = true; planEndFade(player); };
      player.onended = () => { resetVol(); res(true); };
      player.onerror = () => res(started);
      player.src = url;
      fadeIn(player);
      player.play().catch(() => { resetVol(); res(false); });
    });
  }
  // The browser/OS (speechSynthesis) fallback was removed on purpose: it often picked a female English voice that read the
  // Roman Hinglish as English ("chalan"/"chalana", high/low pitch). Now only the server Sarvam voice is ever used.
  function interrupt() { speakEpoch++; speaking = false; spokeAt = Date.now(); audio?.pause(); audioDone?.(); try { player.removeAttribute("src"); player.load(); } catch {} resetVol(); refreshOrb(); }

  // ── live listening (AssemblyAI, direct from the browser with a short-lived token) ──
  let ws = null, ctx = null, stream = null, node = null, pending = "", timer = null;
  let lastSpoken = "", spokeAt = 0, lastSent = null;
  const words = (t) => (t || "").toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
  // a rough sound-alike form of a word (Devanagari or Roman): consonants only. The agent's own voice can come back through the speaker as
  // Hindi letters while what it said is in Roman letters, so the two are compared by sound, not by spelling.
  const DEV = { "क": "k", "ख": "k", "ग": "g", "घ": "g", "च": "c", "छ": "c", "ज": "j", "झ": "j", "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "त": "t", "थ": "t", "द": "d", "ध": "d", "न": "n", "ण": "n", "प": "p", "फ": "p", "ब": "b", "भ": "b", "म": "m", "र": "r", "ल": "l", "व": "v", "श": "s", "ष": "s", "स": "s", "ड़": "d", "ढ़": "d", "क़": "k", "ख़": "k", "ग़": "g", "ज़": "j", "फ़": "p" };
  function skel(w) {
    let o = "";
    for (const ch of w.normalize("NFC")) o += DEV[ch] || (/[a-z]/.test(ch) ? ({ q: "k", w: "v", z: "j", f: "p", x: "ks", c: "k" }[ch] || ch) : "");
    return o.replace(/[aeiouyh]/g, "").replace(/(.)+/g, "$1");
  }
  const sounds = (t) => words(t).map(skel).filter((x) => x.length > 0);
  function isEcho(t) {
    if (!lastSpoken || (!speaking && Date.now() - spokeAt > 3000)) return false;
    const w = words(t); if (w.length < 2) return false;
    const heard = new Set(words(lastSpoken)), heardSnd = new Set(sounds(lastSpoken));
    const ok = w.filter((x) => heard.has(x) || (skel(x) && heardSnd.has(skel(x)))).length;
    return ok / w.length >= (w.length <= 3 ? 1 : 0.7);
  }
  function showCaption(t) { const c = $("caption"); c.textContent = t ? "🎙 " + t : ""; c.classList.toggle("hidden", !t); }
  $("liveBtn").addEventListener("click", () => (live ? stopLive() : startLive()));
  async function openToken(engine) {
    const r = await api("/api/voice/token" + (engine ? "?engine=" + engine : ""));
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Voice is not available");
    return j;
  }
  async function openSocket(j) {
    const sarvam = j.engine === "sarvam";
    const sock = new WebSocket(sarvam ? (location.protocol === "https:" ? "wss://" : "ws://") + location.host + j.url : j.url);
    sock.binaryType = "arraybuffer";
    await new Promise((res, rej) => { sock.onopen = res; sock.onerror = () => rej(new Error("Could not open the listening connection")); });
    if (sarvam) await new Promise((res, rej) => { const t = setTimeout(() => rej(new Error("slow")), 6000); sock.onmessage = () => { clearTimeout(t); res(); }; sock.onclose = () => { clearTimeout(t); rej(new Error("closed")); }; });
    return sock;
  }
  // what the listener heard: text so far (final = you finished the sentence)
  let lastHeardAt = 0;
  function heard(raw, final) {
    let text = (raw || "").trim();
    if (!text) return;
    lastHeardAt = Date.now();
    if (isEcho(text)) return; // the agent's own voice coming back through the speaker
    if (speaking && words(text).length >= 2) interrupt(); // you started talking: the agent stops and listens (barge-in)
    showCaption(text);
    if (!final) return;
    if (hold) { clearTimeout(hold.t); text = hold.text + " " + text; hold = null; showCaption(text); }
    // the sentence stops in the middle ("...bol do ki wo"): wait a moment for the rest instead of answering half of it
    if (DANGLING.test(words(text).join(" ")) && words(text).length >= 2) {
      const w = words(text).join(" "), wait = Date.now() < patientUntil || THINKING_END.test(w) ? 5000 : 2800; // thinking aloud: up to 5 s, other half-sentences: about 3 s
      showCaption(text); const held = text; hold = { text: held, t: setTimeout(() => { hold = null; dispatch(held); }, wait) }; return;
    }
    dispatch(text);
  }
  const THINKING_END = /(सोच रहा (हूँ|हूं|हु)|सोच रही (हूँ|हूं|हु)|सोचता (हूँ|हूं)|बोल रहा था|बोल रही थी|soch raha (hu|hoon)|soch rahi (hu|hoon)|sochta (hu|hoon)|bol raha tha|bol rahi thi)( (कि|ki))?$/;
  const DANGLING = new RegExp("(^| )(कि|वो|और|या|तो|को|से|का|की|के|में|साथ में|लेकिन|क्योंकि|जैसे|मतलब|यानी|ki|ke|ko|se|aur|ya|wo|woh|ka|mein|me|ke liye|ke lie|saath me|saath mein|lekin|kyunki|jaise|matlab)$|" + THINKING_END.source);
  const THINK_RE = /^(hm+|umm*|uhh*|हम्म+|ek minute|ek second|ek min|एक मिनट|एक सेकंड|sochne do|सोचने दो|ruko|रुको|ruk jao|wait|hold on|let me think|sochta (hu|hoon)|सोचता (हूँ|हूं)|soch raha (hu|hoon)|सोच रहा (हूँ|हूं))( |$)/;
  let hold = null, patientUntil = 0;
  function dispatch(text) {
    showCaption("");
    // no waiting: the request goes out the moment you finish. If you add more right after (within 2.5 s) while the agent has
    // not spoken yet, the first part is dropped and both parts go together as ONE request (the agent never answers half a sentence).
    if (lastSent && Date.now() - lastSent.at < 2500 && !speaking && busy && !CANCEL_RE.test(words(text).join(" ")) && !STOP_RE.test(words(text).join(" "))) {
      const joined = lastSent.text + " " + text; lastSent = { text: joined, at: Date.now() };
      [...$("chat").querySelectorAll(".bubble.user")].pop()?.remove();
      return handleUtterance(joined);
    }
    lastSent = { text, at: Date.now() };
    quickAck(text);
    ackDone = false; lastPartial = "";
    handleUtterance(text);
  }
  // a short, quick acknowledgement the moment you finish (already prepared, so it is instant), but only now and then and never the same one
  // twice in a row, so it sounds like a person and not like a machine saying "Ji sir" every time. The agent is told when one was said.
  const ACKS = ["Ji sir.", "Haan sir.", "Achha.", "Theek hai sir.", "Bilkul.", "Samjha sir.", "Haan, dekhta hoon.", "Theek hai, abhi dekhta hoon.", "Achha sir, ek baar dekhta hoon.", "Haan sir, karta hoon."];
  let lastAck = -1, sinceAck = 9, ackDone = false;
  function quickAck(text) {
    if (ackDone) return; // already said when you stopped speaking (before the words were final)
    const w = words(text).join(" "), n = words(text).length;
    sinceAck++;
    if (!live || speaking || n < 4 || (n <= 6 && CANCEL_RE.test(w)) || (n <= 5 && STOP_RE.test(w))) return; // short answers like "haan" get a direct reply
    if (sinceAck < 2 || Math.random() > 0.8) return; // never on two turns in a row
    let k; do { k = Math.floor(Math.random() * ACKS.length); } while (k === lastAck);
    lastAck = k; sinceAck = 0; ackNext = true; ackDone = true; say(ACKS[k]);
    setTimeout(() => { ackDone = false; }, 6000); // if the words never become final (noise), the next real sentence may get its own
  }
  let starting = false;
  async function startLive(hello) {
    if (live || starting) return;
    starting = true;
    if (gemOn()) return startGemini(hello);
    $("agentNote").textContent = "Connecting the microphone…";
    if (hello) say(hello); // the greeting starts at once, while the microphone and the listening connection are still being set up
    try {
      ctx = new AudioContext(); ctx.resume(); // created inside the tap, so the browser lets it run
      let j;
      [j, stream] = await Promise.all([ // all three at the same time: the ticket, the microphone, the audio module
        openToken(""),
        navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } }),
        ctx.audioWorklet.addModule("/static/voice-worklet.js"),
      ]);
      try { ws = await openSocket(j); }
      catch (e) { if (j.engine !== "sarvam") throw e; j = await openToken("assembly"); ws = await openSocket(j); } // the Indian-language service is not reachable: use the other one
      const mine = ws;
      ws.onmessage = (m) => {
        if (ws !== mine) return;
        const d = JSON.parse(m.data);
        if (j.engine === "sarvam") {
          if (d.event === "transcript.partial" || d.event === "transcript.final") { if (d.event === "transcript.partial" && d.text) lastPartial = d.text; heard(d.text, d.event === "transcript.final"); }
          else if (d.event === "vad.speech_end" && lastPartial && !isEcho(lastPartial) && !DANGLING.test(words(lastPartial).join(" "))) quickAck(lastPartial); // you stopped talking: the short reply starts now, not after the text is final
        }
        else if (d.type === "Turn") heard(d.transcript, d.end_of_turn && d.turn_is_formatted);
      };
      ws.onclose = () => { if (ws === mine && live) { stopLive(); $("agentNote").textContent = "The listening connection closed. Tap Live to start again."; } };
      const src = ctx.createMediaStreamSource(stream);
      node = new AudioWorkletNode(ctx, "voice-pcm");
      node.port.onmessage = (e) => { if (ws?.readyState === 1) ws.send(e.data); };
      src.connect(node);
      const mute = ctx.createGain(); mute.gain.value = 0; node.connect(mute); mute.connect(ctx.destination);
      live = true; $("liveBtn").classList.add("on"); $("liveBtn").textContent = "■ Stop";
      $("agentNote").textContent = "Live: just talk. Tap the orb to interrupt the agent.";
      refreshOrb();
      ACKS.forEach((a) => fetchClip(a)); // prepared now, so they play without any wait later
    } catch (e) { stopLive(); $("agentNote").textContent = e.message || "Could not start live voice"; }
    finally { starting = false; }
  }
  // ── Gemini Live (speech to speech): used only when /api/status says live_engine = "gemini"; otherwise none of this runs ──
  // One WebSocket (/ws/live): mic PCM16 16 kHz goes up, PCM16 24 kHz voice + JSON events (state, transcripts, agent_event) come down.
  let gws = null, gplayer = null, gAi = null, gAiRaw = "", gSkipAi = false, gFills = [];
  const gemOn = () => !!(STATUS && STATUS.live_engine === "gemini" && window.GeminiPlayer);
  const gemSend = (o) => { try { if (gws && gws.readyState === 1) gws.send(JSON.stringify(o)); } catch {} };
  function gemInterrupt() { gplayer?.flush(); gemSend({ type: "interrupt" }); busy = false; speaking = false; spokeAt = Date.now(); refreshOrb(); }
  function gemSendText(text) {
    if (!gws || gws.readyState !== 1) return;
    gplayer?.flush(); gAi = null; gAiRaw = ""; gSkipAi = false;
    bubble("user", text); $("agentText").value = ""; $("steps").innerHTML = ""; setChips([]);
    gemSend({ type: "text", text }); busy = true; refreshOrb();
  }
  async function gemMessage(m) {
    if (typeof m.data !== "string") { gplayer?.push(m.data); return; }
    let d; try { d = JSON.parse(m.data); } catch { return; }
    if (d.type === "state") { busy = d.state === "thinking"; refreshOrb(); } // speaking comes from the audio that really plays
    else if (d.type === "user_text") {
      const t = (d.text || "").trim();
      if (!d.final) { if (t) { lastHeardAt = Date.now(); showCaption(t); } return; }
      showCaption("");
      if (!t) return;
      bubble("user", t); gAi = null; gAiRaw = ""; gSkipAi = false; $("steps").innerHTML = ""; setChips([]); gFills = [];
    }
    else if (d.type === "ai_text") {
      if (gSkipAi || !d.text) return; // the opening greeting is already on screen
      if (!gAi) { gAi = bubble("ai", ""); gAiRaw = ""; }
      gAiRaw += d.text; gAi.dataset.raw = gAiRaw; gAi.innerHTML = AR.md(gAiRaw); $("chat").scrollTop = 1e6;
    }
    else if (d.type === "interrupted") { gplayer?.flush(); gAi = null; gSkipAi = false; }
    else if (d.type === "turn_complete") { gAi = null; gSkipAi = false; busy = false; spokeAt = Date.now(); refreshOrb(); }
    else if (d.type === "agent_event" && d.event) { try { await handleAgentEvent(d.event, gFills, () => false); } catch (e) { console.warn("agent_event", e); } }
    else if (d.type === "error") bubble("err", d.message || "Something went wrong.");
  }
  async function startGemini(hello) {
    $("agentNote").textContent = "Connecting the microphone…";
    try {
      ctx = new AudioContext(); ctx.resume(); // created inside the tap, so phones let it play
      let j;
      [j, stream] = await Promise.all([
        openToken("gemini"),
        navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } }),
        ctx.audioWorklet.addModule("/static/voice-worklet.js"),
      ]);
      const sock = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + j.url);
      sock.binaryType = "arraybuffer";
      gws = sock;
      await new Promise((res, rej) => { const t = setTimeout(() => rej(new Error("The voice connection is slow. Please try again.")), 10000); sock.onopen = () => { clearTimeout(t); res(); }; sock.onerror = () => { clearTimeout(t); rej(new Error("Could not open the voice connection")); }; });
      gplayer = GeminiPlayer.create(ctx, (on) => { speaking = on; if (!on) spokeAt = Date.now(); refreshOrb(); });
      sock.onmessage = (m) => { if (gws === sock) gemMessage(m); };
      sock.onclose = () => { if (gws === sock && live) { stopLive(); $("agentNote").textContent = "The voice connection closed. Tap Live to start again."; } };
      const src = ctx.createMediaStreamSource(stream);
      node = new AudioWorkletNode(ctx, "voice-pcm");
      node.port.onmessage = (e) => { if (sock.readyState === 1 && sock.bufferedAmount < 1e6) sock.send(e.data); };
      src.connect(node);
      const mute = ctx.createGain(); mute.gain.value = 0; node.connect(mute); mute.connect(ctx.destination);
      live = true; $("liveBtn").classList.add("on"); $("liveBtn").textContent = "■ Stop";
      $("agentNote").textContent = "Live: just talk. Tap the orb to interrupt the agent.";
      if (hello) { gSkipAi = true; gemSend({ type: "text", text: "Greet the user now in one short Hinglish sentence, exactly: " + hello }); }
      refreshOrb();
    } catch (e) { stopLive(); $("agentNote").textContent = e.message || "Could not start live voice"; }
    finally { starting = false; }
  }
  function gemStop() {
    const sock = gws; gws = null;
    try { if (sock) { sock.onclose = sock.onmessage = null; if (sock.readyState === 1) sock.send(JSON.stringify({ type: "stop" })); sock.close(); } } catch {}
    try { gplayer?.close(); } catch {}
    if (sock) { busy = false; speaking = false; }
    gplayer = null; gAi = null; gAiRaw = ""; gSkipAi = false; gFills = [];
  }
  function stopLive() {
    const wasLive = live; live = false; gemStop(); clearTimeout(timer); pending = ""; showCaption("");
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
    if (!gemOn()) fetchClip(greetText()); // the greeting is prepared before the first tap, so it starts the moment the agent opens
    if (!STATUS.ai) $("agentNote").textContent = "AI key not set on the server: the agent cannot answer yet.";
    if (!STATUS.listen && !gemOn()) $("liveBtn").style.display = "none";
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
