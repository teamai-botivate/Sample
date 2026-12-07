"""AssemblyAI live listening. The browser talks to AssemblyAI directly; this server only hands out a short-lived token
(the real key never reaches the browser) and the names to listen for."""
from __future__ import annotations

import json
import sqlite3
from typing import Any
from urllib.parse import urlencode

import httpx

from . import config, db, sarvam

TOKEN_SECONDS = 300


def keyterms(conn: sqlite3.Connection) -> list[str]:
    terms: list[str] = []
    for p in db.people(conn):
        terms.append(p["name"])
    terms += [d["name"] for d in db.departments(conn)]
    terms += ["task", "assign", "leave", "holiday", "deadline", "pending", "department", "reassign", "Satyendra", "Autorocket", "weekly off", "kal tak", "parso"]
    seen, out = set(), []
    for t in terms:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:100]


async def make_session(conn: sqlite3.Connection) -> dict[str, Any]:
    key = config.ASSEMBLYAI_API_KEY()
    if not key:
        return {"ok": False, "error": "The listening key (AssemblyAI) is not set on this server."}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(config.ASSEMBLYAI_TOKEN_URL(), params={"expires_in_seconds": TOKEN_SECONDS}, headers={"Authorization": key})
    except httpx.HTTPError:
        return {"ok": False, "error": "Could not reach the listening service."}
    if resp.status_code != 200:
        return {"ok": False, "error": "The listening service refused the key." if resp.status_code in (401, 403) else "The listening service is not available."}
    try:
        token = resp.json()["token"]
    except (KeyError, ValueError):
        return {"ok": False, "error": "The listening service gave an unreadable answer."}
    params = {
        "sample_rate": 16000, "encoding": "pcm_s16le", "speech_model": config.SPEECH_MODEL(), "format_turns": "true",
        "keyterms_prompt": json.dumps(keyterms(conn)), "token": token,
        # wait a little longer before deciding the speaker has finished (people pause in the middle of a sentence)
        "min_end_of_turn_silence_when_confident": 450, "max_turn_silence": 2000, "end_of_turn_confidence_threshold": 0.6,
    }
    return {"ok": True, "url": f"{config.ASSEMBLYAI_WS_URL()}?{urlencode(params)}", "expires_in": TOKEN_SECONDS}


def sarvam_url(conn: sqlite3.Connection) -> str:
    """The Sarvam live-listening address (the server keeps the key; the browser talks to /ws/stt on this server)."""
    terms = [t for t in keyterms(conn) if len(t) <= 64][:50]
    params = {"language_code": "hi-IN", "stream_type": "fast", "mode": "codemix", "silence_duration_ms": 350, "sample_rate": 16000,
              "keyterms": json.dumps(terms)}
    return f"{config.SARVAM_STT_URL()}?{urlencode(params)}"
