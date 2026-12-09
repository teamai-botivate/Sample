import asyncio, base64, json, os, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["OPENAI_API_KEY"] = ""
os.environ["ASSEMBLYAI_API_KEY"] = ""
import websockets
from fastapi.testclient import TestClient
from app import agent, config, gemini_live, main

AUDIO = b"\x01\x00\x02\x00" * 10


class FakeGemini:
    """Runs a fake Gemini Live server in its own thread/loop and records what the app sent."""
    def __init__(self):
        self.seen, self.setups, self.tool_response = [], [], None
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve())

    async def _serve(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.ready.set()
        await asyncio.Future()

    async def handler(self, ws):
        setup = json.loads(await ws.recv())
        self.setups.append(setup)
        if setup["setup"]["model"] == "models/bad-model":
            await ws.close(1007, "model not found")
            return
        await ws.send(json.dumps({"setupComplete": {}}))
        async for raw in ws:
            msg = json.loads(raw)
            self.seen.append(msg)
            rt = msg.get("realtimeInput", {})
            if rt.get("text") == "hello":
                await ws.send(json.dumps({"serverContent": {"inputTranscription": {"text": "Roshan ke "}}}))
                await ws.send(json.dumps({"serverContent": {"inputTranscription": {"text": "tasks"}}}))
                await ws.send(json.dumps({"toolCall": {"functionCalls": [{"id": "c1", "name": "find_employee", "args": {"name": "Roshan"}}]}}))
            elif "toolResponse" in msg:
                self.tool_response = msg["toolResponse"]
                await ws.send(json.dumps({"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(AUDIO).decode()}}]}}}))
                await ws.send(json.dumps({"serverContent": {"outputTranscription": {"text": "Ji sir."}}}))
                await ws.send(json.dumps({"serverContent": {"interrupted": True}}))
                await ws.send(json.dumps({"serverContent": {"turnComplete": True}}))


class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeGemini()
        os.environ["GEMINI_WS_URL"] = f"ws://127.0.0.1:{cls.fake.port}"
        os.environ["GEMINI_API_KEY"] = "test-key"
        os.environ["VOICE_ENGINE"] = "gemini"
        cls.c = TestClient(main.app)

    def test_status_and_token(self):
        self.assertEqual(self.c.get("/api/status").json()["live_engine"], "gemini")
        j = self.c.get("/api/voice/token?engine=gemini", headers={"X-Session": "s-token"}).json()
        self.assertTrue(j["ok"]); self.assertEqual(j["engine"], "gemini"); self.assertTrue(j["url"].startswith("/ws/live?t="))
        with self.c.websocket_connect(j["url"]):
            pass
        with self.assertRaises(Exception):  # one use
            with self.c.websocket_connect(j["url"]) as ws:
                ws.receive_text()

    def test_status_classic_without_key(self):
        os.environ["VOICE_ENGINE"] = "classic"
        try:
            self.assertEqual(self.c.get("/api/status").json()["live_engine"], "classic")
        finally:
            os.environ["VOICE_ENGINE"] = "gemini"

    def test_declarations(self):
        decls = gemini_live.function_declarations()
        names = [d["name"] for d in decls]
        self.assertIn("prepare_tasks", names); self.assertIn("confirm_task", names)
        self.assertNotIn("additionalProperties", json.dumps(decls))

    def test_full_flow(self):
        url = self.c.get("/api/voice/token?engine=gemini", headers={"X-Session": "s-flow"}).json()["url"]
        got_text, got_audio = [], []
        with self.c.websocket_connect(url) as ws:
            ws.send_text(json.dumps({"type": "text", "text": "hello"}))  # queued until Gemini setup is done
            self.assertEqual(json.loads(ws.receive_text())["state"], "listening")
            ws.send_bytes(bytes([0, 1]) * 8)
            for _ in range(40):
                m = ws.receive()
                if m.get("bytes") is not None:
                    got_audio.append(m["bytes"])
                    continue
                ev = json.loads(m["text"]); got_text.append(ev)
                if ev["type"] == "turn_complete":
                    break
            ws.send_text(json.dumps({"type": "stop"}))
        types = [e["type"] for e in got_text]
        self.assertEqual(got_audio, [AUDIO])
        for t in ("state", "user_text", "ai_text", "interrupted", "turn_complete", "agent_event"):
            self.assertIn(t, types)
        self.assertTrue(any(e["type"] == "user_text" and e.get("final") for e in got_text))
        self.assertNotIn("say", [e["event"]["type"] for e in got_text if e["type"] == "agent_event"])
        # setup + mic audio + tool response reached the fake Gemini
        s = self.fake.setups[-1]["setup"]
        self.assertEqual(s["model"], "models/" + config.GEMINI_MODEL())
        self.assertEqual(s["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"], "Charon")
        self.assertTrue(any("audio" in m.get("realtimeInput", {}) for m in self.fake.seen), [list(m)[:1] + list(m.get("realtimeInput", {})) for m in self.fake.seen])
        fr = self.fake.tool_response["functionResponses"][0]
        self.assertEqual((fr["id"], fr["name"]), ("c1", "find_employee"))
        self.assertIn("status", fr["response"]["result"])
        # the same session the page uses now holds the turn (guards work from it)
        sess = main._sessions["s-flow"]
        self.assertGreaterEqual(sess.turn, 1)
        roles = [m["role"] for m in sess.messages]
        self.assertIn("user", roles)

    def test_model_fallback(self):
        os.environ["GEMINI_MODEL"] = "bad-model"
        try:
            url = self.c.get("/api/voice/token?engine=gemini", headers={"X-Session": "s-fb"}).json()["url"]
            with self.c.websocket_connect(url) as ws:
                ws.send_text(json.dumps({"type": "text", "text": "hello"}))
                seen_state = False
                for _ in range(40):
                    m = ws.receive()
                    if m.get("text") and json.loads(m["text"]).get("type") == "turn_complete":
                        seen_state = True
                        break
                self.assertTrue(seen_state)
            self.assertEqual(self.fake.setups[-1]["setup"]["model"], "models/" + config.GEMINI_FALLBACK_MODEL())
        finally:
            os.environ.pop("GEMINI_MODEL")


if __name__ == "__main__":
    unittest.main()
