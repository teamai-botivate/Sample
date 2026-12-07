"""The agent's tools. Plain functions on the database: the AI model never touches the database, it can only call these, and they
validate everything (the model is not trusted: ids are checked, dates are checked, a blocked day stays blocked).

Same rules as the production "Delegate by voice": people are matched by CODE (not by the model), a department word is not a name,
a bare first name that fits two people stays ambiguous, past dates / weekly off / holidays / leave block the assignment.
"""
from __future__ import annotations

import difflib
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import config, db

FREQUENCIES = ("one_time", "daily", "weekly", "monthly")
PAGES = ("assign", "tasks", "employees", "departments", "leaves", "calendar")

_STOP = {
    "ko", "ka", "ki", "ke", "to", "the", "for", "assign", "task", "give", "do", "se", "wala", "wale", "wali", "ji", "sir", "madam",
    "mr", "mrs", "ms", "a", "an", "and", "aur", "bolo", "kar", "karo", "dena", "de",
}


_DEV_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh",
             "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "f", "ब": "b", "भ": "bh", "म": "m", "य": "y",
             "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ड़": "r", "ढ़": "rh", "ळ": "l"}
_DEV_VOW = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऋ": "ri"}
_DEV_MATRA = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ृ": "ri"}


def translit(text: str) -> str:
    """Devanagari -> Latin letters, roughly as it sounds (the speech-to-text often writes Hindi names in Devanagari)."""
    if not re.search(r"[\u0900-\u097F]", text or ""):
        return text
    out: list[str] = []
    chars = list(text.replace("क्ष", "क\u094dष").replace("ज्ञ", "ग\u094dय"))
    i = 0
    while i < len(chars):
        ch = chars[i]
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if nxt == "\u093c" and ch + nxt in _DEV_CONS:  # nukta forms
            ch, i = ch + nxt, i + 1
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if ch in _DEV_CONS:
            out.append(_DEV_CONS[ch])
            if nxt in _DEV_MATRA or nxt == "\u094d":
                pass  # a vowel sign or a virama follows: no inherent 'a'
            elif nxt and "\u0900" <= nxt <= "\u097F" and nxt not in "ंँः":
                out.append("a")  # inside a word
            elif nxt in ("ं", "ँ", "ः"):
                out.append("a")
        elif ch in _DEV_VOW:
            out.append(_DEV_VOW[ch])
        elif ch in _DEV_MATRA:
            out.append(_DEV_MATRA[ch])
        elif ch in ("ं", "ँ"):
            out.append("n")
        elif ch == "ः":
            out.append("h")
        elif ch in ("\u094d", "\u093c"):
            pass
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _fold(word: str) -> str:
    """Spelling variants that sound the same ('Suneel'/'Sunil', 'Roshan'/'Roshn'): compared after this."""
    w = word.lower()
    for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("ph", "f"), ("w", "v"), ("z", "j"), ("kh", "k"), ("th", "t"), ("dh", "d"), ("bh", "b"), ("gh", "g"), ("sh", "s"), ("ch", "c"), ("y", "i")):
        w = w.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", w)


def _norm(text: str) -> list[str]:
    return [t for t in re.sub(r"[^\w\s]", " ", translit(text or "").lower()).split() if t]


def _word_score(q: str, name_word: str, floor: float = 0.8) -> float:
    if q == name_word:
        return 1.0
    fq, fn = _fold(q), _fold(name_word)
    if fq == fn:
        return 0.97
    if len(q) >= 3 and (name_word.startswith(q) or (len(fq) >= 3 and fn.startswith(fq))):
        return 0.9
    ratio = max(difflib.SequenceMatcher(None, q, name_word).ratio(), difflib.SequenceMatcher(None, fq, fn).ratio())
    if fq[:1] != fn[:1] and ratio < 0.9:  # a different first letter is a different name (Anjali is not Sanjay)
        return 0.0
    return ratio if ratio >= floor else 0.0


def find_employee(conn: sqlite3.Connection, query: str) -> dict[str, Any]:
    """Who does the user mean? status: resolved / ambiguous / not_found (+ the candidates)."""
    q_tokens = [t for t in _norm(query) if t not in _STOP]
    scored: list[tuple[float, dict[str, Any]]] = []
    for p in db.people(conn):
        name_words = _norm(p["name"])
        dept_words = _norm(p["department"])
        # a spoken word that is a department word of the person (and not one of their name words) is not a name: "Roshan Accounts"
        qt = [t for t in q_tokens if not (t in dept_words and t not in name_words)]
        if not qt:
            continue
        parts = []
        for t in qt:
            best = max((_word_score(t, w) for w in name_words), default=0.0)
            if best == 0.0:
                parts = []
                break
            parts.append(best)
        if parts:
            scored.append((sum(parts) / len(parts), p))
    close = False
    if not scored and q_tokens:
        # nothing fits every word (speech-to-text often garbles one word): offer the people who fit SOME word, never auto-pick
        close = True
        for p in db.people(conn):
            name_words = _norm(p["name"])
            best = [max((_word_score(t, w, 0.65) for w in name_words), default=0.0) for t in q_tokens]
            hit = [b for b in best if b > 0]
            if hit:
                scored.append((sum(hit) / len(q_tokens) * 0.7, p))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    matches = [
        {"id": p["id"], "name": p["name"], "department": p["department"], "code": p["code"], "score": round(s, 2)}
        for s, p in scored[:5]
    ]
    if not matches:
        return {"status": "not_found", "query": query, "matches": []}
    if close and len(q_tokens) >= 2:
        # speech-to-text garbled one word ("Ashok Naidu" for "Ashok Nair"): when exactly ONE person has one word exactly right and the
        # other word nearly right, that is the person; anyone who only fits one word is not offered as an equal
        near = []
        for p in db.people(conn):
            nw = _norm(p["name"])
            best = [max((_word_score(t, w, 0.6) for w in nw), default=0.0) for t in q_tokens]
            if all(b > 0 for b in best) and max(best) >= 0.97:
                near.append(p)
        if len(near) == 1:
            p = near[0]
            return {"status": "resolved", "query": query, "matches": [{"id": p["id"], "name": p["name"], "department": p["department"], "code": p["code"], "score": 0.9}]}
    if close:
        return {"status": "ambiguous", "query": query, "matches": matches, "note": "no exact match; these are the closest names, ask the user which one"}
    if len(matches) == 1:
        return {"status": "resolved", "query": query, "matches": matches}
    # two or more fit: only a clearly better match (a full name) is taken, a first name alone stays ambiguous
    if matches[0]["score"] >= 0.99 and matches[1]["score"] < 0.99 and len(q_tokens) >= 2:
        return {"status": "resolved", "query": query, "matches": matches[:1]}
    return {"status": "ambiguous", "query": query, "matches": matches}


def _is_date(value: Any) -> bool:
    try:
        datetime.strptime(str(value), "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def _is_time(value: Any) -> bool:
    return bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(value or "")))


def day_label(date: str) -> str:
    d = datetime.strptime(date, "%Y-%m-%d")
    return d.strftime("%a, %d %b")


def weekly_off(conn: sqlite3.Connection) -> list[int]:
    """The weekly off days (Monday = 0), a setting that can be changed (default Sunday)."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'weekly_off'").fetchone()
    days = [int(x) for x in (row["value"] if row else "6").split(",") if x.strip().isdigit()]
    return days or [6]


def blocking_reason(conn: sqlite3.Connection, user_id: int, date: str) -> str | None:
    today = config.today_ist()
    if date < today:
        return "That date is in the past."
    d = datetime.strptime(date, "%Y-%m-%d")
    if d.weekday() in weekly_off(conn):
        return f"{day_label(date)} is the weekly off ({d.strftime('%A')})."
    h = conn.execute("SELECT name FROM holidays WHERE date = ?", (date,)).fetchone()
    if h:
        return f"{day_label(date)} is a company holiday ({h['name']})."
    leave = conn.execute("SELECT reason FROM leaves WHERE user_id = ? AND deleted = 0 AND ? BETWEEN from_date AND to_date", (user_id, date)).fetchone()
    if leave:
        who = conn.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
        return f"{who['name'] if who else 'The employee'} is on leave on {day_label(date)}."
    return None


def next_free_date(conn: sqlite3.Connection, user_id: int, start: str) -> str | None:
    d = datetime.strptime(start, "%Y-%m-%d")
    for i in range(1, 31):
        cand = (d + timedelta(days=i)).strftime("%Y-%m-%d")
        if blocking_reason(conn, user_id, cand) is None:
            return cand
    return None


def check_availability(conn: sqlite3.Connection, employee_id: int, date: str) -> dict[str, Any]:
    if not _is_date(date):
        return {"ok": False, "error": "date must look like 2026-12-14"}
    user = conn.execute("SELECT id, name FROM users WHERE id = ? AND active = 1", (employee_id,)).fetchone()
    if not user:
        return {"ok": False, "error": "unknown employee_id"}
    reason = blocking_reason(conn, employee_id, date)
    load = conn.execute(
        "SELECT COUNT(*) AS n FROM tasks WHERE assignee_id = ? AND due_date = ? AND deleted = 0 AND status != 'done'", (employee_id, date)
    ).fetchone()["n"]
    out: dict[str, Any] = {"ok": True, "employee": user["name"], "date": date, "available": reason is None, "tasks_that_day": load}
    if reason:
        out["blocked_because"] = reason
        nxt = next_free_date(conn, employee_id, date)
        if nxt:
            out["next_free_date"] = nxt
            out["next_free_label"] = day_label(nxt)
    return out


def list_tasks(conn: sqlite3.Connection, employee_id: int | None = None, status: str | None = None) -> dict[str, Any]:
    if status not in (None, "pending", "overdue", "done"):
        return {"ok": False, "error": "status must be pending, overdue or done"}
    items = db.tasks(conn, assignee_id=employee_id, status=status, limit=15)
    return {
        "ok": True,
        "count": len(items),
        "tasks": [
            {"code": t["code"], "title": t["title"], "assignee": t["assignee"], "due": t["due_date"], "status": t["status"]}
            for t in items
        ],
    }


def validate_task(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
    """Checks a proposed task. Returns {ok, draft, missing, conflicts, warnings}. Nothing is written."""
    title = str(args.get("title") or "").strip()[:200]
    desc = str(args.get("description") or "").strip()[:500]
    freq = str(args.get("frequency") or "one_time").lower()
    time = str(args.get("due_time") or "09:00")
    date = args.get("due_date")
    missing: list[str] = []
    user = None
    try:
        user = conn.execute(
            "SELECT u.id, u.name, u.department_id, d.name AS department FROM users u JOIN departments d ON d.id = u.department_id WHERE u.id = ? AND u.active = 1",
            (int(args.get("employee_id")),),
        ).fetchone()
    except (TypeError, ValueError):
        user = None
    if not title:
        missing.append("title")
    if not user:
        missing.append("employee")
    if not _is_date(date):
        missing.append("due_date")
    if not desc:
        desc = title  # a description is not asked for in this demo: the title stands in for it
    if freq not in FREQUENCIES:
        freq = "one_time"
    if not _is_time(time):
        time = "09:00"
    conflicts: list[str] = []
    warnings: list[str] = []
    if user and _is_date(date):
        reason = blocking_reason(conn, user["id"], str(date))
        if reason:
            conflicts.append(reason)
        dup = conn.execute(
            "SELECT code FROM tasks WHERE assignee_id = ? AND lower(title) = lower(?) AND deleted = 0 AND status != 'done'", (user["id"], title)
        ).fetchone()
        if dup:
            warnings.append(f"{user['name']} already has an open task with the same title ({dup['code']}).")
    draft = None
    if user and title and _is_date(date):
        draft = {
            "title": title,
            "description": desc,
            "employee_id": user["id"],
            "employee": user["name"],
            "department_id": user["department_id"],
            "department": user["department"],
            "due_date": str(date),
            "due_label": day_label(str(date)),
            "due_time": time,
            "frequency": freq,
        }
    return {"ok": not missing and not conflicts, "draft": draft, "missing": missing, "conflicts": conflicts, "warnings": warnings}


def create_task(conn: sqlite3.Connection, draft: dict[str, Any], via: str, actor: str = "Satyendra Admin") -> dict[str, Any]:
    """Creates the task (only called after the user confirmed). The draft is validated again; the answer is read back from the database."""
    check = validate_task(conn, draft)
    if not check["ok"] or not check["draft"]:
        return {"ok": False, "error": "; ".join(check["conflicts"] or [f"missing: {', '.join(check['missing'])}"])}
    d = check["draft"]
    cur = conn.execute(
        "INSERT INTO tasks(title, description, assignee_id, department_id, given_by_id, due_date, due_time, frequency, status, created_at, created_via)"
        " VALUES (?,?,?,?,?,?,?,?, 'pending', ?, ?)",
        (d["title"], d["description"], d["employee_id"], d["department_id"], db.CURRENT_USER_ID, d["due_date"], d["due_time"], d["frequency"],
         config.now_ist().isoformat(timespec="seconds"), via),
    )
    task_id = cur.lastrowid
    conn.execute("UPDATE tasks SET code = ? WHERE id = ?", (f"T-{task_id:04d}", task_id))
    conn.execute(
        "INSERT INTO notifications(user_id, text, created_at) VALUES (?,?,?)",
        (d["employee_id"], f"New task: {d['title']} (due {d['due_label']})", config.now_ist().isoformat(timespec="seconds")),
    )
    conn.commit()
    db.audit(conn, actor, f"task.create.{via}", f"{d['title']} -> {d['employee']} due {d['due_date']}")
    row = db.rows(conn, "SELECT t.code, t.title, t.due_date, t.due_time, t.frequency, t.status, u.name AS assignee, dpt.name AS department "
                        "FROM tasks t JOIN users u ON u.id = t.assignee_id JOIN departments dpt ON dpt.id = t.department_id WHERE t.id = ?", (task_id,))
    notified = conn.execute("SELECT COUNT(*) AS n FROM notifications WHERE user_id = ?", (d["employee_id"],)).fetchone()["n"] > 0
    return {"ok": True, "task": row[0] if row else None, "notified": notified}


def match_department(conn: sqlite3.Connection, text: str) -> dict[str, Any] | None:
    words = [w for w in _norm(text) if w not in _STOP and w not in ("department", "dept", "vibhag", "me", "mein", "ka", "ke", "ki", "kaun", "kon")]
    best, best_score = None, 0.0
    for d in db.departments(conn):
        dw = _norm(d["name"])
        for w in words:
            s = max((_word_score(w, x, 0.7) for x in dw), default=0.0)
            if s > best_score:
                best, best_score = d, s
    return best if best_score >= 0.7 else None


def _employee_rows(conn: sqlite3.Connection, department_id: int | None = None) -> list[dict[str, Any]]:
    today = config.today_ist()
    out = []
    for p in db.people(conn):
        if department_id and p["department_id"] != department_id:
            continue
        leave = conn.execute("SELECT reason, to_date FROM leaves WHERE user_id = ? AND deleted = 0 AND ? BETWEEN from_date AND to_date", (p["id"], today)).fetchone()
        open_n = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE assignee_id = ? AND deleted = 0 AND status != 'done'", (p["id"],)).fetchone()["n"]
        out.append({"id": p["id"], "name": p["name"], "department": p["department"], "department_id": p["department_id"], "role": p["role"],
                    "code": p["code"], "open_tasks": open_n, "on_leave_today": bool(leave)})
    return out


def list_employees(conn: sqlite3.Connection, department: str | None = None, department_id: int | None = None) -> dict[str, Any]:
    """Who works in a department (or everybody). The agent calls this instead of guessing."""
    dept = None
    if department_id:
        dept = next((d for d in db.departments(conn) if d["id"] == department_id), None)
    elif department:
        dept = match_department(conn, department)
    if (department or department_id) and not dept:
        return {"ok": False, "error": f"No department like '{department}'. Departments: {', '.join(d['name'] for d in db.departments(conn))}."}
    people = _employee_rows(conn, dept["id"] if dept else None)
    return {"ok": True, "department": dept["name"] if dept else "All", "department_id": dept["id"] if dept else None, "count": len(people), "employees": people}


def employee_details(conn: sqlite3.Connection, employee_id: int) -> dict[str, Any]:
    rows = [r for r in _employee_rows(conn) if r["id"] == employee_id]
    if not rows:
        return {"ok": False, "error": "unknown employee_id"}
    u = conn.execute("SELECT email FROM users WHERE id = ?", (employee_id,)).fetchone()
    leaves = db.rows(conn, "SELECT id, from_date, to_date, type, reason FROM leaves WHERE user_id = ? AND deleted = 0 AND to_date >= ? ORDER BY from_date", (employee_id, config.today_ist()))
    open_tasks = db.tasks(conn, assignee_id=employee_id, limit=200)
    mine = [x for x in open_tasks if x["status"] != "done"]
    return {"ok": True, **rows[0], "email": u["email"] if u else "", "upcoming_leaves": leaves,
            "tasks_total": len(open_tasks), "tasks_open": len(mine), "tasks_overdue": len([x for x in mine if x["status"] == "overdue"]),
            "open_tasks": [{"code": x["code"], "title": x["title"], "due": x["due_date"], "status": x["status"]} for x in mine[:8]]}


def list_leaves(conn: sqlite3.Connection, employee_id: int | None = None, date: str | None = None, upcoming: bool = True) -> dict[str, Any]:
    """Leaves, newest first. date = who is on leave on that day. upcoming = only leaves that have not ended."""
    sql = "SELECT l.id, l.user_id AS employee_id, u.name AS employee, d.name AS department, l.from_date, l.to_date, l.type, l.reason FROM leaves l JOIN users u ON u.id = l.user_id JOIN departments d ON d.id = u.department_id WHERE l.deleted = 0 AND u.active = 1"
    args: list[Any] = []
    if employee_id:
        sql += " AND l.user_id = ?"; args.append(employee_id)
    if date and _is_date(date):
        sql += " AND ? BETWEEN l.from_date AND l.to_date"; args.append(date)
    elif upcoming:
        sql += " AND l.to_date >= ?"; args.append(config.today_ist())
    sql += " ORDER BY l.from_date LIMIT 60"
    items = db.rows(conn, sql, tuple(args))
    return {"ok": True, "count": len(items), "leaves": items}


def list_holidays(conn: sqlite3.Connection) -> dict[str, Any]:
    items = db.rows(conn, "SELECT date, name FROM holidays ORDER BY date")
    return {"ok": True, "count": len(items), "holidays": items, "weekly_off": [d.title() for d in (["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][i] for i in weekly_off(conn))]}


def task_summary(conn: sqlite3.Connection, department: str | None = None) -> dict[str, Any]:
    """Counts of tasks by status (and by department when no department is given)."""
    dept = match_department(conn, department) if department else None
    if department and not dept:
        return {"ok": False, "error": f"No department like '{department}'."}
    where, args = ("AND t.department_id = ?", (dept["id"],)) if dept else ("", ())
    by_status = db.rows(conn, f"SELECT t.status, COUNT(*) AS n FROM tasks t WHERE t.deleted = 0 {where} GROUP BY t.status", args)
    out: dict[str, Any] = {"ok": True, "department": dept["name"] if dept else "All", "by_status": {r["status"]: r["n"] for r in by_status}, "total": sum(r["n"] for r in by_status)}
    if not dept:
        out["by_department"] = db.rows(conn, "SELECT d.name AS department, COUNT(*) AS tasks, SUM(CASE WHEN t.status != 'done' THEN 1 ELSE 0 END) AS open FROM tasks t JOIN departments d ON d.id = t.department_id WHERE t.deleted = 0 GROUP BY d.name ORDER BY open DESC")
    busiest = db.rows(conn, f"SELECT u.name, COUNT(*) AS open FROM tasks t JOIN users u ON u.id = t.assignee_id WHERE t.deleted = 0 AND t.status != 'done' {where} GROUP BY u.id ORDER BY open DESC LIMIT 3", args)
    out["busiest"] = busiest
    return out
