"""Every change the system can make (employees, departments, leaves, holidays, weekly off, tasks, undo) in ONE place.

propose(action, params) validates and describes a change WITHOUT writing anything: it is what the approval card shows.
apply(action, params)   re-validates and writes it, and records every touched row (before/after) so that "undo" can reverse it.

The AI agent reaches these only through its tools, the screen reaches them through the same functions: one set of rules for both.
Deleting is a soft delete (the row stays, marked inactive/deleted) so nothing is lost.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from typing import Any, Callable

from . import config, db, tools

ROLES = ("EMPLOYEE", "MANAGER", "ADMIN")
LEAVE_TYPES = ("casual", "medical", "half_day", "other")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_ALIASES = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}


class Plan(dict):
    """What a change would do. ok = nothing blocks it."""

    def __init__(self, action: str, params: dict[str, Any]):
        super().__init__(action=action, params=params, title="", rows=[], warnings=[], conflicts=[], missing=[], danger=False, areas=[])

    def row(self, label: str, value: Any) -> None:
        self["rows"].append({"label": label, "value": str(value)})

    @property
    def ok(self) -> bool:
        return not self["conflicts"] and not self["missing"]


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _is_date(v: Any) -> bool:
    return tools._is_date(v)


def _employee(conn: sqlite3.Connection, eid: Any, active_only: bool = True) -> dict[str, Any] | None:
    i = _int(eid)
    if i is None:
        return None
    rows = db.rows(conn, "SELECT u.id, u.name, u.role, u.email, u.active, u.department_id, d.name AS department FROM users u JOIN departments d ON d.id = u.department_id WHERE u.id = ?", (i,))
    if not rows or (active_only and not rows[0]["active"]):
        return None
    return rows[0]


def _department(conn: sqlite3.Connection, ref: Any) -> dict[str, Any] | None:
    i = _int(ref)
    if i is not None:
        rows = db.rows(conn, "SELECT id, name FROM departments WHERE id = ? AND active = 1", (i,))
        return rows[0] if rows else None
    return tools.match_department(conn, str(ref or "")) if str(ref or "").strip() else None


def _open_tasks_of(conn: sqlite3.Connection, eid: int) -> list[dict[str, Any]]:
    return db.rows(conn, "SELECT id, code, title, due_date, status FROM tasks WHERE assignee_id = ? AND deleted = 0 AND status != 'done' ORDER BY due_date", (eid,))


def pick_tasks(conn: sqlite3.Connection, p: dict[str, Any]) -> list[dict[str, Any]]:
    """The tasks a change talks about: by code(s), by id(s), or 'tasks of this employee (with this status)'."""
    codes = p.get("task_codes") or ([p["task_code"]] if p.get("task_code") else [])
    ids = p.get("task_ids") or ([p["task_id"]] if p.get("task_id") else [])
    sql = ("SELECT t.id, t.code, t.title, t.description, t.due_date, t.due_time, t.frequency, t.priority, t.status, t.assignee_id, u.name AS assignee "
           "FROM tasks t JOIN users u ON u.id = t.assignee_id WHERE t.deleted = 0")
    if codes:
        marks = ",".join("?" for _ in codes)
        return db.rows(conn, sql + f" AND upper(t.code) IN ({marks}) ORDER BY t.id", tuple(str(c).upper() for c in codes))
    if ids:
        ints = [i for i in (_int(x) for x in ids) if i is not None]
        if not ints:
            return []
        marks = ",".join("?" for _ in ints)
        return db.rows(conn, sql + f" AND t.id IN ({marks}) ORDER BY t.id", tuple(ints))
    eid = _int(p.get("employee_id"))
    if eid is not None:
        status = p.get("status")
        extra, args = "", [eid]
        if status in ("pending", "overdue", "done"):
            extra, args = " AND t.status = ?", [eid, status]
        elif status in ("open", None):
            extra = " AND t.status != 'done'" if status == "open" else ""
        return db.rows(conn, sql + " AND t.assignee_id = ?" + extra + " ORDER BY t.due_date", tuple(args))
    return []


# ─── validation: one function per action, each fills a Plan ───────────────────────────────────

def _v_employee_create(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    name = " ".join(str(p.get("name") or "").split()).title()[:80]
    dept = _department(conn, p.get("department") or p.get("department_id"))
    role = str(p.get("role") or "EMPLOYEE").upper()
    if not name:
        plan["missing"].append("name")
    if not dept:
        plan["missing"].append("department")
    if role not in ROLES:
        role = "EMPLOYEE"
    email = str(p.get("email") or "").strip() or (name.lower().replace(" ", ".") + "@example.com")
    p.update(name=name, department_id=dept["id"] if dept else None, role=role, email=email)
    if name and conn.execute("SELECT 1 FROM users WHERE active = 1 AND lower(name) = lower(?)", (name,)).fetchone():
        plan["warnings"].append(f"There is already an employee named {name}.")
    plan["title"] = f"Add employee {name}"
    plan.row("Name", name); plan.row("Department", dept["name"] if dept else "?"); plan.row("Role", role.title()); plan.row("Email", email)
    plan["areas"] = ["employees", "meta"]


def _v_employee_update(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    emp = _employee(conn, p.get("employee_id"))
    if not emp:
        plan["missing"].append("employee"); return
    plan["title"] = f"Update {emp['name']}"
    changed = False
    for key, label in (("name", "Name"), ("role", "Role"), ("email", "Email")):
        if str(p.get(key) or "").strip():
            new = " ".join(str(p[key]).split())
            if key == "name":
                new = new.title()[:80]
            if key == "role":
                new = new.upper()
                if new not in ROLES:
                    plan["conflicts"].append(f"Role must be one of {', '.join(r.title() for r in ROLES)}."); continue
            p[key] = new
            if str(emp[key]) != new:
                changed = True
                plan.row(label, f"{emp[key] if key != 'role' else str(emp[key]).title()} → {new if key != 'role' else new.title()}")
        else:
            p.pop(key, None)
    if not changed and not plan["conflicts"]:
        plan["conflicts"].append("Nothing to change.")
    plan["areas"] = ["employees", "meta"]


def _v_employee_move(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    emp = _employee(conn, p.get("employee_id"))
    dept = _department(conn, p.get("department") or p.get("department_id"))
    if not emp:
        plan["missing"].append("employee")
    if not dept:
        plan["missing"].append("department")
    if not emp or not dept:
        return
    p["department_id"] = dept["id"]
    plan["title"] = f"Move {emp['name']} to {dept['name']}"
    plan.row("Employee", emp["name"]); plan.row("Department", f"{emp['department']} → {dept['name']}")
    if emp["department_id"] == dept["id"]:
        plan["conflicts"].append(f"{emp['name']} is already in {dept['name']}.")
    n = len(_open_tasks_of(conn, emp["id"]))
    if n:
        plan["warnings"].append(f"{n} open task(s) stay with {emp['name']}.")
    plan["areas"] = ["employees", "tasks"]


def _v_employee_delete(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    emp = _employee(conn, p.get("employee_id"))
    if not emp:
        plan["missing"].append("employee"); return
    plan["danger"] = True
    plan["title"] = f"Remove {emp['name']}"
    plan.row("Employee", f"{emp['name']} ({emp['department']})")
    if emp["id"] == db.CURRENT_USER_ID:
        plan["conflicts"].append("You cannot remove yourself."); return
    open_tasks = _open_tasks_of(conn, emp["id"])
    target = _employee(conn, p.get("reassign_to"))
    if open_tasks:
        if target and target["id"] != emp["id"]:
            p["reassign_to"] = target["id"]
            plan.row("Open tasks", f"{len(open_tasks)} → given to {target['name']}")
        elif p.get("delete_open_tasks"):
            plan.row("Open tasks", f"{len(open_tasks)} will be deleted")
        else:
            plan["conflicts"].append(f"{emp['name']} has {len(open_tasks)} open task(s). Say who should get them (reassign_to) or that they should be deleted (delete_open_tasks).")
    plan["warnings"].append("The record is kept (soft delete); it can be brought back with undo.")
    plan["areas"] = ["employees", "tasks", "leaves", "meta"]


def _v_department_create(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    name = " ".join(str(p.get("name") or "").split()).title()[:60]
    if not name:
        plan["missing"].append("name"); return
    p["name"] = name
    plan["title"] = f"Add department {name}"; plan.row("Name", name)
    if conn.execute("SELECT 1 FROM departments WHERE active = 1 AND lower(name) = lower(?)", (name,)).fetchone():
        plan["conflicts"].append(f"{name} already exists.")
    plan["areas"] = ["departments", "meta"]


def _v_department_rename(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    dept = _department(conn, p.get("department_id") or p.get("department"))
    name = " ".join(str(p.get("name") or p.get("new_name") or "").split()).title()[:60]
    if not dept:
        plan["missing"].append("department")
    if not name:
        plan["missing"].append("name")
    if not dept or not name:
        return
    p.update(department_id=dept["id"], name=name)
    plan["title"] = f"Rename {dept['name']} to {name}"; plan.row("Department", f"{dept['name']} → {name}")
    if conn.execute("SELECT 1 FROM departments WHERE active = 1 AND lower(name) = lower(?) AND id != ?", (name, dept["id"])).fetchone():
        plan["conflicts"].append(f"{name} already exists.")
    plan["areas"] = ["departments", "employees", "meta"]


def _v_department_delete(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    dept = _department(conn, p.get("department_id") or p.get("department"))
    if not dept:
        plan["missing"].append("department"); return
    p["department_id"] = dept["id"]
    plan["danger"] = True
    plan["title"] = f"Remove department {dept['name']}"; plan.row("Department", dept["name"])
    people = db.rows(conn, "SELECT id, name FROM users WHERE department_id = ? AND active = 1", (dept["id"],))
    if db.departments(conn) and len(db.departments(conn)) <= 1:
        plan["conflicts"].append("This is the last department.")
    if people:
        target = _department(conn, p.get("move_to"))
        if target and target["id"] != dept["id"]:
            p["move_to"] = target["id"]
            plan.row("People", f"{len(people)} move to {target['name']}")
        else:
            plan["conflicts"].append(f"{dept['name']} has {len(people)} employee(s). Say which department they should move to (move_to).")
    plan["warnings"].append("The record is kept (soft delete); it can be brought back with undo.")
    plan["areas"] = ["departments", "employees", "meta"]


def _v_leave_create(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    emp = _employee(conn, p.get("employee_id"))
    start = p.get("from_date") or p.get("date")
    end = p.get("to_date") or start
    if not emp:
        plan["missing"].append("employee")
    if not _is_date(start):
        plan["missing"].append("from_date")
    if not emp or not _is_date(start):
        return
    if not _is_date(end):
        end = start
    ltype = str(p.get("type") or "casual").lower()
    p.update(from_date=str(start), to_date=str(end), type=ltype if ltype in LEAVE_TYPES else "casual", reason=str(p.get("reason") or "")[:200])
    plan["title"] = f"Leave for {emp['name']}"
    plan.row("Employee", emp["name"]); plan.row("From", tools.day_label(p["from_date"])); plan.row("To", tools.day_label(p["to_date"])); plan.row("Type", p["type"].replace("_", " "))
    if p["to_date"] < p["from_date"]:
        plan["conflicts"].append("The end date is before the start date.")
    if p["to_date"] < config.today_ist():
        plan["warnings"].append("This leave is in the past.")
    if conn.execute("SELECT 1 FROM leaves WHERE user_id = ? AND from_date <= ? AND to_date >= ? AND deleted = 0", (emp["id"], p["to_date"], p["from_date"])).fetchone():
        plan["warnings"].append(f"{emp['name']} already has a leave in these days.")
    clash = db.rows(conn, "SELECT code, title, due_date FROM tasks WHERE assignee_id = ? AND deleted = 0 AND status != 'done' AND due_date BETWEEN ? AND ? ORDER BY due_date",
                    (emp["id"], p["from_date"], p["to_date"]))
    target = _employee(conn, p.get("reassign_to"))
    if clash and target and target["id"] != emp["id"]:
        p["reassign_to"] = target["id"]
        plan.row("Tasks in these days", f"{len(clash)} → given to {target['name']}")
    elif clash:
        p.pop("reassign_to", None)
        plan["warnings"].append(f"{len(clash)} open task(s) fall in these days: " + ", ".join(f"{c['code']} ({c['due_date']})" for c in clash[:4]) + ". Ask whether to give them to someone else.")
    plan["areas"] = ["leaves", "tasks"]


def _leave(conn: sqlite3.Connection, lid: Any) -> dict[str, Any] | None:
    i = _int(lid)
    rows = db.rows(conn, "SELECT l.id, l.user_id, u.name, l.from_date, l.to_date, l.type, l.reason FROM leaves l JOIN users u ON u.id = l.user_id WHERE l.id = ? AND l.deleted = 0", (i,)) if i is not None else []
    return rows[0] if rows else None


def _v_leave_update(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    lv = _leave(conn, p.get("leave_id"))
    if not lv:
        plan["missing"].append("leave"); return
    plan["title"] = f"Change the leave of {lv['name']}"
    start, end = p.get("from_date") or lv["from_date"], p.get("to_date") or lv["to_date"]
    if not (_is_date(start) and _is_date(end)):
        plan["conflicts"].append("The dates must look like 2026-12-14."); return
    if end < start:
        plan["conflicts"].append("The end date is before the start date."); return
    p.update(from_date=start, to_date=end)
    if p.get("type") in LEAVE_TYPES:
        pass
    else:
        p["type"] = lv["type"]
    p["reason"] = str(p.get("reason") if p.get("reason") is not None else lv["reason"] or "")[:200]
    plan.row("Employee", lv["name"]); plan.row("Dates", f"{lv['from_date']} → {lv['to_date']}  becomes  {start} → {end}")
    if (start, end, p["type"]) == (lv["from_date"], lv["to_date"], lv["type"]):
        plan["conflicts"].append("Nothing to change.")
    plan["areas"] = ["leaves"]


def _v_leave_delete(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    lv = _leave(conn, p.get("leave_id"))
    if not lv:
        plan["missing"].append("leave"); return
    plan["title"] = f"Cancel the leave of {lv['name']}"
    plan.row("Employee", lv["name"]); plan.row("Dates", f"{lv['from_date']} → {lv['to_date']}")
    plan["areas"] = ["leaves"]


def _v_holiday_create(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    name = str(p.get("name") or "").strip()[:80]
    if not _is_date(p.get("date")):
        plan["missing"].append("date")
    if not name:
        plan["missing"].append("name")
    if plan["missing"]:
        return
    p["name"] = name
    plan["title"] = f"Add holiday {name}"; plan.row("Date", tools.day_label(p["date"])); plan.row("Name", name)
    if conn.execute("SELECT 1 FROM holidays WHERE date = ?", (p["date"],)).fetchone():
        plan["conflicts"].append("There is already a holiday on this date.")
    plan["areas"] = ["holidays"]


def _holiday(conn: sqlite3.Connection, date: Any) -> dict[str, Any] | None:
    rows = db.rows(conn, "SELECT date, name FROM holidays WHERE date = ?", (str(date),)) if _is_date(date) else []
    return rows[0] if rows else None


def _v_holiday_update(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    h = _holiday(conn, p.get("date"))
    if not h:
        plan["missing"].append("holiday (date)"); return
    new_date = p.get("new_date") or h["date"]
    name = str(p.get("name") or h["name"]).strip()[:80]
    if not _is_date(new_date):
        plan["conflicts"].append("new_date must look like 2026-12-14."); return
    p.update(new_date=new_date, name=name)
    plan["title"] = f"Change holiday {h['name']}"; plan.row("Date", f"{h['date']} → {new_date}"); plan.row("Name", f"{h['name']} → {name}")
    if new_date != h["date"] and _holiday(conn, new_date):
        plan["conflicts"].append("There is already a holiday on the new date.")
    if (new_date, name) == (h["date"], h["name"]):
        plan["conflicts"].append("Nothing to change.")
    plan["areas"] = ["holidays"]


def _v_holiday_delete(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    h = _holiday(conn, p.get("date"))
    if not h:
        plan["missing"].append("holiday (date)"); return
    plan["title"] = f"Remove holiday {h['name']}"; plan.row("Date", tools.day_label(h["date"])); plan.row("Name", h["name"])
    plan["areas"] = ["holidays"]


def parse_days(raw: Any) -> list[int] | None:
    out: list[int] = []
    for item in raw if isinstance(raw, list) else [raw]:
        if isinstance(item, int) and 0 <= item <= 6:
            out.append(item); continue
        key = str(item or "").strip().lower()
        if key in DAYS:
            out.append(DAYS.index(key))
        elif key[:3] in DAY_ALIASES:
            out.append(DAY_ALIASES[key[:3]])
        elif key.isdigit() and 0 <= int(key) <= 6:
            out.append(int(key))
        else:
            return None
    return sorted(set(out))


def _v_weekly_off(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    days = parse_days(p.get("days"))
    if not days:
        plan["conflicts"].append("Tell me the weekly off day(s), for example Sunday, or Saturday and Sunday."); return
    if len(days) > 3:
        plan["conflicts"].append("That is too many weekly off days."); return
    p["days"] = days
    cur = tools.weekly_off(conn)
    plan["title"] = "Change the weekly off"
    plan.row("Weekly off", f"{', '.join(DAYS[d].title() for d in cur)} → {', '.join(DAYS[d].title() for d in days)}")
    if days == cur:
        plan["conflicts"].append("It is already set like this.")
    plan["areas"] = ["settings", "holidays"]


def _v_task_update(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    rows = pick_tasks(conn, p)
    if len(rows) != 1:
        plan["missing"].append("task (one task code)"); return
    t = rows[0]
    plan["title"] = f"Edit task {t['code']}"
    plan.row("Task", f"{t['code']} {t['title']}")
    changed = False
    for key, label in (("title", "Title"), ("description", "Description"), ("due_date", "Due date"), ("due_time", "Due time"), ("frequency", "Repeats"), ("priority", "Priority")):
        if p.get(key) in (None, ""):
            p.pop(key, None); continue
        v = str(p[key]).strip()
        if key == "due_date" and not _is_date(v):
            plan["conflicts"].append("due_date must look like 2026-12-14."); continue
        if key == "due_time" and not tools._is_time(v):
            plan["conflicts"].append("due_time must look like 09:30."); continue
        if key == "frequency" and v not in tools.FREQUENCIES:
            plan["conflicts"].append("frequency must be one_time, daily, weekly or monthly."); continue
        if key == "priority" and v not in ("low", "normal", "high"):
            plan["conflicts"].append("priority must be low, normal or high."); continue
        p[key] = v[:200 if key == "title" else 500]
        if str(t[key]) != p[key]:
            changed = True; plan.row(label, f"{t[key]} → {p[key]}")
    if "due_date" in p:
        reason = tools.blocking_reason(conn, t["assignee_id"], p["due_date"])
        if reason:
            plan["warnings"].append(reason)
    if not changed and not plan["conflicts"]:
        plan["conflicts"].append("Nothing to change.")
    p["task_ids"] = [t["id"]]
    plan["areas"] = ["tasks"]


def _v_task_reassign(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    target = _employee(conn, p.get("to_employee_id"))
    rows = pick_tasks(conn, p)
    if not target:
        plan["missing"].append("to_employee_id")
    if not rows:
        plan["missing"].append("tasks (task_codes, or employee_id and status)")
    if not target or not rows:
        return
    rows = [r for r in rows if r["assignee_id"] != target["id"]]
    if not rows:
        plan["conflicts"].append(f"Those tasks already belong to {target['name']}."); return
    p["task_ids"] = [r["id"] for r in rows]; p["to_employee_id"] = target["id"]
    plan["title"] = f"Give {len(rows)} task(s) to {target['name']}"
    plan.row("To", f"{target['name']} ({target['department']})")
    plan.row("Tasks", ", ".join(f"{r['code']} {r['title']}" for r in rows[:4]) + (f" and {len(rows) - 4} more" if len(rows) > 4 else ""))
    blocked = [r for r in rows if tools.blocking_reason(conn, target["id"], r["due_date"]) and r["due_date"] >= config.today_ist()]
    if blocked:
        plan["warnings"].append(f"{target['name']} is not available on the due date of {len(blocked)} of them (leave, holiday or weekly off).")
    plan["areas"] = ["tasks"]


def _v_task_status(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    rows = pick_tasks(conn, p)
    status = str(p.get("status") or "").lower()
    if status not in ("pending", "done"):
        plan["conflicts"].append("status must be pending or done.")
    if not rows:
        plan["missing"].append("tasks (task_codes, or employee_id and status)")
    if not rows or status not in ("pending", "done"):
        return
    p["task_ids"] = [r["id"] for r in rows]; p["status"] = status
    plan["title"] = f"Mark {len(rows)} task(s) as {status}"
    plan.row("Tasks", ", ".join(f"{r['code']} {r['title']}" for r in rows[:4]) + (f" and {len(rows) - 4} more" if len(rows) > 4 else ""))
    plan["areas"] = ["tasks"]


def _v_task_delete(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    rows = pick_tasks(conn, p)
    if not rows:
        plan["missing"].append("tasks (task_codes, or employee_id and status)"); return
    p["task_ids"] = [r["id"] for r in rows]
    plan["danger"] = True
    plan["title"] = f"Delete {len(rows)} task(s)"
    plan.row("Tasks", ", ".join(f"{r['code']} {r['title']}" for r in rows[:4]) + (f" and {len(rows) - 4} more" if len(rows) > 4 else ""))
    if len(rows) > 5:
        plan["warnings"].append("This deletes many tasks at once.")
    plan["warnings"].append("The records are kept (soft delete); they can be brought back with undo.")
    plan["areas"] = ["tasks"]


def _last_set(conn: sqlite3.Connection) -> dict[str, Any] | None:
    r = db.rows(conn, "SELECT set_id, summary, ts FROM changes WHERE undone = 0 ORDER BY set_id DESC LIMIT 1")
    return r[0] if r else None


def _v_undo(conn: sqlite3.Connection, p: dict[str, Any], plan: Plan) -> None:
    last = _last_set(conn)
    if not last:
        plan["conflicts"].append("There is nothing to undo."); return
    p["set_id"] = last["set_id"]
    plan["title"] = "Undo the last change"
    plan.row("Last change", last["summary"])
    plan["areas"] = ["employees", "departments", "leaves", "holidays", "tasks", "settings", "meta"]


VALIDATORS: dict[str, Callable[[sqlite3.Connection, dict[str, Any], Plan], None]] = {
    "employee.create": _v_employee_create, "employee.update": _v_employee_update, "employee.move": _v_employee_move, "employee.delete": _v_employee_delete,
    "department.create": _v_department_create, "department.rename": _v_department_rename, "department.delete": _v_department_delete,
    "leave.create": _v_leave_create, "leave.update": _v_leave_update, "leave.delete": _v_leave_delete,
    "holiday.create": _v_holiday_create, "holiday.update": _v_holiday_update, "holiday.delete": _v_holiday_delete,
    "settings.weekly_off": _v_weekly_off,
    "task.update": _v_task_update, "task.reassign": _v_task_reassign, "task.status": _v_task_status, "task.delete": _v_task_delete,
    "undo": _v_undo,
}
ACTION_NAMES = tuple(VALIDATORS)


def propose(conn: sqlite3.Connection, action: str, params: dict[str, Any] | None) -> Plan:
    """Validates a change and describes it. Writes nothing."""
    p = dict(params or {})
    plan = Plan(action, p)
    fn = VALIDATORS.get(action)
    if not fn:
        plan["conflicts"].append(f"Unknown action '{action}'. Known: {', '.join(ACTION_NAMES)}.")
        return plan
    fn(conn, p, plan)
    plan["params"] = p
    return plan


# ─── writing, with a before/after record of every row (this is what undo reads) ───────────────

class Recorder:
    def __init__(self, conn: sqlite3.Connection, action: str, summary: str, actor: str, via: str):
        self.conn, self.action, self.summary, self.actor, self.via = conn, action, summary, actor, via
        self.set_id = (conn.execute("SELECT COALESCE(MAX(set_id), 0) + 1 FROM changes").fetchone()[0])

    def _log(self, table: str, row_id: Any, op: str, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        self.conn.execute(
            "INSERT INTO changes(set_id, ts, actor, via, action, summary, table_name, row_id, op, before, after, undone) VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
            (self.set_id, config.now_ist().isoformat(timespec="seconds"), self.actor, self.via, self.action, self.summary, table, str(row_id), op,
             json.dumps(before, default=str) if before is not None else None, json.dumps(after, default=str) if after is not None else None),
        )

    def insert(self, table: str, values: dict[str, Any], pk: str = "id") -> Any:
        cols = ",".join(values)
        cur = self.conn.execute(f"INSERT INTO {table}({cols}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))
        row_id = values.get(pk) if values.get(pk) is not None else cur.lastrowid
        after = db.rows(self.conn, f"SELECT * FROM {table} WHERE {pk} = ?", (row_id,))
        self._log(table, row_id, "insert", None, after[0] if after else None)
        return row_id

    def update(self, table: str, row_id: Any, fields: dict[str, Any], pk: str = "id") -> None:
        before = db.rows(self.conn, f"SELECT * FROM {table} WHERE {pk} = ?", (row_id,))
        if not before:
            return
        sets = ",".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE {table} SET {sets} WHERE {pk} = ?", (*fields.values(), row_id))
        after = db.rows(self.conn, f"SELECT * FROM {table} WHERE {pk} = ?", (fields.get(pk, row_id),))  # the key itself may have changed (a holiday moved to another date)
        self._log(table, row_id, "update", before[0], after[0] if after else None)


def _next_id(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT COALESCE(MAX(id), 0) + 1 FROM {table}").fetchone()[0]


def apply(conn: sqlite3.Connection, action: str, params: dict[str, Any] | None, actor: str = "Satyendra Admin", via: str = "agent") -> dict[str, Any]:
    """Re-validates, then writes. The answer is read back from the database."""
    plan = propose(conn, action, params)
    if not plan.ok:
        msg = "; ".join(plan["conflicts"] or [f"missing: {', '.join(plan['missing'])}"])
        return {"ok": False, "error": msg, "missing": plan["missing"], "conflicts": plan["conflicts"]}
    p, rec = plan["params"], Recorder(conn, action, plan["title"], actor, via)
    if action == "undo":
        return _undo(conn, p["set_id"], plan)
    try:
        _WRITERS[action](conn, p, rec)
        conn.commit()
    except Exception:
        conn.rollback()
        return {"ok": False, "error": "That change could not be saved. Nothing was changed."}
    db.audit(conn, actor, f"{action}.{via}", plan["title"])
    return {"ok": True, "summary": plan["title"], "areas": plan["areas"], "set_id": rec.set_id}


def _w_employee_create(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    uid = _next_id(conn, "users")
    rec.insert("users", {"id": uid, "name": p["name"], "email": p["email"], "role": p["role"], "department_id": p["department_id"], "employee_code": f"EMP{uid:03d}", "active": 1})


def _w_employee_update(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("users", int(p["employee_id"]), {k: p[k] for k in ("name", "role", "email") if k in p})


def _w_employee_move(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    eid = int(p["employee_id"])
    rec.update("users", eid, {"department_id": p["department_id"]})
    for t in _open_tasks_of(conn, eid):
        rec.update("tasks", t["id"], {"department_id": p["department_id"]})


def _w_employee_delete(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    eid = int(p["employee_id"])
    for t in _open_tasks_of(conn, eid):
        if p.get("reassign_to"):
            tgt = _employee(conn, p["reassign_to"])
            rec.update("tasks", t["id"], {"assignee_id": tgt["id"], "department_id": tgt["department_id"]})
        else:
            rec.update("tasks", t["id"], {"deleted": 1})
    rec.update("users", eid, {"active": 0})


def _w_department_create(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.insert("departments", {"id": _next_id(conn, "departments"), "name": p["name"], "active": 1})


def _w_department_rename(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("departments", p["department_id"], {"name": p["name"]})


def _w_department_delete(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    did = p["department_id"]
    if p.get("move_to"):
        for u in db.rows(conn, "SELECT id FROM users WHERE department_id = ? AND active = 1", (did,)):
            rec.update("users", u["id"], {"department_id": p["move_to"]})
            for t in _open_tasks_of(conn, u["id"]):
                rec.update("tasks", t["id"], {"department_id": p["move_to"]})
    rec.update("departments", did, {"active": 0})


def _w_leave_create(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.insert("leaves", {"user_id": int(p["employee_id"]), "from_date": p["from_date"], "to_date": p["to_date"], "type": p["type"], "reason": p["reason"], "deleted": 0})
    if p.get("reassign_to"):
        tgt = _employee(conn, p["reassign_to"])
        for t in db.rows(conn, "SELECT id FROM tasks WHERE assignee_id = ? AND deleted = 0 AND status != 'done' AND due_date BETWEEN ? AND ?", (int(p["employee_id"]), p["from_date"], p["to_date"])):
            rec.update("tasks", t["id"], {"assignee_id": tgt["id"], "department_id": tgt["department_id"]})


def _w_leave_update(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("leaves", int(p["leave_id"]), {"from_date": p["from_date"], "to_date": p["to_date"], "type": p["type"], "reason": p["reason"]})


def _w_leave_delete(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("leaves", int(p["leave_id"]), {"deleted": 1})


def _w_holiday_create(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.insert("holidays", {"date": p["date"], "name": p["name"]}, pk="date")


def _w_holiday_update(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("holidays", p["date"], {"date": p["new_date"], "name": p["name"]}, pk="date")


def _w_holiday_delete(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    before = db.rows(conn, "SELECT * FROM holidays WHERE date = ?", (p["date"],))
    conn.execute("DELETE FROM holidays WHERE date = ?", (p["date"],))
    rec._log("holidays", p["date"], "delete", before[0] if before else None, None)


def _w_weekly_off(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("settings", "weekly_off", {"value": ",".join(str(d) for d in p["days"])}, pk="key")


def _w_task_update(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    rec.update("tasks", p["task_ids"][0], {k: p[k] for k in ("title", "description", "due_date", "due_time", "frequency", "priority") if k in p})


def _w_task_reassign(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    tgt = _employee(conn, p["to_employee_id"])
    for tid in p["task_ids"]:
        rec.update("tasks", tid, {"assignee_id": tgt["id"], "department_id": tgt["department_id"]})
    conn.execute("INSERT INTO notifications(user_id, text, created_at) VALUES (?,?,?)", (tgt["id"], f"{len(p['task_ids'])} task(s) were given to you", config.now_ist().isoformat(timespec="seconds")))


def _w_task_status(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    for tid in p["task_ids"]:
        rec.update("tasks", tid, {"status": p["status"]})


def _w_task_delete(conn: sqlite3.Connection, p: dict[str, Any], rec: Recorder) -> None:
    for tid in p["task_ids"]:
        rec.update("tasks", tid, {"deleted": 1})


_WRITERS: dict[str, Callable[[sqlite3.Connection, dict[str, Any], Recorder], None]] = {
    "employee.create": _w_employee_create, "employee.update": _w_employee_update, "employee.move": _w_employee_move, "employee.delete": _w_employee_delete,
    "department.create": _w_department_create, "department.rename": _w_department_rename, "department.delete": _w_department_delete,
    "leave.create": _w_leave_create, "leave.update": _w_leave_update, "leave.delete": _w_leave_delete,
    "holiday.create": _w_holiday_create, "holiday.update": _w_holiday_update, "holiday.delete": _w_holiday_delete,
    "settings.weekly_off": _w_weekly_off,
    "task.update": _w_task_update, "task.reassign": _w_task_reassign, "task.status": _w_task_status, "task.delete": _w_task_delete,
}


def _undo(conn: sqlite3.Connection, set_id: int, plan: Plan) -> dict[str, Any]:
    rows = db.rows(conn, "SELECT * FROM changes WHERE set_id = ? AND undone = 0 ORDER BY id DESC", (set_id,))
    pk_of = {"holidays": "date", "settings": "key"}
    try:
        for r in rows:
            table, pk = r["table_name"], pk_of.get(r["table_name"], "id")
            before = json.loads(r["before"]) if r["before"] else None
            if r["op"] == "insert":
                conn.execute(f"DELETE FROM {table} WHERE {pk} = ?", (r["row_id"],))
            elif r["op"] == "delete" and before:
                conn.execute(f"INSERT INTO {table}({','.join(before)}) VALUES ({','.join('?' for _ in before)})", tuple(before.values()))
            elif r["op"] == "update" and before:
                after = json.loads(r["after"]) if r["after"] else {}
                row_key = after.get(pk, r["row_id"])
                sets = ",".join(f"{k} = ?" for k in before)
                conn.execute(f"UPDATE {table} SET {sets} WHERE {pk} = ?", (*before.values(), row_key))
        conn.execute("UPDATE changes SET undone = 1 WHERE set_id = ?", (set_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        return {"ok": False, "error": "The change could not be undone. Nothing was changed."}
    summary = rows[0]["summary"] if rows else ""
    db.audit(conn, "Satyendra Admin", "undo", summary)
    return {"ok": True, "summary": f"Undone: {summary}", "areas": plan["areas"], "set_id": set_id}


def history(conn: sqlite3.Connection, limit: int = 10) -> list[dict[str, Any]]:
    return db.rows(conn, "SELECT set_id, MIN(ts) AS ts, summary, actor, via, MAX(undone) AS undone FROM changes GROUP BY set_id ORDER BY set_id DESC LIMIT ?", (limit,))
