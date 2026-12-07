"""SQLite database (standard library only, so it runs the same on a laptop and on Render) and the dummy data.

On Render's free plan the disk is temporary: the database is created and filled with dummy data every time the service starts,
which is exactly what a demo needs. Dates in the dummy data are relative to today (IST), so the demo always has upcoming
holidays and a leave to run into.
"""
from __future__ import annotations

import os
import random
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS departments (id INTEGER PRIMARY KEY, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, role TEXT NOT NULL,
  department_id INTEGER NOT NULL REFERENCES departments(id), employee_code TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS holidays (date TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leaves (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  from_date TEXT NOT NULL, to_date TEXT NOT NULL, reason TEXT, type TEXT NOT NULL DEFAULT 'casual', deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  assignee_id INTEGER NOT NULL REFERENCES users(id), department_id INTEGER NOT NULL REFERENCES departments(id),
  given_by_id INTEGER NOT NULL REFERENCES users(id), due_date TEXT NOT NULL, due_time TEXT NOT NULL DEFAULT '09:00',
  frequency TEXT NOT NULL DEFAULT 'one_time', status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL, created_via TEXT NOT NULL DEFAULT 'manual', priority TEXT NOT NULL DEFAULT 'normal', deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, note TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, set_id INTEGER NOT NULL, ts TEXT NOT NULL, actor TEXT NOT NULL, via TEXT NOT NULL, action TEXT NOT NULL,
  summary TEXT NOT NULL, table_name TEXT NOT NULL, row_id TEXT NOT NULL, op TEXT NOT NULL, before TEXT, after TEXT, undone INTEGER NOT NULL DEFAULT 0
);
"""

# The person using the demo (the one who gives tasks)
CURRENT_USER_ID = 1

DEPARTMENTS = ["Management", "Accounts", "Store", "Sales", "HR", "Operations", "Purchase", "IT", "Logistics"]

# id, name, role, department
USERS = [
    (1, "Satyendra Admin", "ADMIN", "Management"),
    (2, "Roshan Kumar", "EMPLOYEE", "Accounts"),
    (3, "Roshan Jain", "EMPLOYEE", "Store"),
    (4, "Priya Sharma", "EMPLOYEE", "Sales"),
    (5, "Priya Nair", "EMPLOYEE", "HR"),
    (6, "Amit Verma", "EMPLOYEE", "Accounts"),
    (7, "Neha Singh", "EMPLOYEE", "Operations"),
    (8, "Megha Singh", "EMPLOYEE", "Sales"),
    (9, "Harshit Sharma", "MANAGER", "Operations"),
    (10, "Sunil Patel", "EMPLOYEE", "Store"),
    (11, "Kavita Rao", "EMPLOYEE", "HR"),
    (12, "Rahul Mehta", "EMPLOYEE", "Accounts"),
    (13, "Sunil Kumar", "EMPLOYEE", "Logistics"),
    (14, "Anjali Gupta", "EMPLOYEE", "HR"),
    (15, "Vikram Singh", "MANAGER", "Sales"),
    (16, "Pooja Yadav", "EMPLOYEE", "Accounts"),
    (17, "Manoj Tiwari", "EMPLOYEE", "Store"),
    (18, "Deepak Joshi", "EMPLOYEE", "Purchase"),
    (19, "Sneha Kapoor", "EMPLOYEE", "Sales"),
    (20, "Arjun Reddy", "EMPLOYEE", "IT"),
    (21, "Ritu Agarwal", "EMPLOYEE", "Accounts"),
    (22, "Sanjay Gupta", "MANAGER", "Operations"),
    (23, "Nisha Verma", "EMPLOYEE", "HR"),
    (24, "Karan Malhotra", "EMPLOYEE", "Sales"),
    (25, "Aman Khan", "EMPLOYEE", "Logistics"),
    (26, "Pallavi Desai", "EMPLOYEE", "IT"),
    (27, "Rohit Sharma", "EMPLOYEE", "Operations"),
    (28, "Divya Iyer", "EMPLOYEE", "Purchase"),
    (29, "Mohit Bansal", "EMPLOYEE", "Store"),
    (30, "Swati Mishra", "EMPLOYEE", "Accounts"),
    (31, "Yogesh Patil", "EMPLOYEE", "Logistics"),
    (32, "Farhan Ali", "EMPLOYEE", "Sales"),
    (33, "Isha Saxena", "EMPLOYEE", "HR"),
    (34, "Gaurav Chauhan", "EMPLOYEE", "Operations"),
    (35, "Tanvi Shah", "EMPLOYEE", "Purchase"),
    (36, "Ashok Nair", "EMPLOYEE", "Store"),
    (37, "Simran Kaur", "EMPLOYEE", "Sales"),
    (38, "Lokesh Pandey", "EMPLOYEE", "IT"),
    (39, "Meena Kumari", "EMPLOYEE", "Accounts"),
    (40, "Vijay Rawat", "EMPLOYEE", "Logistics"),
]

TASK_POOL = [
    ("Update daily MIS report", "Fill yesterday's numbers", "daily"), ("Follow up on pending payments", "Call and note the promise date", "weekly"),
    ("Check vendor invoices", "Match with purchase orders", "weekly"), ("Prepare dispatch plan", "Routes and vehicles for the week", "weekly"),
    ("Backup the server data", "Verify the restore once", "weekly"), ("Collect attendance regularisation forms", "From all teams", "monthly"),
    ("Update customer database", "Remove duplicates", "one_time"), ("Verify stock against the system", "Spot check 25 items", "weekly"),
    ("Prepare monthly sales summary", "Region-wise", "monthly"), ("Renew the software licences", "List the expiring ones", "one_time"),
    ("Negotiate rates with the top 3 suppliers", "Target 5% reduction", "one_time"), ("Audit the petty cash register", "Match vouchers", "monthly"),
    ("Schedule interviews for open positions", "Coordinate with managers", "one_time"), ("Clear the courier backlog", "Pending parcels", "one_time"),
    ("Send payment reminders", "Overdue by more than 15 days", "weekly"), ("Check the CCTV and access logs", "Report anything unusual", "weekly"),
]


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or config.DB_PATH()
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _d(today: str, days: int) -> str:
    return (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")


def seed(conn: sqlite3.Connection, today: str | None = None) -> None:
    """Drops everything and fills the dummy data again (also used by the reset button)."""
    today = today or config.today_ist()
    conn.executescript(
        "DROP TABLE IF EXISTS changes; DROP TABLE IF EXISTS settings; DROP TABLE IF EXISTS audit; DROP TABLE IF EXISTS notifications; DROP TABLE IF EXISTS tasks; "
        "DROP TABLE IF EXISTS leaves; DROP TABLE IF EXISTS holidays; DROP TABLE IF EXISTS users; DROP TABLE IF EXISTS departments;"
    )
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO settings(key, value) VALUES ('weekly_off', '6')")  # Sunday
    dept_id = {}
    for i, name in enumerate(DEPARTMENTS, start=1):
        conn.execute("INSERT INTO departments(id, name) VALUES (?, ?)", (i, name))
        dept_id[name] = i
    for uid, name, role, dept in USERS:
        email = name.lower().replace(" ", ".") + "@example.com"
        conn.execute(
            "INSERT INTO users(id, name, email, role, department_id, employee_code) VALUES (?,?,?,?,?,?)",
            (uid, name, email, role, dept_id[dept], f"EMP{uid:03d}"),
        )
    # one holiday in 3 days, one in 10 days; every Sunday is the weekly off (see tools.WEEKLY_OFF)
    conn.execute("INSERT INTO holidays(date, name) VALUES (?, ?)", (_d(today, 3), "Company Foundation Day"))
    conn.execute("INSERT INTO holidays(date, name) VALUES (?, ?)", (_d(today, 10), "Festival Holiday"))
    # Roshan Kumar is on leave the day after tomorrow and the day after; Neha Singh tomorrow
    conn.execute("INSERT INTO leaves(user_id, from_date, to_date, reason) VALUES (2, ?, ?, 'Family function')", (_d(today, 2), _d(today, 3)))
    conn.execute("INSERT INTO leaves(user_id, from_date, to_date, reason) VALUES (7, ?, ?, 'Medical')", (_d(today, 1), _d(today, 1)))
    conn.execute("INSERT INTO leaves(user_id, from_date, to_date, reason) VALUES (15, ?, ?, 'Personal')", (_d(today, 4), _d(today, 5)))
    conn.execute("INSERT INTO leaves(user_id, from_date, to_date, reason) VALUES (20, ?, ?, 'Medical')", (_d(today, 1), _d(today, 2)))
    stamp = f"{today}T09:00:00"
    sample = [
        ("Prepare GST return for last month", "Collect purchase and sales registers", 2, 2, -2, "pending", "monthly"),
        ("Update stock register", "Physical count of the main store", 3, 3, 1, "pending", "weekly"),
        ("Follow up with overdue customers", "Call the top 10 overdue accounts", 4, 4, -1, "overdue", "one_time"),
        ("Send salary slips", "Upload and email the slips", 5, 5, 4, "pending", "monthly"),
        ("Reconcile bank statement", "HDFC current account", 6, 2, 0, "pending", "weekly"),
        ("Daily dispatch report", "Dispatches of the day", 7, 6, 0, "pending", "daily"),
        ("Prepare quotation for new lead", "Two products, bulk pricing", 8, 4, 2, "pending", "one_time"),
        ("Review pending purchase orders", "Approve or reject", 9, 6, 5, "pending", "one_time"),
        ("Cycle count of fast-moving items", "Top 20 items", 10, 3, -3, "overdue", "weekly"),
        ("Update employee attendance sheet", "Fix the missing punches", 11, 5, 1, "pending", "weekly"),
        ("File TDS challan", "Payment and challan upload", 12, 2, 3, "pending", "monthly"),
        ("Collect GST challans from branches", "From every branch office", 2, 2, -5, "done", "one_time"),
    ]
    rnd = random.Random(7)  # fixed seed: the same dummy data every time
    for uid in range(2, 41):
        for _ in range(rnd.choice((1, 2, 2))):
            title, desc, freq = rnd.choice(TASK_POOL)
            off = rnd.randint(-6, 12)
            status = "done" if off < -3 and rnd.random() < 0.5 else ("overdue" if off < 0 else "pending")
            sample.append((title, desc, uid, 0, off, status, freq))
    dept_of_user = {uid: dept_id[dept] for uid, _, _, dept in USERS}
    for n, (title, desc, assignee, _unused, off, status, freq) in enumerate(sample, start=1):
        conn.execute(
            "INSERT INTO tasks(code, title, description, assignee_id, department_id, given_by_id, due_date, due_time, frequency, status, created_at, created_via)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'seed')",
            (f"T-{n:04d}", title, desc, assignee, dept_of_user[assignee], CURRENT_USER_ID, _d(today, off), "09:00", freq, status, stamp),
        )
    conn.commit()


def init(conn: sqlite3.Connection) -> None:
    """Creates and fills the database when it is empty (first start / a fresh Render disk)."""
    try:
        stale = "active" not in [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]  # a database from an older version of the demo
    except sqlite3.Error:
        stale = True
    if stale:
        seed(conn)
        return
    conn.executescript(SCHEMA)
    has = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if not has:
        seed(conn)


def rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def people(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows(
        conn,
        "SELECT u.id, u.name, u.role, u.employee_code AS code, u.department_id, d.name AS department "
        "FROM users u JOIN departments d ON d.id = u.department_id WHERE u.active = 1 ORDER BY u.name",
    )


def departments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows(conn, "SELECT id, name FROM departments WHERE active = 1 ORDER BY name")


def tasks(conn: sqlite3.Connection, assignee_id: int | None = None, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    sql = (
        "SELECT t.id, t.code, t.title, t.description, t.due_date, t.due_time, t.frequency, t.status, t.created_via, t.created_at, "
        "t.priority, t.assignee_id, u.name AS assignee, d.name AS department, g.name AS given_by "
        "FROM tasks t JOIN users u ON u.id = t.assignee_id JOIN departments d ON d.id = t.department_id "
        "JOIN users g ON g.id = t.given_by_id WHERE t.deleted = 0"
    )
    args: list[Any] = []
    if assignee_id:
        sql += " AND t.assignee_id = ?"
        args.append(assignee_id)
    if status:
        sql += " AND t.status = ?"
        args.append(status)
    sql += " ORDER BY t.id DESC LIMIT ?"
    args.append(limit)
    return rows(conn, sql, tuple(args))


def audit(conn: sqlite3.Connection, actor: str, action: str, detail: str) -> None:
    conn.execute("INSERT INTO audit(ts, actor, action, detail) VALUES (?,?,?,?)", (config.now_ist().isoformat(timespec="seconds"), actor, action, detail[:500]))
    conn.commit()
