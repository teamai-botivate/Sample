"""Autorocket AI Agent sample: FastAPI app (API + the static demo UI). Run: uvicorn app.main:app"""
from __future__ import annotations

import re
import base64

import asyncio
import websockets
import secrets
import json
import time
from collections import OrderedDict, defaultdict, deque
from pathlib import Path
from typing import Any

import httpx
from fastapi import WebSocket, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import gemini_live, sarvam, agent, config, db, ops, tools, voice

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
MAX_SESSIONS = 200

app = FastAPI(title="Autorocket AI Agent sample", docs_url=None, redoc_url=None, openapi_url=None)
_conn = db.connect()
db.init(_conn)
_sessions: "OrderedDict[str, agent.Session]" = OrderedDict()
_minute: dict[str, deque] = defaultdict(deque)
_day: dict[str, int] = defaultdict(int)
_day_key = {"d": config.today_ist()}
_llm_override: dict[str, Any] = {"llm": None}  # tests put a fake model here


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() or (request.client.host if request.client else "?"))


def limit(request: Request, bucket: str, per_day: int, per_minute: int | None = None) -> None:
    if _day_key["d"] != config.today_ist():
        _day.clear()
        _day_key["d"] = config.today_ist()
    ip = _ip(request)
    key = f"{bucket}:{ip}"
    if per_minute:
        q = _minute[key]
        now = time.time()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            raise HTTPException(429, "Too many requests, please slow down.")
        q.append(now)
    _day[key] += 1
    if _day[key] > per_day:
        raise HTTPException(429, "The daily demo limit is reached. Please try again tomorrow.")


def session_for(x_session: str = Header(default="")) -> agent.Session:
    sid = (x_session or "")[:64] or "anonymous"
    s = _sessions.get(sid)
    if s is None:
        s = agent.Session(id=sid)
        _sessions[sid] = s
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    _sessions.move_to_end(sid)
    return s


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.get("/api/status")
def status(request: Request) -> dict[str, Any]:
    return {
        "ai": bool(config.ai_key()), "listen": bool(config.ASSEMBLYAI_API_KEY()),
        "provider": config.LLM_PROVIDER(), "model": config.llm_model(), "today": config.today_ist(), "admin": config.ADMIN_NAME,
        "live_engine": "gemini" if (config.VOICE_ENGINE() == "gemini" and config.GEMINI_API_KEY()) else "classic",
        "voice": "sarvam" if sarvam.available() else "elevenlabs" if (config.ELEVENLABS_API_KEY() and config.ELEVENLABS_VOICE_ID()) else "openai",
    }


@app.get("/api/meta")
def meta() -> dict[str, Any]:
    return {"people": db.people(_conn), "departments": db.departments(_conn), "frequencies": list(tools.FREQUENCIES), "today": config.today_ist(),
            "holidays": db.rows(_conn, "SELECT date, name FROM holidays ORDER BY date"),
            "leaves": db.rows(_conn, "SELECT u.name, l.from_date, l.to_date FROM leaves l JOIN users u ON u.id = l.user_id")}


@app.get("/api/employees")
def get_employees(department_id: int | None = None) -> dict[str, Any]:
    return tools.list_employees(_conn, department_id=department_id)


@app.get("/api/employees/{employee_id}")
def get_employee(employee_id: int) -> dict[str, Any]:
    res = tools.employee_details(_conn, employee_id)
    if not res["ok"]:
        raise HTTPException(404, res["error"])
    return res


@app.get("/api/tasks")
def get_tasks(employee_id: int | None = None, status: str | None = None) -> dict[str, Any]:
    return {"tasks": db.tasks(_conn, employee_id, status if status in ("pending", "overdue", "done") else None, 100)}


@app.post("/api/tasks")
async def post_task(request: Request) -> dict[str, Any]:
    limit(request, "manual", 200)
    body = await request.json()
    check = tools.validate_task(_conn, body)
    if not check["ok"]:
        raise HTTPException(422, "; ".join(check["conflicts"] or [f"missing: {', '.join(check['missing'])}"]))
    res = tools.create_task(_conn, check["draft"], "manual")
    if not res["ok"]:
        raise HTTPException(422, res["error"])
    return res


@app.post("/api/reset")
def reset(request: Request) -> dict[str, bool]:
    limit(request, "reset", 20)
    db.seed(_conn)
    _sessions.clear()
    return {"ok": True}


_stt_tickets: dict[str, float] = {}
_live_tickets: dict[str, tuple[float, str]] = {}


@app.websocket("/ws/live")
async def live_ws(ws: WebSocket) -> None:
    """Browser <-> Gemini Live speech-to-speech (protocol in app/gemini_live.py)."""
    exp, sid = _live_tickets.pop(ws.query_params.get("t", ""), (0.0, ""))
    if exp < time.time():
        await ws.close(4003)
        return
    try:
        limit(ws, "live", config.MAX_AGENT_CALLS_PER_DAY())  # type: ignore[arg-type]
    except HTTPException:
        await ws.close(4029)
        return
    await ws.accept()
    await gemini_live.run(ws, _conn, session_for(sid))


@app.get("/api/voice/token")
async def voice_token(request: Request, engine: str = "", x_session: str = Header(default="")) -> dict[str, Any]:
    limit(request, "voice", config.MAX_TOKENS_PER_DAY())
    if engine == "gemini":
        if not config.GEMINI_API_KEY():
            raise HTTPException(503, "Gemini voice is not configured.")
        now = time.time()
        for t in [t for t, (exp, _s) in _live_tickets.items() if exp < now]:
            _live_tickets.pop(t, None)
        ticket = secrets.token_urlsafe(16)
        _live_tickets[ticket] = (now + 60, session_for(x_session).id)  # one use, one minute, bound to the page's agent session
        return {"ok": True, "engine": "gemini", "url": f"/ws/live?t={ticket}", "expires_in": 60}
    if sarvam.available() and engine != "assembly":
        now = time.time()
        for t in [t for t, exp in _stt_tickets.items() if exp < now]:
            _stt_tickets.pop(t, None)
        ticket = secrets.token_urlsafe(16)
        _stt_tickets[ticket] = now + 60  # one use, one minute: the listening socket is only for people who got it from here
        return {"ok": True, "engine": "sarvam", "url": f"/ws/stt?t={ticket}", "expires_in": 60}
    res = await voice.make_session(_conn)
    if not res["ok"]:
        raise HTTPException(503, res["error"])
    return {**res, "engine": "assemblyai"}


@app.websocket("/ws/stt")
async def stt_ws(ws: WebSocket) -> None:
    """Browser <-> Sarvam live listening. The browser sends 16 kHz PCM; this server adds the key and passes Sarvam's events back."""
    ticket = ws.query_params.get("t", "")
    if _stt_tickets.pop(ticket, 0) < time.time():
        await ws.close(4003)
        return
    await ws.accept()
    up = None
    first = ""
    url = voice.sarvam_url(_conn)
    for key in sarvam.ordered():
        conn = None
        try:
            conn = await websockets.connect(url, additional_headers={"API-SUBSCRIPTION-KEY": key}, open_timeout=8, max_size=2**20)
            first = await asyncio.wait_for(conn.recv(), 8)  # a bad key is only reported after connecting: the first message tells
            first = first if isinstance(first, str) else first.decode("utf-8", "ignore")
            try:
                ev = json.loads(first)
            except ValueError:
                ev = {}
            if ev.get("event") == "error":
                if ev.get("code") in ("invalid_subscription_key", "quota_exceeded", "rate_limit") or ev.get("status_code") in (401, 402, 403, 429):
                    sarvam.mark_bad(key)
                await conn.close()
                continue
            up = conn
            break
        except websockets.exceptions.InvalidStatus as exc:
            if exc.response.status_code in (401, 402, 403, 429):
                sarvam.mark_bad(key)
        except websockets.exceptions.ConnectionClosed as exc:
            if getattr(exc, "rcvd", None) and exc.rcvd.code == 1003:
                sarvam.mark_bad(key)  # invalid key / rate limit / no credit
        except Exception:
            pass
    if up is None:
        await ws.close(4001)  # the browser then switches to the other listening service
        return
    await ws.send_text(first)

    async def to_sarvam() -> None:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if m.get("bytes"):
                await up.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(m["bytes"]).decode()}))
            elif m.get("text") is not None:
                break  # any text from the browser means: finish
        await up.send(json.dumps({"event": "end"}))

    async def to_browser() -> None:
        async for m in up:
            await ws.send_text(m if isinstance(m, str) else m.decode("utf-8", "ignore"))

    tasks = [asyncio.create_task(to_sarvam()), asyncio.create_task(to_browser())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        try:
            await up.close()
        except Exception:
            pass
        try:
            await ws.close()
        except Exception:
            pass


@app.post("/api/agent/message")
async def agent_message(request: Request, session: agent.Session = Depends(session_for)) -> StreamingResponse:
    limit(request, "agent", config.MAX_AGENT_CALLS_PER_DAY(), config.MAX_AGENT_CALLS_PER_MINUTE())
    body = await request.json()
    text = str(body.get("text") or "")
    queue: asyncio.Queue = asyncio.Queue()

    ended = {"v": False}
    acked = bool(body.get("acked"))

    async def worker() -> None:
        if session.lock.locked():
            session.cancel = True  # the user spoke again while the agent was still working: the old turn stops at its next step
        async with session.lock:
            session.cancel = False
            session.acked = acked
            if await request.is_disconnected():  # the user already cut in again while this one waited: do not run a stale request
                ended["v"] = True
                queue.put_nowait({"type": "done"})
                return
            t0 = time.time()
            marks: dict[str, float] = {}

            def emit(ev: dict[str, Any]) -> None:
                if ev.get("type") == "say" and "first_say" not in marks:
                    marks["first_say"] = time.time() - t0
                queue.put_nowait(ev)

            try:
                await agent.run_turn(_conn, session, text, emit, _llm_override["llm"])
            except Exception:  # never leave the screen hanging
                queue.put_nowait({"type": "error", "kind": "other", "message": "Something went wrong. Please try again."})
            finally:
                ended["v"] = True
                queue.put_nowait({"type": "done"})
                print(f"agent turn: first words after {marks.get('first_say', -1):.1f}s, finished after {time.time() - t0:.1f}s (provider {config.LLM_PROVIDER()}, model {config.llm_model()})", flush=True)

    task = asyncio.create_task(worker())

    async def stream():
        try:
            while True:
                ev = await queue.get()
                yield f"data: {json.dumps(ev, default=str)}\n\n"
                if ev.get("type") == "done":
                    break
        finally:
            if not ended["v"]:
                session.cancel = True  # the screen went away (or the user cut in): stop at the next step
            if not task.done():
                await task

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/agent/confirm")
async def agent_confirm(session: agent.Session = Depends(session_for)) -> dict[str, Any]:
    async with session.lock:
        events: list[dict[str, Any]] = []
        if session.change:
            res = agent.apply_change_now(_conn, session, "agent-click", events.append)
            if not res["ok"]:
                raise HTTPException(422, res["error"])
            session.messages.append({"role": "user", "content": "[The user pressed Confirm. The change was saved.]"})
            session.messages.append({"role": "assistant", "content": "Done, the change is saved."})
            return {**res, "kind": "change"}
        res = agent.create_now(_conn, session, "agent-click", events.append)
        if not res["ok"]:
            raise HTTPException(422, res["error"])
        session.messages.append({"role": "user", "content": "[The user pressed Confirm. The task was created.]"})
        session.messages.append({"role": "assistant", "content": "Done, the task is created."})
        return {**res, "kind": "task", "created": res.get("created_tasks", [])}


@app.post("/api/agent/stop")
async def agent_stop(request: Request, session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    """'Stop' / 'ruk' / 'cancel': the running work stops at its next step; with cancel_draft the prepared task is dropped too."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    session.cancel = True
    if body.get("cancel_draft"):
        agent._finish_request(session)
        session.pending = []
        session.presented_turn = None
        session.change = None
        session.change_turn = None
    return {"ok": True}


@app.post("/api/agent/cancel")
async def agent_cancel(session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    async with session.lock:
        agent._finish_request(session)
        session.pending = []
        session.presented_turn = None
        session.change = None
        session.change_turn = None
    return {"ok": True}


@app.post("/api/agent/reset")
async def agent_reset(session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    async with session.lock:
        session.messages.clear()
        session.pending = []
        session.presented_turn = None
        session.change = None
        session.change_turn = None
        session.turn = 0
    return {"ok": True}


@app.get("/api/departments")
def get_departments() -> dict[str, Any]:
    rows = db.rows(_conn, "SELECT d.id, d.name, (SELECT COUNT(*) FROM users u WHERE u.department_id = d.id AND u.active = 1) AS people, "
                          "(SELECT COUNT(*) FROM tasks t WHERE t.department_id = d.id AND t.deleted = 0 AND t.status != 'done') AS open_tasks FROM departments d WHERE d.active = 1 ORDER BY d.name")
    return {"departments": rows}


@app.get("/api/leaves")
def get_leaves(employee_id: int | None = None, date: str | None = None, all: bool = False) -> dict[str, Any]:
    return tools.list_leaves(_conn, employee_id, date, upcoming=not all)


@app.get("/api/calendar")
def get_calendar() -> dict[str, Any]:
    return tools.list_holidays(_conn)


@app.get("/api/changes")
def get_changes() -> dict[str, Any]:
    return {"changes": ops.history(_conn, 15)}


@app.post("/api/ops/preview")
async def ops_preview(request: Request) -> dict[str, Any]:
    """What a change would do (the screen shows it in a confirm box). Nothing is written."""
    body = await request.json()
    plan = ops.propose(_conn, str(body.get("action") or ""), body.get("params") if isinstance(body.get("params"), dict) else {})
    return {"ok": plan.ok, "title": plan["title"], "rows": plan["rows"], "warnings": plan["warnings"], "conflicts": plan["conflicts"], "missing": plan["missing"], "danger": plan["danger"]}


@app.post("/api/ops")
async def ops_apply(request: Request) -> dict[str, Any]:
    """The same changes the agent can make, for the buttons on the screen (the person pressing the button is the approval)."""
    limit(request, "ops", 400)
    body = await request.json()
    res = ops.apply(_conn, str(body.get("action") or ""), body.get("params") if isinstance(body.get("params"), dict) else {}, via="manual")
    if not res["ok"]:
        raise HTTPException(422, res["error"])
    return res


_DAYS = {"Mon": "Monday", "Tue": "Tuesday", "Tues": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday", "Thur": "Thursday", "Thurs": "Thursday", "Fri": "Friday", "Sat": "Saturday", "Sun": "Sunday"}
_MONTHS = {"Jan": "January", "Feb": "February", "Mar": "March", "Apr": "April", "Jun": "June", "Jul": "July", "Aug": "August", "Sep": "September", "Sept": "September", "Oct": "October", "Nov": "November", "Dec": "December"}


def speakable(text: str) -> str:
    """What the voice should say: short day and month names are spelled out ('Thu' would be read as the Hindi word 'thu')."""
    text = re.sub(r"\b(" + "|".join(_DAYS) + r")\b(?=[,.]?\s+\d)", lambda m: _DAYS[m.group(1)], text)
    text = re.sub(r"(?<=\d )(" + "|".join(_MONTHS) + r")\b", lambda m: _MONTHS[m.group(1)], text)
    return text


_tts_cache: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()  # repeated short lines ("Ji sir.", greetings) are made once
_translit_cache: "OrderedDict[str, str]" = OrderedDict()  # Roman Hinglish -> Devanagari, cached


async def _devanagari(text: str) -> str:
    """The Hindi voice reads Devanagari far better than Roman Hinglish, so transliterate for the voice only (the screen keeps
    the Roman text). Cached; returns the input unchanged on any failure, when disabled, or when there is no Latin text."""
    if not config.TTS_TRANSLITERATE() or not re.search(r"[A-Za-z]", text):
        return text
    if text in _translit_cache:
        return _translit_cache[text]
    payload = {"input": text, "source_language_code": "en-IN", "target_language_code": "hi-IN"}
    for key in sarvam.ordered():
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(config.SARVAM_TRANSLITERATE_URL(), headers={"api-subscription-key": key}, json=payload)
            if r.status_code == 200:
                out = str((r.json() or {}).get("transliterated_text") or "").strip()
                if out:
                    _translit_cache[text] = out
                    while len(_translit_cache) > 500:
                        _translit_cache.popitem(last=False)
                    return out
                return text
            if r.status_code in (401, 402, 403, 429):
                sarvam.mark_bad(key)  # no credit / rate limit / invalid: use the next key
        except (httpx.HTTPError, ValueError, KeyError):
            continue
    return text


async def _sarvam_tts(text: str) -> bytes | None:
    """Indian-language voice (Sarvam Bulbul): Hindi, English and Hinglish with an Indian accent. Tries the keys of the pool in turn."""
    spoken = await _devanagari(text)
    for key in sarvam.ordered():
        payload = {"text": spoken, "target_language_code": "hi-IN", "model": config.SARVAM_MODEL(), "speaker": config.SARVAM_SPEAKER(),
                   "speech_sample_rate": 24000, "temperature": config.SARVAM_TEMPERATURE(), "output_audio_codec": "mp3"}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(config.SARVAM_URL(), headers={"api-subscription-key": key}, json=payload)
            if r.status_code == 200:
                return base64.b64decode(r.json()["audios"][0]) or None
            if r.status_code in (401, 402, 403, 429):
                sarvam.mark_bad(key)  # no credit / rate limit / invalid: use the next key
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            continue
    return None


async def _eleven_tts(text: str) -> bytes | None:
    """One spoken line from ElevenLabs (same voice id, steady settings so the tone does not change); None if it is not set or fails."""
    key, voice = config.ELEVENLABS_API_KEY(), config.ELEVENLABS_VOICE_ID()
    if not key or not voice or config.env("ELEVENLABS_ENABLED") != "1":  # off unless asked: it can be a different (female) voice and the free plan refuses it anyway
        return None
    payload = {"text": text, "model_id": config.ELEVENLABS_MODEL(),
               "voice_settings": {"stability": 0.6, "similarity_boost": 0.8, "style": 0.0, "use_speaker_boost": True}}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{config.ELEVENLABS_URL()}/text-to-speech/{voice}", params={"output_format": "mp3_44100_64"},
                                  headers={"xi-api-key": key, "Accept": "audio/mpeg"}, json=payload)
    except httpx.HTTPError:
        return None
    return r.content if r.status_code == 200 and r.content else None


def _remember(text: str, data: bytes, kind: str) -> None:
    if len(text) <= 120:
        _tts_cache[text] = (data, kind)
        while len(_tts_cache) > 300:
            _tts_cache.popitem(last=False)


async def _tts_full(text: str) -> tuple[bytes, str]:
    """The whole audio of one line: cache, then Sarvam, then ElevenLabs, then OpenAI."""
    if text in _tts_cache:
        return _tts_cache[text]
    audio = await _sarvam_tts(text)
    if audio:
        _remember(text, audio, "audio/mpeg")
        return audio, "audio/mpeg"
    audio = await _eleven_tts(text)
    if audio:
        return audio, "audio/mpeg"
    key = config.OPENAI_API_KEY()
    if not key:
        raise HTTPException(503, "no key")
    payload = {"model": config.OPENAI_TTS_MODEL(), "voice": config.OPENAI_TTS_VOICE(), "input": text, "response_format": "mp3"}
    if payload["model"].startswith("gpt-4o"):
        payload["instructions"] = config.OPENAI_TTS_STYLE()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{config.OPENAI_BASE_URL()}/audio/speech", headers={"Authorization": f"Bearer {key}"}, json=payload)
    except httpx.HTTPError:
        raise HTTPException(502, "tts unreachable")
    if r.status_code != 200:
        raise HTTPException(502, "tts failed")
    return r.content, "audio/mpeg"


@app.post("/api/tts")
async def tts(request: Request) -> Response:
    limit(request, "tts", config.MAX_TTS_PER_DAY())
    body = await request.json()
    text = str(body.get("text") or "").strip()[:600]
    if not text:
        raise HTTPException(400, "empty")
    data, kind = await _tts_full(speakable(text))
    return Response(data, media_type=kind)


@app.get("/api/tts/stream")
async def tts_stream(request: Request, text: str = "") -> Response:
    """The voice while it is still being made: the browser starts playing after the first bytes (about 0.6 s) instead of waiting for the
    whole sentence. Falls back to the whole-clip path when the streaming voice is not available."""
    limit(request, "tts", config.MAX_TTS_PER_DAY())
    text = speakable(text.strip()[:600])
    if not text:
        raise HTTPException(400, "empty")
    if text in _tts_cache:
        data, kind = _tts_cache[text]
        return Response(data, media_type=kind)
    spoken = await _devanagari(text)
    for key in sarvam.ordered():
        client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10))
        try:
            req = client.build_request("POST", config.SARVAM_URL() + "/stream", headers={"api-subscription-key": key},
                                       json={"text": spoken, "target_language_code": "hi-IN", "model": config.SARVAM_MODEL(),
                                             "speaker": config.SARVAM_SPEAKER(), "speech_sample_rate": 24000, "output_audio_codec": "mp3",
                                             "temperature": config.SARVAM_TEMPERATURE()})
            resp = await client.send(req, stream=True)
        except httpx.HTTPError:
            await client.aclose()
            continue
        if resp.status_code != 200:
            if resp.status_code in (401, 402, 403, 429):
                sarvam.mark_bad(key)
            await resp.aclose()
            await client.aclose()
            continue

        async def body(resp=resp, client=client):
            chunks: list[bytes] = []
            try:
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    yield chunk
                _remember(text, b"".join(chunks), "audio/mpeg")
            finally:
                await resp.aclose()
                await client.aclose()

        return StreamingResponse(body(), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    data, kind = await _tts_full(text)
    return Response(data, media_type=kind)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
