"""Autorocket AI Agent sample: FastAPI app (API + the static demo UI). Run: uvicorn app.main:app"""
from __future__ import annotations

import base64

import asyncio
import json
import time
from collections import OrderedDict, defaultdict, deque
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import agent, config, db, ops, tools, voice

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
        "ai": bool(config.OPENAI_API_KEY()), "listen": bool(config.ASSEMBLYAI_API_KEY()),
        "model": config.OPENAI_MODEL(), "today": config.today_ist(), "admin": config.ADMIN_NAME,
        "voice": "sarvam" if config.SARVAM_API_KEY() else "elevenlabs" if (config.ELEVENLABS_API_KEY() and config.ELEVENLABS_VOICE_ID()) else "openai",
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


@app.get("/api/voice/token")
async def voice_token(request: Request) -> dict[str, Any]:
    limit(request, "voice", config.MAX_TOKENS_PER_DAY())
    res = await voice.make_session(_conn)
    if not res["ok"]:
        raise HTTPException(503, res["error"])
    return res


@app.post("/api/agent/message")
async def agent_message(request: Request, session: agent.Session = Depends(session_for)) -> StreamingResponse:
    limit(request, "agent", config.MAX_AGENT_CALLS_PER_DAY(), config.MAX_AGENT_CALLS_PER_MINUTE())
    body = await request.json()
    text = str(body.get("text") or "")
    queue: asyncio.Queue = asyncio.Queue()

    ended = {"v": False}

    async def worker() -> None:
        if session.lock.locked():
            session.cancel = True  # the user spoke again while the agent was still working: the old turn stops at its next step
        async with session.lock:
            session.cancel = False
            if await request.is_disconnected():  # the user already cut in again while this one waited: do not run a stale request
                ended["v"] = True
                queue.put_nowait({"type": "done"})
                return
            try:
                await agent.run_turn(_conn, session, text, queue.put_nowait, _llm_override["llm"])
            except Exception:  # never leave the screen hanging
                queue.put_nowait({"type": "error", "kind": "other", "message": "Something went wrong. Please try again."})
            finally:
                ended["v"] = True
                queue.put_nowait({"type": "done"})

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
        return {**res, "kind": "task"}


@app.post("/api/agent/stop")
async def agent_stop(request: Request, session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    """'Stop' / 'ruk' / 'cancel': the running work stops at its next step; with cancel_draft the prepared task is dropped too."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    session.cancel = True
    if body.get("cancel_draft"):
        session.draft = None
        session.presented_turn = None
        session.change = None
        session.change_turn = None
    return {"ok": True}


@app.post("/api/agent/cancel")
async def agent_cancel(session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    async with session.lock:
        session.draft = None
        session.presented_turn = None
        session.change = None
        session.change_turn = None
    return {"ok": True}


@app.post("/api/agent/reset")
async def agent_reset(session: agent.Session = Depends(session_for)) -> dict[str, bool]:
    async with session.lock:
        session.messages.clear()
        session.draft = None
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


async def _sarvam_tts(text: str) -> bytes | None:
    """Indian-language voice (Sarvam Bulbul): Hindi, English and Hinglish with an Indian accent; None if not set or it fails."""
    key = config.SARVAM_API_KEY()
    if not key:
        return None
    payload = {"text": text, "target_language_code": "hi-IN", "model": config.SARVAM_MODEL(), "speaker": config.SARVAM_SPEAKER(),
               "speech_sample_rate": 24000}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(config.SARVAM_URL(), headers={"api-subscription-key": key}, json=payload)
        if r.status_code != 200:
            return None
        return base64.b64decode(r.json()["audios"][0]) or None
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None


async def _eleven_tts(text: str) -> bytes | None:
    """One spoken line from ElevenLabs (same voice id, steady settings so the tone does not change); None if it is not set or fails."""
    key, voice = config.ELEVENLABS_API_KEY(), config.ELEVENLABS_VOICE_ID()
    if not key or not voice:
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


@app.post("/api/tts")
async def tts(request: Request) -> Response:
    limit(request, "tts", config.MAX_TTS_PER_DAY())
    body = await request.json()
    text = str(body.get("text") or "").strip()[:600]
    if not text:
        raise HTTPException(400, "empty")
    audio = await _sarvam_tts(text)
    if audio:
        return Response(audio, media_type="audio/wav")
    audio = await _eleven_tts(text)
    if audio:
        return Response(audio, media_type="audio/mpeg")
    key = config.OPENAI_API_KEY()
    if not key:
        raise HTTPException(503, "no key")
    payload = {"model": config.OPENAI_TTS_MODEL(), "voice": config.OPENAI_TTS_VOICE(), "input": text, "response_format": "mp3"}
    if payload["model"].startswith("gpt-4o"):
        payload["instructions"] = config.OPENAI_TTS_STYLE()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{config.OPENAI_BASE_URL()}/audio/speech", headers={"Authorization": f"Bearer {key}"},
                                  json=payload)
    except httpx.HTTPError:
        raise HTTPException(502, "tts unreachable")
    if r.status_code != 200:
        raise HTTPException(502, "tts failed")
    return Response(r.content, media_type="audio/mpeg")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
