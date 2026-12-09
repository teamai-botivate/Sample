"""Gemini Live voice: one speech-to-speech model replaces STT + LLM + TTS. The agent's safety logic still runs here:
Gemini only decides WHEN to call a tool; agent.execute_tool does the work (approval gate, date guards, name matching).

Browser <-> this server (websocket /ws/live):
  client -> server: binary = PCM16 LE mono 16 kHz mic audio; {"type":"text","text":..}; {"type":"stop"}
  server -> client: binary = PCM16 LE mono 24 kHz audio; {"type":"state","state":"listening|thinking|speaking"};
                    {"type":"user_text","text":..,"final":bool}; {"type":"ai_text","text":..}; {"type":"interrupted"};
                    {"type":"turn_complete"}; {"type":"agent_event","event":{..agent emit() dict..}}; {"type":"error","message":..}
"""
from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from typing import Any

import websockets

from . import agent, config

LIVE_BLOCK = """
LIVE VOICE MODE (this overrides any 'write' instruction above): you SPEAK, you never write. Reply in the language the user used (Hindi, Hinglish or English); say Hindi words in natural spoken Hindi.
Same calm, friendly male tone and the same pace every time, with a natural Indian accent. Address the user as "Sir" and "aap". Short sentences, no lists, never read IDs, emails or long details aloud.
Never invent details: if something is unclear, ask. Stay silent while the user is still thinking ("hmm", "ek minute", "ruko"); for a clearly unfinished message say only "Ji sir, boliye."
Do NOT talk before calling a tool; after the tool result, speak ONCE. The tool result is the truth: say what it says (if it has "tell_user", say that), never claim something is saved unless the result says so.
"""

RESUME_LIMIT = 5


def _clean_schema(node: Any) -> Any:
    """OpenAI JSON schema -> the subset Gemini accepts (drops additionalProperties, defaults, etc.)."""
    if isinstance(node, list):
        return [_clean_schema(x) for x in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k in ("type", "description", "enum", "required", "format", "nullable"):
            out[k] = v
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _clean_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = _clean_schema(v)
    return out


def function_declarations() -> list[dict[str, Any]]:
    decls = []
    for t in agent.TOOLS:
        fn = t["function"]
        d: dict[str, Any] = {"name": fn["name"], "description": fn.get("description", "")}
        params = _clean_schema(fn.get("parameters") or {})
        if params.get("properties"):  # Gemini rejects an object schema without properties
            d["parameters"] = params
        decls.append(d)
    return decls


def build_prompt(conn: sqlite3.Connection) -> str:
    return agent.system_prompt(conn) + LIVE_BLOCK  # system_prompt already carries the standing orders


def build_setup(model: str, prompt: str, handle: str = "") -> dict[str, Any]:
    setup: dict[str, Any] = {
        "model": f"models/{model}",
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": config.GEMINI_VOICE()}}}},
        "systemInstruction": {"parts": [{"text": prompt}]},
        "tools": [{"functionDeclarations": function_declarations()}],
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "realtimeInputConfig": {"automaticActivityDetection": {
            "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH", "endOfSpeechSensitivity": "END_SENSITIVITY_LOW",
            "prefixPaddingMs": 100, "silenceDurationMs": 1200}},
        "sessionResumption": {"handle": handle} if handle else {},
    }
    return {"setup": setup}


def _g(d: Any, *names: str) -> Any:
    """Read a field by camelCase or snake_case name."""
    if not isinstance(d, dict):
        return None
    for n in names:
        if n in d:
            return d[n]
        snake = "".join("_" + c.lower() if c.isupper() else c for c in n)
        if snake in d:
            return d[snake]
    return None


async def _open_upstream(prompt: str, handle: str) -> tuple[Any, str]:
    """Connect + setup; tries the main model, then the fallback model. Returns (socket, model)."""
    key = config.GEMINI_API_KEY()
    models = [config.GEMINI_MODEL()]
    if config.GEMINI_FALLBACK_MODEL() not in models:
        models.append(config.GEMINI_FALLBACK_MODEL())
    last = "could not connect"
    for model in models:
        up = None
        try:
            up = await websockets.connect(f"{config.GEMINI_WS_URL()}?key={key}", max_size=None, open_timeout=15)
            await up.send(json.dumps(build_setup(model, prompt, handle)))
            while True:
                raw = await asyncio.wait_for(up.recv(), 20)
                msg = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8", "ignore"))
                if "setupComplete" in msg or "setup_complete" in msg:
                    return up, model
                if "error" in msg:
                    last = str(msg["error"])[:200]
                    break
        except websockets.ConnectionClosed as e:
            last = f"closed: {(e.rcvd.reason if e.rcvd else '') or 'connection closed'}"
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {e}"[:200]
        if up is not None:
            try:
                await up.close()
            except Exception:
                pass
    raise RuntimeError(last)


class Live:
    def __init__(self, ws: Any, conn: sqlite3.Connection, session: agent.Session) -> None:
        self.ws, self.conn, self.session = ws, conn, session
        self.up: Any = None
        self.handle = ""
        self.stop = False
        self.state = ""
        self.user_buf = ""
        self.ai_buf = ""
        self.turn_open = False  # the user's words of this turn are already recorded in session.messages
        self.date_note = ""
        self.n = 0
        self.events: list[dict[str, Any]] = []
        self.queued: list[str] = []  # typed text sent before Gemini's setup finished (e.g. the greeting request)

    async def send_user_text(self, txt: str) -> None:
        self.user_buf = ""
        self.close_ai_part()
        self.begin_turn(txt)
        await self.up.send(json.dumps({"realtimeInput": {"text": txt}}))

    # ---- to the browser
    async def send(self, obj: dict[str, Any]) -> None:
        try:
            await self.ws.send_text(json.dumps(obj, default=str))
        except Exception:
            self.stop = True

    async def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            await self.send({"type": "state", "state": state})

    def emit(self, ev: dict[str, Any]) -> None:  # agent.execute_tool's emit(): collected, flushed after the tool call
        if ev.get("type") != "say":  # Gemini speaks for itself; a "say" would double-speak
            self.events.append(ev)

    async def flush_events(self) -> None:
        evs, self.events = self.events, []
        for ev in evs:
            await self.send({"type": "agent_event", "event": ev})

    # ---- conversation bookkeeping (what agent.run_turn does at the start/end of a turn)
    def begin_turn(self, text: str) -> None:
        text = (text or "").strip()[:agent.MAX_USER_CHARS]
        if not text:
            return
        self.date_note = agent.begin_user_turn(self.session, text)
        self.session.acked = True  # no classic "Ji sir." acknowledgement exists in this mode
        self.turn_open = True

    async def close_user_part(self) -> None:
        """The model started to answer: the user's transcription is final."""
        if self.turn_open or not self.user_buf.strip():
            return
        text = self.user_buf.strip()
        self.user_buf = ""
        self.begin_turn(text)
        await self.send({"type": "user_text", "text": text, "final": True})

    def close_ai_part(self) -> None:
        said = self.ai_buf.strip()
        self.ai_buf = ""
        if said:
            self.session.messages.append({"role": "assistant", "content": said})

    # ---- tools
    async def run_tool(self, call: dict[str, Any]) -> dict[str, Any]:
        name = str(call.get("name") or "")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        self.n += 1
        try:
            async with self.session.lock:
                result = agent.execute_tool(self.conn, self.session, name, args, self.emit, self.n)
        except Exception:  # noqa: BLE001
            result = {"ok": False, "error": "that step failed, please try again"}
        s = self.session
        if s.lost_now:
            s.lost_now = False
            result = {"ok": False, "tell_user": "Sir, abhi mere paas koi task taiyar nahi hai. Kisko, kaun sa task aur kab tak, ek baar bata dijiye."}
        elif s.recap_now:
            s.recap_now = False
            result = {"ok": True, "tell_user": agent.recap_line(s.pending, s.turn)}
        if isinstance(result, dict) and self.date_note and "note" not in result:
            result = {**result, "note": self.date_note.strip()}
        text = json.dumps(result, default=str)
        if len(text) > 6000:
            result = {"ok": bool(result.get("ok", True)) if isinstance(result, dict) else True, "truncated": text[:5500]}
        await self.flush_events()
        return json.loads(json.dumps(result, default=str))

    async def handle_tool_call(self, tc: dict[str, Any]) -> None:
        await self.close_user_part()
        await self.set_state("thinking")
        responses = []
        for call in _g(tc, "functionCalls") or []:
            result = await self.run_tool(call)
            responses.append({"id": call.get("id"), "name": call.get("name"), "response": {"result": result}})
        if self.up is not None:
            await self.up.send(json.dumps({"toolResponse": {"functionResponses": responses}}))

    # ---- from Gemini
    async def handle_server(self, msg: dict[str, Any]) -> None:
        sc = _g(msg, "serverContent")
        if isinstance(sc, dict):
            it = _g(sc, "inputTranscription")
            if isinstance(it, dict) and it.get("text"):
                if self.turn_open:  # a new user utterance after an answered turn
                    self.turn_open = False
                    self.user_buf = ""
                self.user_buf += it["text"]
                await self.send({"type": "user_text", "text": self.user_buf.strip(), "final": False})
            ot = _g(sc, "outputTranscription")
            if isinstance(ot, dict) and ot.get("text"):
                await self.close_user_part()
                self.ai_buf += ot["text"]
                await self.send({"type": "ai_text", "text": ot["text"]})
            mt = _g(sc, "modelTurn")
            if isinstance(mt, dict):
                for part in mt.get("parts") or []:
                    inline = _g(part, "inlineData")
                    if isinstance(inline, dict) and inline.get("data"):
                        await self.close_user_part()
                        await self.set_state("speaking")
                        try:
                            await self.ws.send_bytes(base64.b64decode(inline["data"]))
                        except Exception:
                            self.stop = True
            if _g(sc, "interrupted"):
                self.close_ai_part()
                self.turn_open = False
                await self.send({"type": "interrupted"})
                await self.set_state("listening")
            if _g(sc, "turnComplete"):
                self.close_ai_part()
                self.turn_open = False
                await self.send({"type": "turn_complete"})
                await self.set_state("listening")
        tc = _g(msg, "toolCall")
        if isinstance(tc, dict):
            await self.handle_tool_call(tc)
        upd = _g(msg, "sessionResumptionUpdate")
        if isinstance(upd, dict) and _g(upd, "newHandle") and _g(upd, "resumable") is not False:
            self.handle = _g(upd, "newHandle")

    async def pump_upstream(self) -> bool:
        """Read Gemini until it closes or says goAway. True = the connection ended and may be resumed."""
        try:
            async for raw in self.up:
                try:
                    msg = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8", "ignore"))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if _g(msg, "goAway") is not None:
                    return True
                if msg.get("error"):
                    await self.send({"type": "error", "message": str(msg["error"])[:200]})
                    continue
                await self.handle_server(msg)
        except websockets.ConnectionClosed:
            pass
        return not self.stop

    # ---- from the browser
    async def pump_client(self) -> None:
        try:
            while not self.stop:
                m = await self.ws.receive()
                if m.get("type") == "websocket.disconnect":
                    break
                up = self.up
                data = m.get("bytes")
                if data is not None:
                    if up is not None:
                        await up.send(json.dumps({"realtimeInput": {"audio": {"data": base64.b64encode(data).decode(), "mimeType": "audio/pcm;rate=16000"}}}))
                    continue
                try:
                    obj = json.loads(m.get("text") or "")
                except ValueError:
                    continue
                kind = obj.get("type")
                if kind == "stop":
                    break
                if kind == "text" and str(obj.get("text") or "").strip():
                    if up is None:
                        self.queued.append(str(obj["text"]).strip())
                    else:
                        await self.send_user_text(str(obj["text"]).strip())
        except Exception:  # noqa: BLE001  (browser or Gemini side went away)
            pass
        self.stop = True

    async def main(self) -> None:
        prompt = build_prompt(self.conn)
        client = asyncio.create_task(self.pump_client())
        resumes = 0
        try:
            while not self.stop:
                try:
                    self.up, _model = await _open_upstream(prompt, self.handle)
                except Exception as e:  # noqa: BLE001
                    await self.send({"type": "error", "message": f"Voice service unavailable: {e}"[:240]})
                    break
                await self.set_state("listening")
                for txt in self.queued:
                    await self.send_user_text(txt)
                self.queued = []
                up_task = asyncio.create_task(self.pump_upstream())
                done, _ = await asyncio.wait({up_task, client}, return_when=asyncio.FIRST_COMPLETED)
                if client in done:
                    up_task.cancel()
                    break
                resumable = up_task.exception() is None and up_task.result()
                try:
                    await self.up.close()
                except Exception:
                    pass
                self.up = None
                resumes += 1
                if not resumable or self.stop or resumes > RESUME_LIMIT:
                    if not self.stop:
                        await self.send({"type": "error", "message": "Voice connection ended."})
                    break
        finally:
            client.cancel()
            if self.up is not None:
                try:
                    await self.up.close()
                except Exception:
                    pass
            self.close_ai_part()
            try:
                await self.ws.close()
            except Exception:
                pass


async def run(ws: Any, conn: sqlite3.Connection, session: agent.Session) -> None:
    await Live(ws, conn, session).main()
