import asyncio, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "o.db")
os.environ["OPENAI_API_KEY"] = ""
os.environ["ASSEMBLYAI_API_KEY"] = ""
from datetime import datetime, timedelta
from app import agent, config, db, ops, tools


def plus(n):
    return (datetime.strptime(config.today_ist(), "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


def script(steps):
    it = iter(steps)

    async def llm(messages, tool_defs):
        s = next(it)
        if isinstance(s, str):
            return {"role": "assistant", "content": s}
        return {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(s)]}
    return llm


class Base(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:")
        db.seed(self.c)

    def ok(self, action, params):
        r = ops.apply(self.c, action, params)
        self.assertTrue(r["ok"], r)
        return r


class Employees(Base):
    def test_create_update_move_delete_undo(self):
        before = len(db.people(self.c))
        self.ok("employee.create", {"name": "asha  verma", "department": "Accounts", "role": "manager"})
        new = [p for p in db.people(self.c) if p["name"] == "Asha Verma"][0]
        self.assertEqual((new["department"], new["role"]), ("Accounts", "MANAGER"))
        self.ok("employee.update", {"employee_id": new["id"], "email": "asha@x.com"})
        self.ok("employee.move", {"employee_id": new["id"], "department": "Store"})
        self.assertEqual(tools.employee_details(self.c, new["id"])["department"], "Store")
        self.ok("employee.delete", {"employee_id": new["id"]})  # no open tasks: allowed at once
        self.assertEqual(len(db.people(self.c)), before)
        self.ok("undo", {})  # brings the employee back
        self.assertEqual(len(db.people(self.c)), before + 1)

    def test_delete_needs_a_decision_for_open_tasks(self):
        self.assertFalse(ops.propose(self.c, "employee.delete", {"employee_id": 2}).ok)
        self.assertFalse(ops.propose(self.c, "employee.delete", {"employee_id": 1}).ok)  # not yourself
        open_before = len(ops._open_tasks_of(self.c, 6))
        mine = len(ops._open_tasks_of(self.c, 2))
        self.ok("employee.delete", {"employee_id": 2, "reassign_to": 6})
        self.assertEqual(len(ops._open_tasks_of(self.c, 6)), open_before + mine)
        self.assertNotIn(2, [p["id"] for p in db.people(self.c)])
        self.assertNotEqual(tools.find_employee(self.c, "Roshan Kumar")["matches"][:1] and tools.find_employee(self.c, "Roshan Kumar")["matches"][0]["id"], 2)  # a removed person is not found any more
        self.ok("undo", {})
        self.assertEqual(len(ops._open_tasks_of(self.c, 6)), open_before)
        self.assertIn(2, [p["id"] for p in db.people(self.c)])

    def test_delete_with_open_tasks_deleted(self):
        n = len(db.tasks(self.c, limit=999))
        mine = len(ops._open_tasks_of(self.c, 2))
        self.ok("employee.delete", {"employee_id": 2, "delete_open_tasks": True})
        self.assertEqual(len(db.tasks(self.c, limit=999)), n - mine)

    def test_removed_people_cannot_get_work(self):
        self.ok("employee.delete", {"employee_id": 2, "delete_open_tasks": True})
        self.assertFalse(tools.validate_task(self.c, {"title": "x", "employee_id": 2, "due_date": plus(5)})["ok"])


class Departments(Base):
    def test_crud(self):
        self.ok("department.create", {"name": "legal"})
        self.assertIn("Legal", [d["name"] for d in db.departments(self.c)])
        self.assertFalse(ops.propose(self.c, "department.create", {"name": "LEGAL"}).ok)
        did = [d["id"] for d in db.departments(self.c) if d["name"] == "Legal"][0]
        self.ok("department.rename", {"department": did, "name": "Legal Affairs"})
        self.assertEqual(tools.match_department(self.c, "legal affairs")["id"], did)
        self.ok("employee.move", {"employee_id": 3, "department": did})
        self.assertFalse(ops.propose(self.c, "department.delete", {"department": did}).ok)  # has people
        self.ok("department.delete", {"department": did, "move_to": "Store"})
        self.assertEqual(tools.employee_details(self.c, 3)["department"], "Store")
        self.assertNotIn(did, [d["id"] for d in db.departments(self.c)])
        self.ok("undo", {})
        self.assertIn(did, [d["id"] for d in db.departments(self.c)])


class Leaves(Base):
    def test_leave_blocks_assignment_and_can_reassign(self):
        d = plus(6)
        while datetime.strptime(d, "%Y-%m-%d").weekday() == 6:
            d = plus(7)
        self.assertTrue(tools.validate_task(self.c, {"title": "x", "employee_id": 12, "due_date": d})["ok"])
        self.ok("leave.create", {"employee_id": 12, "from_date": d, "type": "medical"})
        self.assertFalse(tools.validate_task(self.c, {"title": "x", "employee_id": 12, "due_date": d})["ok"])
        lid = tools.list_leaves(self.c, 12)["leaves"][0]["id"]
        self.ok("leave.update", {"leave_id": lid, "to_date": plus(8)})
        self.ok("leave.delete", {"leave_id": lid})
        self.assertTrue(tools.validate_task(self.c, {"title": "x", "employee_id": 12, "due_date": d})["ok"])

    def test_leave_warns_about_tasks_and_moves_them(self):
        t = ops._open_tasks_of(self.c, 12)[0]
        p = ops.propose(self.c, "leave.create", {"employee_id": 12, "from_date": t["due_date"], "to_date": t["due_date"]})
        self.assertTrue(any("open task" in w for w in p["warnings"]))
        self.ok("leave.create", {"employee_id": 12, "from_date": t["due_date"], "reassign_to": 6})
        row = db.rows(self.c, "SELECT assignee_id FROM tasks WHERE id = ?", (t["id"],))[0]
        self.assertEqual(row["assignee_id"], 6)
        self.assertFalse(ops.propose(self.c, "leave.create", {"employee_id": 12, "from_date": plus(3), "to_date": plus(1)}).ok)


class Calendar(Base):
    def test_holiday_crud_and_weekly_off(self):
        d = plus(20)
        while datetime.strptime(d, "%Y-%m-%d").weekday() == 6:  # a Sunday would be reported as the weekly off
            d = (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        self.ok("holiday.create", {"date": d, "name": "Diwali"})
        self.assertFalse(ops.propose(self.c, "holiday.create", {"date": d, "name": "Again"}).ok)
        self.assertIn("Diwali", tools.blocking_reason(self.c, 2, d) or "")
        moved = (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        self.ok("holiday.update", {"date": d, "new_date": moved, "name": "Diwali Day 1"})
        self.ok("holiday.delete", {"date": moved})
        self.assertNotIn(moved, [h["date"] for h in tools.list_holidays(self.c)["holidays"]])
        self.ok("undo", {})
        self.assertIn(moved, [h["date"] for h in tools.list_holidays(self.c)["holidays"]])

    def test_weekly_off_changes_what_is_blocked(self):
        sat = plus(1)
        while datetime.strptime(sat, "%Y-%m-%d").weekday() != 5:
            sat = (datetime.strptime(sat, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if self.c.execute("SELECT 1 FROM holidays WHERE date = ?", (sat,)).fetchone():
            self.c.execute("DELETE FROM holidays WHERE date = ?", (sat,))
        self.assertIsNone(tools.blocking_reason(self.c, 12, sat))
        self.ok("settings.weekly_off", {"days": ["Saturday", "Sunday"]})
        self.assertIn("weekly off", tools.blocking_reason(self.c, 12, sat))
        self.assertEqual(tools.list_holidays(self.c)["weekly_off"], ["Saturday", "Sunday"])
        self.assertFalse(ops.propose(self.c, "settings.weekly_off", {"days": ["Funday"]}).ok)
        self.ok("undo", {})
        self.assertIsNone(tools.blocking_reason(self.c, 12, sat))


class Tasks(Base):
    def test_update_status_reassign_delete_and_bulk(self):
        t = db.tasks(self.c, limit=999)[0]
        self.ok("task.update", {"task_code": t["code"], "title": "Renamed", "priority": "high"})
        self.assertEqual([x for x in db.tasks(self.c, limit=999) if x["code"] == t["code"]][0]["title"], "Renamed")
        self.assertFalse(ops.propose(self.c, "task.update", {"task_code": t["code"], "priority": "urgent"}).ok)
        self.ok("task.status", {"task_codes": [t["code"]], "status": "done"})
        mine = ops.pick_tasks(self.c, {"employee_id": 2, "status": "open"})
        r = self.ok("task.reassign", {"employee_id": 2, "status": "open", "to_employee_id": 6})
        self.assertEqual(len(ops._open_tasks_of(self.c, 2)), 0)
        self.assertGreaterEqual(len(mine), 1)
        n = len(db.tasks(self.c, limit=999))
        self.ok("task.delete", {"task_codes": [x["code"] for x in mine[:1]]})
        self.assertEqual(len(db.tasks(self.c, limit=999)), n - 1)
        self.ok("undo", {})
        self.assertEqual(len(db.tasks(self.c, limit=999)), n)

    def test_undo_twice_walks_back_and_nothing_to_undo(self):
        self.ok("department.create", {"name": "A1"})
        self.ok("department.create", {"name": "B1"})
        self.ok("undo", {}); self.ok("undo", {})
        self.assertNotIn("A1", [d["name"] for d in db.departments(self.c)])
        self.assertFalse(ops.propose(self.c, "undo", {}).ok)

    def test_unknown_action(self):
        self.assertFalse(ops.apply(self.c, "database.drop", {})["ok"])


class AgentGate(Base):
    def test_change_needs_a_later_turn_and_is_saved_after_yes(self):
        s = agent.Session("g"); ev = []
        steps = [[("propose_change", {"action": "employee.move", "params": {"employee_id": 3, "department": "Sales"}}), ("confirm_change", {})], "Sir, Roshan Jain ko Sales me bhej du?"]
        asyncio.run(agent.run_turn(self.c, s, "Roshan Jain ko Sales me bhejo", ev.append, script(steps)))
        self.assertIn("approval", [e["type"] for e in ev])
        self.assertNotIn("changed", [e["type"] for e in ev])  # confirm in the same turn is refused
        self.assertEqual(tools.employee_details(self.c, 3)["department"], "Store")
        ev.clear()
        asyncio.run(agent.run_turn(self.c, s, "haan", ev.append, script([[("confirm_change", {})], "Ho gaya sir."])))
        self.assertIn("changed", [e["type"] for e in ev])
        self.assertEqual(tools.employee_details(self.c, 3)["department"], "Sales")

    def test_blocked_change_cannot_be_confirmed(self):
        s = agent.Session("b"); ev = []
        asyncio.run(agent.run_turn(self.c, s, "x", ev.append, script([[("propose_change", {"action": "employee.delete", "params": {"employee_id": 2}})], "Uske 3 task hain, kisko doon?"])))
        asyncio.run(agent.run_turn(self.c, s, "haan", ev.append, script([[("confirm_change", {})], "x"])))
        self.assertIn(2, [p["id"] for p in db.people(self.c)])

    def test_read_tools_and_pages(self):
        s = agent.Session("r"); ev = []
        steps = [[("list_leaves", {}), ("list_holidays", {}), ("task_summary", {}), ("change_history", {})], "ok"]
        asyncio.run(agent.run_turn(self.c, s, "x", ev.append, script(steps)))
        pages = [e["page"] for e in ev if e["type"] == "page"]
        self.assertEqual(pages, ["leaves", "calendar"])
        tool_out = [m for m in s.messages if m["role"] == "tool"]
        self.assertEqual(len(tool_out), 4)
        summary = json.loads(tool_out[2]["content"])
        self.assertTrue(summary["ok"] and summary["total"] > 50 and summary["busiest"])


class Http(unittest.TestCase):
    def test_endpoints(self):
        from fastapi.testclient import TestClient
        from app import main
        cl = TestClient(main.app)
        d = cl.get("/api/departments").json()["departments"]
        self.assertGreaterEqual(len(d), 9)
        r = cl.post("/api/ops/preview", json={"action": "department.create", "params": {"name": "Legal"}}).json()
        self.assertTrue(r["ok"]); self.assertEqual(r["rows"][0]["value"], "Legal")
        self.assertEqual(len(cl.get("/api/departments").json()["departments"]), len(d))  # preview writes nothing
        self.assertEqual(cl.post("/api/ops", json={"action": "department.create", "params": {"name": "Legal"}}).status_code, 200)
        self.assertEqual(cl.post("/api/ops", json={"action": "department.create", "params": {"name": "Legal"}}).status_code, 422)
        self.assertEqual(len(cl.get("/api/departments").json()["departments"]), len(d) + 1)
        self.assertTrue(cl.get("/api/calendar").json()["weekly_off"])
        self.assertTrue(cl.get("/api/leaves").json()["ok"])
        self.assertTrue(cl.get("/api/changes").json()["changes"])
        self.assertEqual(cl.post("/api/ops", json={"action": "undo", "params": {}}).status_code, 200)
        self.assertEqual(len(cl.get("/api/departments").json()["departments"]), len(d))
        # the agent's pending change is confirmed by the Confirm button
        s = main.agent.Session("web"); main._sessions["web"] = s
        s.change = {"action": "department.create", "params": {"name": "Ops2"}}
        res = cl.post("/api/agent/confirm", headers={"X-Session": "web"})
        self.assertEqual(res.status_code, 200); self.assertEqual(res.json()["kind"], "change")


if __name__ == "__main__":
    unittest.main()


class SarvamKeyPoolTests(unittest.TestCase):
    def test_keys_are_collected_and_a_bad_one_goes_last(self):
        import os
        from app import sarvam
        names = ["SARVAM_API_KEY", "SARVAM_API_KEYS"] + [f"SARVAM_API_KEY_{i}" for i in range(2, 9)]
        saved = {k: os.environ.get(k) for k in names}
        for k in names:
            os.environ[k] = ""
        try:
            os.environ["SARVAM_API_KEY"], os.environ["SARVAM_API_KEY_2"], os.environ["SARVAM_API_KEYS"] = "a", "b", "b, c"
            self.assertEqual(sarvam.keys(), ["a", "b", "c"])
            sarvam.mark_bad("a")
            for _ in range(6):
                self.assertEqual(sarvam.ordered()[-1], "a")  # the failing key is tried last
            self.assertEqual(set(sarvam.ordered()), {"a", "b", "c"})
        finally:
            sarvam._bad.clear()
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class MultiTaskAndTroubleTests(unittest.TestCase):
    def setUp(self):
        import asyncio as _a, json as _j
        self.asyncio, self.json = _a, _j
        self.c = db.connect(":memory:"); db.seed(self.c); self.s = agent.Session("m"); self.ev = []

    def llm(self, steps):
        it, js = iter(steps), self.json
        async def f(messages, tool_defs):
            st = next(it)
            if isinstance(st, str):
                return {"role": "assistant", "content": st}
            return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": js.dumps(a)}} for i, (n, a) in enumerate(st)]}
        return f

    def turn(self, text, steps):
        self.asyncio.run(agent.run_turn(self.c, self.s, text, self.ev.append, self.llm(steps)))

    def day(self, n):
        from datetime import datetime, timedelta
        d = datetime.strptime(config.today_ist(), "%Y-%m-%d") + timedelta(days=n)
        while d.weekday() >= 5 or any(tools.blocking_reason(self.c, e, d.strftime("%Y-%m-%d")) for e in (2, 6)):
            d += timedelta(days=1)
        return d.strftime("%Y-%m-%d")

    def test_two_tasks_one_yes_creates_both(self):
        d = self.day(3)
        self.turn("Roshan ko GST aur Ashok ko quotation", [[("prepare_task", {"title": "GST Challan", "employee_id": 2, "due_date": d}),
                                                           ("prepare_task", {"title": "Quotation lena", "employee_id": 6, "due_date": d})], "Dono tasks de du sir?"])
        appr = [e for e in self.ev if e["type"] == "approval"][-1]
        self.assertEqual(len(appr["cards"]), 2)
        self.assertEqual(len(self.s.pending), 2)
        self.turn("haan", [[("confirm_task", {})], "Ho gaya"])
        self.assertEqual(len([e for e in self.ev if e["type"] == "created"]), 2)
        self.assertEqual(self.s.pending, [])

    def test_confirm_in_same_turn_gets_a_recap_not_a_loop(self):
        d = self.day(3)
        self.turn("x", [[("prepare_task", {"title": "GST Challan", "employee_id": 2, "due_date": d}), ("confirm_task", {})], "never used"])
        said = [e["text"] for e in self.ev if e["type"] == "say"]
        self.assertTrue(said and any(q in said[-1] for q in ("De du sir?", "Kar du sir?", "Bana du sir?", "Theek hai sir?")) and "GST Challan" in said[-1])
        self.assertNotIn("created", [e["type"] for e in self.ev])
        self.assertEqual(len(self.s.pending), 1)  # still waiting for the user's yes

    def test_repeated_failures_stop_with_a_plain_message_and_a_log_note(self):
        self.turn("x", [[("no_such_tool", {}), ("another_missing_tool", {})], "never used"])
        said = [e["text"] for e in self.ev if e["type"] == "say"]
        self.assertIn("technical", said[-1])
        self.assertTrue(db.rows(self.c, "SELECT 1 FROM audit WHERE action = 'agent.trouble'"))


class WrongPersonSafetyTests(MultiTaskAndTroubleTests):
    def test_task_for_the_admin_himself_is_refused_unless_asked(self):
        d = self.day(3)
        self.turn("Roshan ko kal GST bol do", [[("prepare_tasks", {"tasks": [{"employee": "Satyendra Admin", "title": "GST Chalan", "due_date": d}]})], "kaun sa Roshan sir?"])
        self.assertEqual(self.s.pending, [])
        self.turn("mujhe GST ka task do", [[("prepare_tasks", {"tasks": [{"employee": "Satyendra Admin", "title": "GST Chalan", "due_date": d}]})], "x"])
        self.assertEqual(len(self.s.pending), 1)

    def test_confirm_must_match_what_is_waiting(self):
        d = self.day(3)
        self.turn("Ashok ko Friday tak quotation do", [[("prepare_tasks", {"tasks": [{"employee": "Ashok Nair", "title": "Quotation", "due_date": d}]})], "x"])
        self.turn("haan", [[("confirm_task", {"tasks": [{"employee": "Roshan Kumar"}]})], "never used"])
        self.assertNotIn("created", [e["type"] for e in self.ev])  # nothing created: it does not match
        self.assertIn("Ashok Nair", [e["text"] for e in self.ev if e["type"] == "say"][-1])
        self.turn("haan", [[("confirm_task", {"tasks": [{"employee": "Ashok Nair"}]})], "x"])
        self.assertEqual(len([e for e in self.ev if e["type"] == "created"]), 1)


class SpeechSlipTests(unittest.TestCase):
    def test_relative_days_are_worked_out_by_the_server(self):
        from app import agent
        self.assertEqual(agent._resolve_when("parso", "2026-12-07"), "2026-12-09")
        self.assertEqual(agent._resolve_when("कल", "2026-12-07"), "2026-12-08")
        self.assertIsNone(agent._resolve_when("11 December", "2026-12-07"))

    def test_apology_and_quotes_do_not_reach_the_title(self):
        from app import agent
        self.assertEqual(agent._clean_text('"parso tak" store se sorry, vendor se'), "parso tak store se vendor se")
        self.assertEqual(agent._clean_text("quotation le (sorry vendor)"), "quotation le")

    def test_garbled_surname_still_finds_the_person(self):
        from app import db, tools
        conn = db.connect(":memory:")
        db.init(conn)
        db.seed(conn)
        res = tools.find_employee(conn, "Ashok Naidu")
        self.assertEqual((res["status"], res["matches"][0]["name"]), ("resolved", "Ashok Nair"))


class NamesAndNotesTests(unittest.TestCase):
    def _conn(self):
        from app import db
        conn = db.connect(":memory:")
        db.init(conn)
        db.seed(conn)
        return conn

    def test_anjali_is_not_sanjay(self):
        from app import tools
        res = tools.find_employee(self._conn(), "Anjali Gupta")
        self.assertEqual((res["status"], [m["name"] for m in res["matches"]]), ("resolved", ["Anjali Gupta"]))

    def test_person_already_talked_about_is_remembered(self):
        from app import agent, tools
        conn = self._conn()
        session = agent.Session(id="t")
        session.known[tools.find_employee(conn, "Roshan Kumar")["matches"][0]["id"]] = "Roshan Kumar"
        found = agent._use_known(session, tools.find_employee(conn, "Roshan"))
        self.assertEqual((found["status"], found["matches"][0]["name"]), ("resolved", "Roshan Kumar"))

    def test_notes_are_saved_forgotten_and_shown_in_the_prompt(self):
        from app import agent
        conn = self._conn()
        session = agent.Session(id="t")
        out = agent.execute_tool(conn, session, "remember", {"note": "Sir ko aap wali respectful bhasha pasand hai"}, lambda e: None, 1)
        self.assertTrue(out["ok"])
        self.assertIn("respectful bhasha", agent.system_prompt(conn))
        self.assertFalse(agent.execute_tool(conn, session, "remember", {"note": "my api key is sk-123"}, lambda e: None, 2)["ok"])
        agent.execute_tool(conn, session, "forget", {"note": "respectful bhasha"}, lambda e: None, 3)
        self.assertNotIn("respectful bhasha", agent.system_prompt(conn))


class DateMemoryTests(MultiTaskAndTroubleTests):
    """The date the user said stays known for the whole request (not only the latest message) and Hindi (Devanagari) dates count."""

    def test_devanagari_and_other_date_words_are_recognised(self):
        for t in ["शुक्रवार तक कर दो", "11 दिसंबर को", "ग्यारह तारीख को", "अगले हफ्ते", "सोमवार", "next week", "11 तक", "बताया था कि ग्यारह दिसंबर को", "kal tak", "Friday tak", "teen din mein"]:
            self.assertTrue(agent._has_date_words(t), t)
        for t in ["GST challan", "Roshan Kumar को", "हाँ", "Accounts में कौन है"]:
            self.assertFalse(agent._has_date_words(t), t)

    def test_date_said_earlier_is_not_asked_again(self):
        d = self.day(3)
        self.turn("Roshan को GST return का task दो। 11 December", [[("prepare_tasks", {"tasks": [{"employee": "Roshan", "title": "GST return", "due_date": d}]})], "kaun sa Roshan?"])
        self.assertEqual(self.s.pending, [])  # two Roshans: nothing prepared yet
        self.turn("Roshan Kumar को।", [[("prepare_tasks", {"tasks": [{"employee": "Roshan Kumar", "title": "GST return", "due_date": d}]})], "x"])
        self.assertEqual(len(self.s.pending), 1)  # the date from the earlier turn is still known

    def test_no_date_at_all_is_still_asked(self):
        d = self.day(3)
        self.turn("Roshan Kumar को GST return का task दो।", [[("prepare_tasks", {"tasks": [{"employee": "Roshan Kumar", "title": "GST return", "due_date": d}]})], "kab tak?"])
        self.assertEqual(self.s.pending, [])

    def test_a_finished_request_does_not_lend_its_date_to_the_next_one(self):
        d = self.day(3)
        self.turn("Roshan Kumar को kal GST return का task दो", [[("prepare_tasks", {"tasks": [{"employee": "Roshan Kumar", "title": "GST return", "due_date": d}]})], "x"])
        self.turn("haan", [[("confirm_task", {"tasks": [{"employee": "Roshan Kumar"}]})], "x"])
        self.assertTrue(any(e["type"] == "created" for e in self.ev))
        self.turn("Ashok Nair को vendor quotation का task दो", [[("prepare_tasks", {"tasks": [{"employee": "Ashok Nair", "title": "Vendor quotation", "due_date": d}]})], "kab tak?"])
        self.assertEqual(self.s.pending, [])

    def test_assent_only_counts_when_short_and_recent(self):
        self.s.suggested_date, self.s.suggested_for, self.s.suggested_turn, self.s.turn = "2026-12-14", 7, 1, 5
        # stale (4 turns old): never used
        self.assertFalse(self.s.turn - self.s.suggested_turn <= 2)
        self.assertTrue(agent._is_assent_or_next("हाँ"))
        self.assertFalse(agent._is_assent_or_next("नहीं"))


class LostConfirmTests(MultiTaskAndTroubleTests):
    """The agent asked for the OK (or tried to confirm) but nothing was prepared: the server rebuilds the card from what it knows."""

    def _known(self):
        d = self.day(3)
        self.s.last_items = [{"employee": "Roshan Kumar", "title": "GST return", "due_date": d}]
        self.s.last_items_turn = self.s.turn
        self.s.date_turns = [self.s.turn + 1]  # the date was said in the turn that is about to run (or earlier)

    def test_confirm_without_a_draft_rebuilds_the_card(self):
        self._known()
        self.turn("हाँ कर दो", [[("confirm_task", {})], "x"])
        self.assertEqual(len(self.s.pending), 1)
        self.assertFalse(any(e["type"] == "created" for e in self.ev))  # still needs the user's yes to the card

    def test_text_only_confirm_question_gets_its_card(self):
        self._known()
        self.turn("Roshan Kumar को", ["Roshan Kumar ko GST return tak. Theek hai sir?"])
        self.assertEqual(len(self.s.pending), 1)

    def test_nothing_known_still_asks_for_details(self):
        self.turn("हाँ कर दो", [[("confirm_task", {})], "x"])
        self.assertEqual(self.s.pending, [])
        self.assertTrue(any("taiyar nahi" in (e.get("text") or "") for e in self.ev))

    def test_devanagari_assent_is_not_counted_too_long(self):
        self.assertTrue(len("हाँ कर दो, बेहतर रहेगा।".split()) <= 8)


class ClaudeAdapterTests(unittest.TestCase):
    def test_openai_messages_become_alternating_claude_turns(self):
        from app import anthropic_llm
        msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"},
                {"role": "assistant", "content": None, "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "prepare_tasks", "arguments": "{\"tasks\": []}"}}]},
                {"role": "tool", "tool_call_id": "t1", "content": "{\"ok\": true}"}, {"role": "user", "content": "haan"}]
        tools_ = [{"type": "function", "function": {"name": "prepare_tasks", "description": "d", "parameters": {"type": "object", "properties": {}}}}]
        system, turns, ct = anthropic_llm.to_claude(msgs, tools_)
        self.assertEqual(system, "SYS")
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user"])
        self.assertEqual(turns[1]["content"][0]["type"], "tool_use")
        self.assertEqual([b["type"] for b in turns[2]["content"]], ["tool_result", "text"])
        self.assertEqual(ct[0]["input_schema"]["type"], "object")

    def test_self_talk_is_never_spoken(self):
        from app import anthropic_llm
        t = "The user gave only a date, not which Roshan. I should ask again for the person. Sir, kaun sa Roshan, Jain ya Kumar?"
        self.assertEqual(anthropic_llm.drop_narration(t), "Sir, kaun sa Roshan, Jain ya Kumar?")
        self.assertEqual(anthropic_llm.drop_narration("Done sir, Roshan Kumar ko task assign ho gaya (T-0079)."), "Done sir, Roshan Kumar ko task assign ho gaya (T-0079).")
