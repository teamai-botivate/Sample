import asyncio, json, os, sys, unittest, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["OPENAI_API_KEY"] = ""
os.environ["ASSEMBLYAI_API_KEY"] = ""
from datetime import datetime, timedelta
from app import agent, config, db, tools
from app import main
from fastapi.testclient import TestClient

def plus(n): return (datetime.strptime(config.today_ist(), "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")

def script(steps):
    """fake model: each item is a list of (tool, args) or a plain string"""
    it = iter(steps)
    async def llm(messages, tool_defs):
        s = next(it)
        if isinstance(s, str): return {"role": "assistant", "content": s}
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(s)]}
    return llm

class Tools(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:"); db.seed(self.c)
    def test_names(self):
        self.assertEqual(tools.find_employee(self.c, "Roshan")["status"], "ambiguous")
        r = tools.find_employee(self.c, "Roshan Kumar"); self.assertEqual((r["status"], r["matches"][0]["id"]), ("resolved", 2))
        self.assertEqual(tools.find_employee(self.c, "Zzzz Qqq")["status"], "not_found")
        self.assertEqual(tools.find_employee(self.c, "Roshan Accounts")["matches"][0]["id"], 2)
    def test_leave_blocks(self):
        self.assertIsNotNone(tools.blocking_reason(self.c, 2, plus(2)))
        self.assertIsNotNone(tools.blocking_reason(self.c, 2, plus(-1)))
        a = tools.check_availability(self.c, 2, plus(2)); self.assertFalse(a["available"]); self.assertIn("next_free_date", a)
    def test_validate_and_create(self):
        free = tools.check_availability(self.c, 2, plus(2))["next_free_date"]
        v = tools.validate_task(self.c, {"title": "X", "employee_id": 2, "due_date": plus(2)}); self.assertFalse(v["ok"])
        v = tools.validate_task(self.c, {"title": "X", "employee_id": 999, "due_date": free}); self.assertIn("employee", v["missing"])
        before = len(db.tasks(self.c, limit=999))
        r = tools.create_task(self.c, {"title": "Prep", "employee_id": 2, "due_date": plus(2)}, "t"); self.assertFalse(r["ok"]); self.assertEqual(len(db.tasks(self.c, limit=999)), before)
        r = tools.create_task(self.c, {"title": "Prep", "employee_id": 2, "due_date": free}, "t"); self.assertTrue(r["ok"]); self.assertEqual(len(db.tasks(self.c, limit=999)), before + 1)

class Directory(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:"); db.seed(self.c)
    def test_hindi_names(self):
        self.assertEqual(tools.find_employee(self.c, "रोशन कुमार")["matches"][0]["id"], 2)
        self.assertEqual(tools.find_employee(self.c, "रोशन")["status"], "ambiguous")
        self.assertEqual(tools.find_employee(self.c, "roshn kumar")["matches"][0]["id"], 2)
    def test_department_listing(self):
        for q in ("Accounts", "अकाउंट्स", "accounts me"):
            r = tools.list_employees(self.c, q); self.assertTrue(r["ok"]); self.assertEqual(r["department"], "Accounts"); self.assertIn("Roshan Kumar", [e["name"] for e in r["employees"]])
        self.assertFalse(tools.list_employees(self.c, "Nonexistent dept")["ok"])
        self.assertEqual(tools.list_employees(self.c)["count"], 40)
    def test_details(self):
        d = tools.employee_details(self.c, 2); self.assertTrue(d["ok"]); self.assertEqual(d["department"], "Accounts"); self.assertTrue(d["upcoming_leaves"])
        self.assertFalse(tools.employee_details(self.c, 999)["ok"])
    def test_agent_tools_emit_pages_and_partial_fill(self):
        ev = []; s = agent.Session("d")
        asyncio.run(agent.run_turn(self.c, s, "x", ev.append, script([[("list_employees", {"department": "Accounts"})], [("find_employee", {"name": "Roshan Kumar"})], [("update_form", {"title": "GST", "due_date": plus(1)})], "ok"])))
        pages = [e for e in ev if e["type"] == "page"]
        self.assertEqual(pages[0]["page"], "employees"); self.assertTrue(pages[0]["department_id"])
        fills = [e for e in ev if e["type"] == "fill"]
        self.assertTrue(all(f["partial"] for f in fills)); self.assertEqual(fills[0]["fields"]["employee_id"], 2)

class Streaming(unittest.TestCase):
    def test_openai_stream_parsing_and_sentences(self):
        import httpx
        sse = "".join("data: " + json.dumps(c) + "\n\n" for c in [
            {"choices": [{"delta": {"content": "Roshan Kumar mil gaye. "}}]},
            {"choices": [{"delta": {"content": "Task kal ka rakhu?"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "find_employee", "arguments": "{\"na"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "me\": \"Roshan\"}"}}]}}]},
        ]) + "data: [DONE]\n\n"
        real = httpx.AsyncClient
        class Fake(real):
            def __init__(self, *a, **k):
                k["transport"] = httpx.MockTransport(lambda req: httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"}))
                super().__init__(*a, **k)
        httpx.AsyncClient = Fake
        os.environ["OPENAI_API_KEY"] = "sk-test"
        try:
            got = []
            msg = asyncio.run(agent.openai_llm([{"role": "user", "content": "x"}], agent.TOOLS, got.append))
        finally:
            httpx.AsyncClient = real; os.environ["OPENAI_API_KEY"] = ""
        self.assertEqual("".join(got), "Roshan Kumar mil gaye. Task kal ka rakhu?")
        self.assertEqual(msg["tool_calls"][0]["function"]["name"], "find_employee")
        self.assertEqual(json.loads(msg["tool_calls"][0]["function"]["arguments"]), {"name": "Roshan"})
    def test_agent_emits_sentence_parts_as_they_stream(self):
        c = db.connect(":memory:"); db.seed(c); ses = agent.Session("st"); ev = []
        async def llm(messages, tool_defs, on_delta=None):
            for p in ["Pehla vaakya. Dusra ", "vaakya. Teesra"]:
                on_delta(p)
            return {"role": "assistant", "content": "Pehla vaakya. Dusra vaakya. Teesra"}
        llm.streams = True
        asyncio.run(agent.run_turn(c, ses, "hi", ev.append, llm))
        says = [e for e in ev if e["type"] == "say"]
        self.assertEqual([e["text"] for e in says], ["Pehla vaakya. Dusra vaakya.", "Teesra"])  # a very short sentence is merged with the next one (fewer clips, steadier voice)
        self.assertTrue(all(e.get("part") and e["id"] == says[0]["id"] for e in says))

class Stop(unittest.TestCase):
    def test_stop_during_work_runs_no_tools_and_keeps_history_valid(self):
        c = db.connect(":memory:"); db.seed(c); s = agent.Session("z"); ev = []
        async def llm(messages, tool_defs):
            s.cancel = True  # the user said "ruk" while the model was thinking
            return {"role": "assistant", "content": "x", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "find_employee", "arguments": "{\"name\": \"Roshan\"}"}}]}
        asyncio.run(agent.run_turn(c, s, "Roshan ko task do", ev.append, llm))
        self.assertNotIn("step", [e["type"] for e in ev if e.get("label") == "Finding the employee"])
        self.assertEqual([m["role"] for m in s.messages], ["user"])  # no dangling tool call left in the history
    def test_cancel_between_tool_calls_answers_the_rest_as_cancelled(self):
        c = db.connect(":memory:"); db.seed(c); s = agent.Session("y"); ev = []
        calls = {"n": 0}
        async def llm(messages, tool_defs):
            calls["n"] += 1
            return {"role": "assistant", "content": "ek second", "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "find_employee", "arguments": "{\"name\": \"Roshan Kumar\"}"}},
                {"id": "b", "type": "function", "function": {"name": "list_tasks", "arguments": "{}"}}]}
        orig = agent.execute_tool
        def spy(conn, session, name, args, emit, n):
            r = orig(conn, session, name, args, emit, n); session.cancel = True; return r
        agent.execute_tool = spy
        try:
            asyncio.run(agent.run_turn(c, s, "x", ev.append, llm))
        finally:
            agent.execute_tool = orig
        tool_msgs = [m for m in s.messages if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 2); self.assertIn("cancelled", tool_msgs[1]["content"]); self.assertEqual(calls["n"], 1)
        self.assertIn("progress", [k for e in ev if e["type"] == "say" for k in e])
    def test_stop_endpoint(self):
        cl = TestClient(main.app)
        self.assertEqual(cl.post("/api/agent/stop", json={"cancel_draft": True}, headers={"X-Session": "q"}).status_code, 200)

class Agent(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:"); db.seed(self.c); self.s = agent.Session("s"); self.ev = []
    def run_(self, text, steps):
        asyncio.run(agent.run_turn(self.c, self.s, text, self.ev.append, script(steps)))
    def test_full_flow_needs_two_turns(self):
        d = plus(1) if datetime.strptime(plus(1), "%Y-%m-%d").weekday() != 6 else plus(2)
        self.run_("Roshan Kumar ko kal task", [[("find_employee", {"name": "Roshan Kumar"})], [("prepare_task", {"title": "GST", "employee_id": 2, "due_date": plus(-0) if False else d})], "Confirm?"])
        types = [e["type"] for e in self.ev]
        self.assertIn("fill", types); self.assertIn("approval", types)
        self.assertEqual(db.tasks(self.c, assignee_id=2, status="pending", limit=50)[0]["title"] != "GST", True)
        # same-turn confirm is refused
        self.run_("ok", [[("confirm_task", {})], "x"])
        # (turn 2 > presented turn 1, so this one is allowed)
        self.assertIn("created", [e["type"] for e in self.ev])
        self.assertEqual(db.tasks(self.c)[0]["title"], "GST")
    def test_confirm_in_same_turn_refused(self):
        d = plus(4)
        self.run_("x", [[("prepare_task", {"title": "GST", "employee_id": 6, "due_date": d}), ("confirm_task", {})], "ok"])
        self.assertNotIn("created", [e["type"] for e in self.ev])
        self.assertEqual(len([t for t in db.tasks(self.c, limit=999) if t["title"] == "GST"]), 0)
    def test_blocked_day_never_created(self):
        self.run_("x", [[("prepare_task", {"title": "T", "employee_id": 2, "due_date": plus(2)})], "blocked"])
        self.run_("yes", [[("confirm_task", {})], "no"])
        self.assertEqual(len([t for t in db.tasks(self.c, limit=999) if t["title"] == "T"]), 0)
    def test_error_surfaces(self):
        async def bad(m, t): raise agent.LLMError("auth", "bad key")
        asyncio.run(agent.run_turn(self.c, self.s, "hi", self.ev.append, bad))
        self.assertEqual(self.ev[-1]["type"], "error")

class Api(unittest.TestCase):
    def test_endpoints(self):
        c = TestClient(main.app)
        self.assertEqual(c.get("/healthz").json(), {"ok": True})
        self.assertFalse(c.get("/api/status").json()["ai"])
        self.assertEqual(len(c.get("/api/meta").json()["people"]), 40)
        self.assertEqual(c.get("/").status_code, 200)
        self.assertEqual(c.get("/api/employees?department_id=2").json()["department"], "Accounts")
        self.assertEqual(c.get("/api/employees/2").json()["name"], "Roshan Kumar")
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"SARVAM_API_KEY": "", "SARVAM_API_KEYS": "", **{f"SARVAM_API_KEY_{i}": "" for i in range(2, 9)}, "ASSEMBLYAI_API_KEY": ""}):
            self.assertEqual(c.get("/api/voice/token").status_code, 503)
        main._llm_override["llm"] = script([[("list_tasks", {"employee_id": 2, "status": "pending"})], "Roshan has some pending."])
        r = c.post("/api/agent/message", json={"text": "pending?"}, headers={"X-Session": "a"})
        evs = [json.loads(l[6:]) for l in r.text.split("\n\n") if l.startswith("data: ")]
        self.assertEqual(evs[-1]["type"], "done"); self.assertIn("say", [e["type"] for e in evs])
        main._llm_override["llm"] = None
        r = c.post("/api/agent/message", json={"text": "hi"}, headers={"X-Session": "b"})
        self.assertIn("error", r.text)
        self.assertEqual(c.post("/api/agent/confirm", headers={"X-Session": "b"}).status_code, 422)
        free = tools.check_availability(main._conn, 3, plus(1))
        d = plus(1) if free["available"] else free["next_free_date"]
        r = c.post("/api/tasks", json={"title": "Manual", "employee_id": 3, "due_date": d}); self.assertEqual(r.status_code, 200)
        self.assertEqual(c.post("/api/tasks", json={"title": "M", "employee_id": 2, "due_date": plus(2)}).status_code, 422)

if __name__ == "__main__":
    unittest.main()
