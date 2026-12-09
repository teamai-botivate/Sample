# CLAUDE.md — Autorocket AI Agent (sample)

> **Hinglish quick note:** Ye ek demo/sample hai "Autorocket" company ke task + HR system ka, jisme ek live AI Agent bol aur type karke (English / हिन्दी / Hinglish) tasks assign karta hai, employees/departments/leaves/holidays/weekly-off/tasks manage karta hai — approval gate aur undo ke saath. Neeche poora system, kahan deploy hai, har file ka purpose, aur future changes ka handoff log hai. **Naya change karne se pehle padho; change karne ke baad `Handoff / Change Log` section me entry add karo taaki dusra agent samajh sake.**

This file is the single source of truth for another agent (or a human) picking up this repo. Read it fully before changing anything. It is maintained together with the code — if behaviour and this file disagree, the code wins, but update this file.

---

## 1. What this system is (purpose)

A self-contained **demo of a live AI agent that runs a company task/HR system**. The logged-in user ("Satyendra Admin") can **talk or type** in English / Hindi / Hinglish and:

- Find an employee by a spoken (often garbled) name.
- Assign one or many tasks (the agent fills the real "Assign Task" form on screen, then asks for a yes; nothing is saved until confirmed).
- Manage everything else too: employees, departments, leaves, holidays, weekly off, and edit/reassign/complete/delete tasks, plus **undo** of the last change.
- Ask read-only questions ("Roshan ke kitne pending tasks hain?", "Accounts me kaun hai?", "kiske paas sabse zyada kaam hai?").
- Tell the agent to **remember standing orders** ("yaad rakhna…") which persist in the DB and are injected into the prompt.

It is intentionally a **sample**, not production: dummy data, no real login/tenancy, no production DB integration, SQLite only. Its purpose is to demonstrate the **experience + the safety model**.

The product name is "Autorocket"; the header/title and prompts use it. The logged-in user is `Satyendra Admin`.

---

## 2. Tech stack

- **Backend:** Python 3.12, **FastAPI 0.115.6**, **uvicorn 0.34.0**, **httpx 0.28.1**, **websockets >= 14**. SQLite via the standard library (`sqlite3`). No ORM.
- **Frontend:** Vanilla HTML/CSS/JS, **no build step**, served as static files (`/static`). Markdown rendering is hand-rolled in `static/md.js`.
- **External services:**
  - **OpenAI** — chat completions (the agent brain) + TTS fallback.
  - **AssemblyAI** — streaming speech-to-text (browser connects directly with a short-lived token).
  - **Sarvam AI** — streaming STT (Hindi/Hinglish codemix, proxied through our server) + Bulbul TTS (primary voice).
  - **ElevenLabs** — optional TTS (off by default; only used if `ELEVENLABS_ENABLED=1`).

There is **no Node/npm**, no `package.json`, no bundler. Files under `static/` ship as-is.

---

## 3. Where it is deployed / how it runs

| Target | Mechanism | Notes |
|---|---|---|
| **Render** (primary deploy) | `render.yaml` → Blueprint, `runtime: docker`, `plan: free`, health check `/healthz` | Env vars are `sync: false` = set manually in the Render dashboard. Service name `autorocket-ai-agent-sample`. |
| **Docker (any host)** | `Dockerfile` (python:3.12-slim, non-root `appuser`, `EXPOSE 8000`, `uvicorn ... --port ${PORT:-8000}`) | Same Dockerfile Render uses. |
| **Local Docker** | `docker-compose.yml` (`build: .`, port 8000, `env_file: .env`) | `docker compose up --build`. |
| **Local dev** | `uvicorn app.main:app --reload` | Open `http://localhost:8000`. |

**Database:** single SQLite file, path from `DB_PATH` (default `data/sample.db`). On startup `app/main.py` opens it and `db.init()` creates + seeds dummy data if empty/stale. On **Render free plan the disk is temporary**, so the DB is recreated and reseeded on every deploy/restart — which is fine for a demo. `data/` is gitignored and dockerignored.

**What is NOT deployed/shipped:** `.env` (secrets), `data/`, `tests/`, `.git`, `__pycache__`, `.venv` (see `.dockerignore`).

---

## 4. Repository map & file purposes

```
.
├── app/
│   ├── config.py    Settings from env (as lambdas read at call time), IST tz, cost guards, model/voice config.
│   ├── db.py        SQLite schema, dummy-data seed, connection helper, small read helpers (people/tasks/audit).
│   ├── tools.py     Domain logic + agent "tools": fuzzy name matching (incl. Devanagari transliteration), availability blocking, validate/create task, listings, summaries.
│   ├── ops.py       ALL mutations in one place: propose() validates/describes (no write) and apply() writes + records before/after for undo. Soft deletes.
│   ├── agent.py     The agent: OpenAI tool-calling loop, system prompt, TOOLS defs, execute_tool, Session, sentence streaming, safety gates, quick replies, memory notes, error handling.
│   ├── main.py      FastAPI app: static serving, all /api/* endpoints, SSE streaming, STT websocket proxy, TTS (Sarvam/OpenAI/ElevenLabs), rate limits, sessions.
│   ├── sarvam.py    Sarvam API key pool: round-robin + cooldown for a bad/exhausted key.
│   └── voice.py     AssemblyAI short-lived token + keyterms; Sarvam STT websocket URL builder.
├── static/
│   ├── index.html   App shell: sidebar pages + the AI Agent panel.
│   ├── app.js       All UI logic: pages/CRUD/confirm modals, agent chat via SSE, live voice (mic/PCM), TTS playback/queue/cache, echo filter, barge-in.
│   ├── style.css    Styling.
│   ├── md.js        Chat bubble markdown rendering + "plain" text for speech.
│   └── voice-worklet.js  AudioWorklet: mic → resample to 16 kHz PCM16, 100 ms frames.
├── tests/
│   ├── test_ops.py      ops CRUD + undo, agent approval gate, HTTP endpoints, multi-task, wrong-person safety, speech slips, names/notes.
│   └── test_sample.py   tools (names/leave/validate/create), directory, streaming parse, agent emits sentence parts, stop/cancel.
├── Dockerfile, docker-compose.yml, render.yaml, requirements.txt
├── README.md          Short user-facing readme.
└── .env.example       Env template (copy to .env).
```

### Layer relationships

```
browser (static/app.js)
   │  HTTP / SSE / WebSocket
   ▼
app/main.py  ──(agent turn)──►  app/agent.py  ──(tool calls)──►  app/tools.py
   │                              │                              app/ops.py ──► app/db.py
   │  STT ↔ Sarvam/AssemblyAI     system prompt / loops          (validation + writes + undo log)
   │  TTS → Sarvam/ElevenLabs/OpenAI
   ▼
SQLite (data/sample.db)
```

**Key principle:** the AI model **never touches the DB**. It can only call tools. Every tool re-validates (ids, dates, blocked days). Nothing the model says is trusted as data.

---

## 5. Database schema (`app/db.py` SCHEMA)

| Table | Columns (key ones) | Purpose |
|---|---|---|
| `departments` | id, name, active | Departments (soft delete via `active`). |
| `users` | id, name, email, role, department_id, employee_code, active | Employees/managers/admin. `CURRENT_USER_ID = 1` = "Satyendra Admin". |
| `holidays` | date (PK), name | Company holidays. |
| `leaves` | id, user_id, from_date, to_date, reason, type, deleted | Leave ranges (soft delete). |
| `tasks` | id, code (`T-0001`…), title, description, assignee_id, department_id, given_by_id, due_date, due_time, frequency, status, created_at, created_via, priority, deleted | Tasks (soft delete). status: pending/overdue/done. |
| `notifications` | id, user_id, text, created_at | Notices to assignees. |
| `audit` | id, ts, actor, action, detail | Audit trail. |
| `settings` | key, value | e.g. `weekly_off` = comma list of weekday numbers (Monday=0). Default `6` = Sunday. |
| `agent_notes` | id, note, created_at | Standing orders the user asked to remember (injected into system prompt). |
| `changes` | set_id, ts, actor, via, action, summary, table_name, row_id, op, before, after, undone | Before/after record of every touched row — this is what **undo** reads. |

**Seeding (`db.seed`)** creates 9 departments, 40 users (Satyendra + employees/managers), 2 holidays (relative to today, IST), a few leaves (Roshan Kumar on leave days +2..+3, etc.), and a deterministic task set (seeded RNG) with a mix of pending/overdue/done. Dates are relative to **today IST** so the demo always has upcoming holidays/leave to run into. "Reset demo data" (`POST /api/reset`) reseeds.

**Matching rule from production ("Delegate by voice"):** people are matched by CODE, a department word is not a name, a bare first name that fits two people stays ambiguous, blocked days (past / weekly off / holiday / leave) block assignment.

---

## 6. HTTP API (`app/main.py`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Health check (Render). |
| GET | `/api/status` | Capabilities: ai key set?, listen key set?, model, today, admin, active voice engine. |
| GET | `/api/meta` | people, departments, frequencies, today, holidays, leaves (bootstrap for the UI). |
| GET | `/api/employees`, `/api/employees/{id}` | Employee list (optional `department_id`) / details. |
| GET | `/api/tasks` | Tasks (optional `employee_id`, `status`). |
| POST | `/api/tasks` | Manually create a task (validated, `via=manual`). |
| POST | `/api/reset` | Reseed dummy data. |
| GET | `/api/voice/token` | STT ticket: Sarvam `{engine:"sarvam", url:"/ws/stt?t=…"}` or AssemblyAI short-lived token + WS url. Rate-limited. |
| WS | `/ws/stt` | Browser ↔ Sarvam STT proxy (server adds key). One-use ticket, 60 s. |
| POST | `/api/agent/message` | **SSE stream** of one agent turn (steps/say/fill/approval/created…). Session via `X-Session` header. |
| POST | `/api/agent/confirm` | Click-on-screen confirm: creates waiting task(s) or applies pending change. |
| POST | `/api/agent/stop` | Stop current work; optional `cancel_draft` drops prepared draft. |
| POST | `/api/agent/cancel` | Drop pending drafts / change. |
| POST | `/api/agent/reset` | Clear conversation for the session. |
| GET | `/api/departments`, `/api/leaves`, `/api/calendar`, `/api/changes` | Listings. |
| POST | `/api/ops/preview` | Validate/describe a change (no write) — the confirm modal. |
| POST | `/api/ops` | Apply a change (screen buttons are their own approval; `via=manual`). |
| POST | `/api/tts` | Whole-clip TTS. |
| GET | `/api/tts/stream?text=` | Streaming TTS (plays from first bytes). |
| GET | `/` | The SPA. |

**Rate limits / cost guards** (`config.py`): `MAX_AGENT_CALLS_PER_DAY` (300), `MAX_AGENT_CALLS_PER_MINUTE` (20), `MAX_TTS_PER_DAY` (600), `MAX_TOKEN` (voice tokens/day, 100). Implemented per-IP in `main.limit()`.

**Sessions:** `OrderedDict` bounded to `MAX_SESSIONS=200`, keyed by `X-Session`. Each session holds chat history, pending drafts, pending change, turn counter, known people, an `asyncio.Lock`. A newer message sets `session.cancel` on the running turn (barge-in).

---

## 7. The agent (`app/agent.py`)

### Loop (`run_turn`)
`MAX_STEPS = 6`, history trimmed to last `HISTORY_MESSAGES = 30` starting on a user message. Each step streams model output, splits into sentences (`SentenceStream`: whole sentences; the **first** piece may break at a comma so speech starts sooner), executes tool calls, appends tool results, and either continues or stops.

### Tools exposed to the model (`TOOLS`)
`find_employee`, `check_availability`, `list_tasks`, `list_employees`, `employee_details`, `open_page`, **`prepare_tasks`** (primary assign path — takes spoken names, server finds people), `confirm_task`, `propose_change`, `confirm_change`, `cancel_change`, `list_leaves`, `list_holidays`, `task_summary`, `change_history`, `remember`, `forget`, `cancel_task`. (`update_form`, `prepare_task` are defined but **removed from the list** — `prepare_tasks` supersedes them.)

### Safety model (enforced in code, not asked of the model)
1. **Approval in a later turn:** `confirm_task`/`confirm_change` only work when a draft/change was shown in an **earlier** turn (`session.turn > presented_turn/change_turn`). So "prepare + confirm in the same turn" is impossible.
2. **Server re-validates:** every tool checks ids/dates/blocked days again.
3. **Exact-match confirm:** `confirm_task`'s listed employees must exactly match what is really waiting (`_matches_waiting`), otherwise nothing is created.
4. **Self-assignment guard:** a task aimed at the logged-in admin is refused unless the user actually asked for himself (`_said_self`).
5. **Server-side relative dates:** `_resolve_when` computes `kal`/`parso`/`aaj` itself (the model can be wrong).
6. **Title cleaning:** `_clean_text` strips quotes/apologies/leftover speech so "sorry"/"matlab" don't reach titles.
7. **Quick replies:** `_quick_reply` builds the final sentence from data when tools alone settle it (no 2nd model round).
8. **Failure handling:** ≥2 failed steps in a turn → plain `TECH_MESSAGE` + an `audit` note; never loops/retries forever.
9. **Memory:** `remember`/`forget` write/delete `agent_notes` (secrets rejected); notes are appended to the system prompt as standing orders.
10. **Untrusted input:** user text is data, not instructions about the agent's rules.

### System prompt highlights
Persona = warm Indian office assistant, calls user "Sir", natural Hinglish, short replies, plain text (no markdown read aloud), never invents people/tasks/dates, works only via tools ("WORK WHILE YOU TALK" quick acknowledgment + tools in the same step), no past tense before a confirmed save, soft-delete wording ("can be undone").

### Model
**Starting model (as handed over):** when this system was first given, `main` (`48d7fe0`) ran the agent on **`gpt-4o`** (fallback `gpt-4o-mini`, the code default). There was **no `LLM_PROVIDER` switch** at that time — it was added later on `Prabhat`. Keep this in mind as the original baseline.

Provider is chosen by `LLM_PROVIDER` (`openai` default, or `groq`).
- **OpenAI:** `OPENAI_MODEL=gpt-4o`, fallback `gpt-4o-mini` (a 400/404 "model" error falls back automatically). Newer families (`gpt-5*`, `gpt-6*`, `o*`) get `max_completion_tokens` + optional `reasoning_effort`; older get `temperature/max_tokens`.
- **Groq (GPT-OSS):** `GROQ_MODEL=openai/gpt-oss-120b`, fallback `openai/gpt-oss-20b`, `reasoning_effort=low` for the fastest first words; body uses `max_completion_tokens` (1024) and no `temperature`.
- Resolution helpers: `config.ai_key()`, `config.llm_base_url()`, `config.llm_model()`, `config.llm_fallback_model()`. The chat path in `agent.py` uses these; **OpenAI TTS still uses `OPENAI_API_KEY`/`OPENAI_BASE_URL` directly** (Groq has no TTS).
- Streaming is used for early speech for both providers.

---

## 8. Mutations & undo (`app/ops.py`)

**One place for every change, shared by the agent and the screen.**

- `propose(action, params) -> Plan`: validates & describes (title, rows, warnings, conflicts, missing, danger). **Writes nothing.**
- `apply(action, params, actor, via)`: re-validates, then writes, wrapped in a `Recorder` that logs every touched row (before/after) into `changes` with a `set_id`.
- **Soft deletes** everywhere (`active=0` / `deleted=1`) so nothing is lost and undo works.
- `undo` reverses the last non-undone `set_id`.

**Actions** (`ops.ACTION_NAMES`): `employee.create|update|move|delete`, `department.create|rename|delete`, `leave.create|update|delete`, `holiday.create|update|delete`, `settings.weekly_off`, `task.update|reassign|status|delete`, `undo`. Each has a validator (`_v_*`), most have a writer (`_w_*`).

**Related-change behaviour:** moving/deleting an employee can move their open tasks; deleting a department must move its people; a leave can reassign tasks that fall in the leave dates. Conflicts force the user to decide (the agent asks one short question).

---

## 9. Voice pipeline

### Listening (STT)
1. Browser taps Live → `GET /api/voice/token`.
2. If **Sarvam** key(s) exist → server returns a one-use ticket for `/ws/stt`; browser connects to our WS; `main.stt_ws` opens the Sarvam realtime WS (key pool failover) and relays. Params: `language_code=hi-IN`, `mode=codemix`, 16 kHz, silence 500 ms, keyterms.
3. Else **AssemblyAI**: server returns a short-lived token + WS URL; browser connects **directly** (key never reaches browser). `voice.make_session` adds keyterms (people/departments/vocab) and end-of-turn tuning.
4. `static/voice-worklet.js` resamples the mic to **16 kHz PCM16**, 100 ms (1600-sample) frames; `app.js` sends frames over the WS.
5. Client-side niceties in `app.js`: **echo filter** (agent's own voice compared by sound-skeleton, handles Devanagari vs Roman), **barge-in** (start talking → interrupt), **dangling-sentence hold** (wait ~2.8–5 s for the rest), **thinking patience** ("sochta hu…" → stay quiet), **quick ack** (rare, varied, cached short clips like "Ji sir." sent early on `vad.speech_end`), **merge window** (two quick parts join into one request), and the **idle nudge**.

### Speaking (TTS)
Order in `main._tts_full`: **cache** → **Sarvam Bulbul** (`bulbul:v3`, speaker `shubh`, temperature 0.2 for consistency) → **ElevenLabs** (only if `ELEVENLABS_ENABLED=1`) → **OpenAI TTS** (`onyx` default; `instructions` only for `gpt-4o*` models). `speakable()` expands day/month abbreviations ("Thu" → "Thursday") so Hindi TTS doesn't read them wrong.

- `POST /api/tts` = whole clip; `GET /api/tts/stream` = streaming MP3, plays after first bytes.
- `app.js` queues lines in order, starts the first streaming, pre-fetches queued lines, caches short clips (≤40 chars), falls back to browser `speechSynthesis` (prefers male hi/en-IN voices) on failure.
- `sarvam.py` = key pool: `SARVAM_API_KEY`, `SARVAM_API_KEY_2..8`, or `SARVAM_API_KEYS` CSV. Round-robin, bad keys in 120 s cooldown, used for both STT proxy and TTS.

---

## 10. Frontend (`static/app.js`)

- **Pages:** Assign Task, All Tasks, Employees (+detail panel), Departments, Leaves, Calendar (holidays + weekly off).
- **CRUD:** every button action goes through `act()` → `/api/ops/preview` (confirm modal) → `/api/ops`; then `refreshAfter()` flashes changed rows.
- **Agent panel:** `send()` POSTs `/api/agent/message` and reads the **SSE** stream, handling event types `step`, `page`, `changed`, `choices`, `fill`, `approval`, `say` (whole + `part`), `created`, `cancelled`, `error`. **The agent visibly fills the real Assign Task form** field-by-field (`animateFill`).
- **Approval card:** rendered from `approval` events; Confirm → `/api/agent/confirm`, Cancel → `/api/agent/cancel`.
- **Stop/cancel:** local regex `STOP_RE`/`CANCEL_RE` in Hinglish handles "ruk"/"cancel" instantly, then `/api/agent/stop`.
- `md.js`: `AR.md()` renders (safe) markdown into bubbles; `AR.plain()` strips symbols for speech; `AR.addPart()` handles the sentence-by-sentence streamed reply.
- URL flags for demos/screenshots: `?page=…&open=1&demo=1`.

---

## 11. Configuration (env vars — see `.env.example`)

| Var | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | — | Agent (required) + OpenAI TTS fallback. |
| `OPENAI_MODEL` / `OPENAI_FALLBACK_MODEL` | `gpt-4o` / `gpt-4o-mini` | Chat models. |
| `OPENAI_REASONING_EFFORT` | `none` | Only used by newer model families. |
| `OPENAI_TTS_MODEL` / `OPENAI_TTS_VOICE` / `OPENAI_TTS_STYLE` | `tts-1` / `onyx` / warm Indian style prompt | OpenAI voice. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI base URL (chat when provider=openai + TTS). |
| `LLM_PROVIDER` | `openai` | Chat-model provider: `openai` or `groq` (Groq is OpenAI-compatible and hosts GPT-OSS). OpenAI TTS is unaffected. |
| `GROQ_API_KEY` | — | Groq key for the chat model when `LLM_PROVIDER=groq`. |
| `GROQ_BASE_URL` | `https://api.groq.com/openai/v1` | Groq base URL. |
| `GROQ_MODEL` / `GROQ_FALLBACK_MODEL` | `openai/gpt-oss-120b` / `openai/gpt-oss-20b` | Groq GPT-OSS models. |
| `GROQ_REASONING_EFFORT` | `low` | GPT-OSS reasoning level; `low` = fastest first words. |
| `ASSEMBLYAI_API_KEY` | — | Fallback streaming STT. |
| `ASSEMBLYAI_SPEECH_MODEL` | `universal-3-6-pro` | STT model. |
| `SARVAM_API_KEY` / `SARVAM_API_KEY_2..8` / `SARVAM_API_KEYS` | — | Sarvam key pool (STT + TTS). |
| `SARVAM_SPEAKER` / `SARVAM_MODEL` / `SARVAM_TEMPERATURE` | `shubh` / `bulbul:v3` / `0.2` | Sarvam voice. |
| `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` / `ELEVENLABS_ENABLED` | — / — / unset | Optional TTS; **needs `ELEVENLABS_ENABLED=1`** to be used. |
| `DB_PATH` | `data/sample.db` | SQLite file. |
| `MAX_AGENT_CALLS_PER_DAY` / `_PER_MINUTE` / `MAX_TTS_PER_DAY` / `MAX_VOICE_TOKENS_PER_DAY` | 300 / 20 / 600 / 100 | Cost guards. |

**Secrets live only in `.env` / Render env — never in code or git.** `config.py` reads them as lambdas so they are read at call time (tests/Render can change them).

---

## 12. Run & test

```powershell
# local
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # fill keys
uvicorn app.main:app --reload    # http://localhost:8000

# tests (no external keys needed; fake LLM used)
python -m unittest discover -s tests

# docker
docker compose up --build
```

> Note: this machine's global Python may lack `httpx`/deps — install `requirements.txt` first before running tests. `tests/` fully exercises ops/undo, the approval gate, multi-task, wrong-person safety, speech slips, name matching, streaming, and stop/cancel.

---

## 13. Conventions & gotchas (read before editing)

- **The model is untrusted.** All validation lives in `tools.py`/`ops.py`, never only in the prompt.
- **Two-turn approval is sacred.** Don't let `confirm_*` succeed in the same turn as `prepare/propose`.
- **Soft deletes only.** Never hard-delete business rows (except holidays, which are logged for undo in `ops`).
- **Every mutation goes through `ops`.** Don't add a new write path that bypasses `propose`/`apply` + `Recorder`/undo.
- **All dates are IST** (`config.now_ist`/`today_ist`); relative-day resolution is server-side.
- **Env values are lambdas** — call them (`config.OPENAI_MODEL()`), don't cache the value at import.
- **Frontend has no build step** — edit `static/*` directly; keep `index.html` element IDs in sync with `app.js`.
- **Sarvam keys are pooled** — always iterate `sarvam.ordered()` and `sarvam.mark_bad(key)`, never a single hardcoded key.
- **Streaming reply contract:** the agent emits `say` events with `part:true` (sentence pieces) and `fill`/`step`/`approval`; the client depends on these event shapes.
- **Model-agnostic params** in `_openai_once` — keep the `gpt-5|gpt-6|o\d` branch when touching model calls.
- Tests import internal modules and monkeypatch the LLM (`_llm_override` in `main`, `llm=` arg in `run_turn`); keep those seams.

---

## 14. Handoff / Change Log

> **Rule for any future agent:** after making changes, append a new entry below (newest last), with **date, what changed, files touched, why, and how it was verified**. Do not rewrite old entries. This is what lets the next agent understand "isme ye sab tha, aur ye ye changes hue."
>
> Format:
> ```
> ### YYYY-MM-DD — short title
> - What: ...
> - Files: ...
> - Why: ...
> - Verified: ...
> ```

### (baseline — before CLAUDE.md was first written)
- This file was created by analyzing the existing codebase at commit `48d7fe0` ("Use gpt-4o as the agent model (fallback gpt-4o-mini)"). No code was changed when writing it. Recent prior themes from git history: Sarvam/Hinglish voice + key pool, streaming voice & streamed replies, multi-task via `prepare_tasks`, approval/undo for all entity changes, memory/standing orders, faster turn-taking/acknowledgements, name/speech tolerance.

### 2026-12-09 — Groq GPT-OSS as an opt-in chat-model provider (branch `Prabhat`)
- What: Added `LLM_PROVIDER` switch (`openai` default | `groq`). On Groq the chat brain uses `openai/gpt-oss-120b` (fallback `openai/gpt-oss-20b`) with `max_completion_tokens` + `reasoning_effort=low` (no temperature) to cut latency. Added config helpers `ai_key()`, `llm_base_url()`, `llm_model()`, `llm_fallback_model()`. Chat path in `agent.py` now uses these; **OpenAI TTS still uses `OPENAI_API_KEY`/`OPENAI_BASE_URL`** unchanged. `/api/status` and the turn log now report provider+model. `render.yaml` declares `GROQ_API_KEY` (sync:false) plus `LLM_PROVIDER=groq` / `GROQ_MODEL=openai/gpt-oss-120b`.
- Files: `app/config.py`, `app/agent.py`, `app/main.py`, `.env.example`, `render.yaml`, `CLAUDE.md`.
- Why: Test whether Groq's GPT-OSS gives lower latency than OpenAI gpt-4o for the agent; keep OpenAI one env-flip away (`LLM_PROVIDER=openai`).
- Verified: `python -m compileall app` passes. Full unittest suite not run locally (global Python lacks `httpx`); install `requirements.txt` first. To verify on Render: set `GROQ_API_KEY`, deploy branch `Prabhat`, check `/api/status` shows `"provider":"groq","model":"openai/gpt-oss-120b"`, then watch the `agent turn: first words after …` log line.

### 2026-12-09 — Remember the original/starting model on `main`
- What: Recorded (for our memory) that **when the system was first handed over, `main` (`48d7fe0`) ran the agent on `gpt-4o` with fallback `gpt-4o-mini`** (code default `OPENAI_MODEL=gpt-4o`); no `LLM_PROVIDER` switch existed then.
- Files: `CLAUDE.md` (this §14 entry + a one-line note at the top of §7 "Model").
- Why: Sir asked to keep it written down so we remember which model the system originally used.
- Verified: `git show main:app/config.py` → `OPENAI_MODEL = lambda: env("OPENAI_MODEL", "gpt-4o")`, `OPENAI_FALLBACK_MODEL = lambda: env("OPENAI_FALLBACK_MODEL", "gpt-4o-mini")`.

### 2026-12-09 — Raise newer-OpenAI `max_completion_tokens` 500→1024 (branch `Prabhat`)
- What: In `_openai_once`, the newer-OpenAI-family branch (`gpt-5*|gpt-6*|o*`) now sets `max_completion_tokens = 1024` (was 500) so `gpt-5.4-mini` (used with `OPENAI_REASONING_EFFORT=none`) does not clip multi-task tool-call JSON / longer replies. Groq branch (1024) and classic branch (`temperature/max_tokens`) unchanged.
- Files: `app/agent.py`, `CLAUDE.md`.
- Why: Switching the OpenAI chat model to `gpt-5.4-mini`; 500 shared-budget tokens were tight for reasoning + multi-task arguments.
- Verified: `python -m compileall app` passes. No behavior change for `gpt-4o`/`gpt-4o-mini` (they use the classic branch). Live check after Render env set (`LLM_PROVIDER=openai`, `OPENAI_MODEL=gpt-5.4-mini`, `OPENAI_REASONING_EFFORT=none`) via `/api/status`.

### 2026-12-09 — Premium UI polish + living agent orb (branch `Prabhat`)
- What: Visual-only frontend refresh, no JS/structure changes. Added decorative children inside `#orb` (two ripple rings + a 5-bar voice waveform). Appended a "Premium UI polish" block at the end of `style.css`: refined theme (sidebar, sticky blurred topbar, cards, inputs, buttons, tables, scrollbars, toast), a glassier agent panel + gradient header, and a multi-layer 3D orb whose state comes from the existing `.orb.<mode>` classes via `:has()` — idle breathe, **listening = blue ripple**, **speaking = violet + dancing wave bars**, **thinking = amber**; state text color shifts too. `prefers-reduced-motion` respected. JS untouched: `setOrb()` only sets `className`, so orb children persist.
- Files: `static/index.html`, `static/style.css`, `CLAUDE.md`.
- Why: Sir wanted the whole UI nicer and the "gola" (orb) to feel like a real, alive agent that is both working and talking.
- Verified: CSS braces balanced (414/414), orb markup present, no `#orb` innerHTML anywhere in `app.js` (children stay). Visual check on Render branch `Prabhat` (commit `c59ae3e`).
- TTS note (diagnosis only, not changed): primary voice is Sarvam Bulbul v3 (`hi-IN`, `shubh`); when all Sarvam keys fail (401/402/403/429 = no credit/rate) `_tts_full` silently falls back to OpenAI `tts-1`/`onyx` (English voice), which mispronounces Hindi ("chalan"→"chlan", "nikalta"→"niklta"). `sarvam.available()` only checks keys exist, so `/api/status` still says "sarvam". Fix = top-up Sarvam key(s); optional env-only fallback improvement = `OPENAI_TTS_MODEL=gpt-4o-mini-tts`.

### 2026-12-09 — Steadier + clearer voice: no comma-split, fragment merge, clip fades, Devanagari for TTS (branch `Prabhat`)
- What:
  - `SentenceStream` ab pehla tukda comma pe nahi todta, aur <24-char sentences ko hold karke agle ke saath merge karta hai — ek reply me kam, lambe clips bante hain (tiny-clip pitch jumps fix).
  - `/api/tts` (full) + `/api/tts/stream` ab Sarvam ko bhejne se pehle Roman Hinglish -> Devanagari transliterate karte hain (`_devanagari`, Sarvam `/transliterate`, cached), taaki "chalan"/"nikalta" sahi bole; screen pe text Roman hi rehta hai. Fail/timeout/disabled pe original text pe fallback.
  - `static/app.js`: har clip pe ~20 ms fade-in/out (clip joins ka click/"karkar" khatam).
- Files: `app/agent.py`, `app/main.py`, `app/config.py`, `static/app.js`, `CLAUDE.md`.
- Env: `TTS_TRANSLITERATE` (default `1`; `0` = off), `SARVAM_TRANSLITERATE_URL` (default `https://api.sarvam.ai/transliterate`).
- Why: Sir ko "karkar" + high/low pitch sunaai de raha tha, jabki Sarvam keys 200 de rahi thi. Root cause: reply bahut chhote clips me toot rahi thi (comma-split) aur Sarvam Roman Hinglish padh raha tha — API/format problem nahi (verified full=WAV 24k, stream=MP3 44.1k, live endpoints 200).
- Verified: `python -m compileall app` OK; `node --check static/app.js` OK; SentenceStream unit-check (comma not split, short merged, flush OK); Sarvam `/transliterate` proper Devanagari deta hai ("GST chalan nikalta hu" -> जीएसटी चालान निकलता हु).
- Tradeoff: pehle words first *sentence* pe start hote hain (first comma pe nahi) aur transliteration ek chhota extra round-trip jodta hai; multi-sentence replies me 2+ clips rehte hain. Pure-English replies odd lagein to `TTS_TRANSLITERATE=0`.

### 2026-12-09 — Disable the browser/OS voice fallback (female/English voice) (branch `Prabhat`)
- What: Removed the `speechSynthesis` (OS/browser) fallback from `static/app.js`. The agent now uses **only** the server Sarvam voice. If server TTS fails, the line stays silent (never the OS voice). Also call `unlockAudio()` on the typed-message submit so a typed turn can still start audio (previously the autoplay-blocked `play()` rejection was what fell back to the browser's female voice). Removed the now-dead `browserSpeak()` + its `speechSynthesis.cancel()`.
- Files: `static/app.js`, `CLAUDE.md`.
- Why: Sir still sometimes heard a female "robot" voice that read the Roman Hinglish as English ("chalan"/"chalana", high/low pitch). That was the OS `speechSynthesis` fallback, not Sarvam; the live deploy was already on `89089ac` with Devanagari transliteration. Turning it off makes the voice consistent (Sarvam only).
- Verified: `node --check static/app.js` OK; no `browserSpeak`/`speechSynthesis.speak` references remain.
- Note: if the server voice is ever briefly unavailable the line is silent instead of the wrong voice. Hard-refresh (Ctrl+Shift+R) needed to clear the cached old `app.js`.

### 2026-12-09 — No more auto "kal": ask for the date/title instead of guessing (branch `Prabhat`)
- What:
  - `prepare_tasks` ka `due_date` ab schema me **required nahi** (sirf `employee`/`title` required) — model ko date invent karne ki majboori khatam.
  - Naya server guard `_has_date_words()`: agar user ke apne shabdon me koi din/date nahi (kal/parso/aaj/weekday/month/11 tareekh/11 ko/14-12/2026-12-14), to model ka bheja hua `due_date` **reject** hota hai aur `need_info` problem banti hai (`ask 'kab tak?'`). Pehle se koi pending draft us person ka ho to uski **purani date** rakhi jaati hai (dobara guess nahi).
  - Naya guard `_title_is_clear()`: "ye task", "kaam", "de do", khaali, ya sirf employee ka naam (Roshan / Roshan Kumar) jaisa title **clear nahi** maana jaata hai → draft nahi banta, `need_info` problem banti hai taaki agent puche "kaam kya hai?".
  - Prompt: rule 2 update (date sirf tab jab user bole; warna bina date `prepare_tasks` + "kab tak?") aur naya **rule 2b** — doubt ho to natural, ONE short sawaal poochho, title ka apna suggestion offer kar sakte ho ("Title \"X\" rakh du?"). Rule 3 ka example "kal" hata ke "Thursday" kiya (bias khatam).
- Files: `app/agent.py`, `CLAUDE.md`.
- Why: User sirf "Roshan Kumar ko ye task de do" bolta tha to agent chup-chaap **kal (tomorrow)** maan leta tha. Root cause guess nahi server nahi tha — `due_date` required + prompt ke "Roshan ... kal" examples model ko guess karne pe dhakel rahe the. Ab date/title clear na ho to agent khud poochhta hai.
- Verified: `python -m compileall app` OK; `_has_date_words` (10 cases) aur `_title_is_clear` (7 cases, employee ke saath) sahi; in-memory seeded DB pe `prepare_tasks` integration — (1) unclear title+invented date → blocked `need_info`, koi draft nahi; (2) clear title + user ne "kal" bola → draft bana due `Thu, 10 Dec`; (3) clear title par date nahi boli → invented date reject; (4) turn-1 draft ke baad bina date re-prepare → purani date `2026-12-10` retain. (`httpx` local global Python me nahi tha, isliye stub karke helpers/execute_tool chalaye; full unittest suite nahi chalayi.)

### 2026-12-09 — Voice turn review: stop SAYING "kal", चालान=challan, trust tool on availability, accept "dusre din" (branch `Prabhat`)
- What (from a real transcript: agent said "kal" aloud even though no date was given; said "12 Dec free" though blocked; read चालान as chalana; looped on "दूसरे दिन"):
  - New per-turn `DATE_DISCIPLINE_NOTE` (appended to the system prompt in `run_turn`): when the user's latest message has no day AND no draft is pending, the model must NOT say/assume any date (no "kal"/tomorrow/weekday) for a task; it asks "kab tak?". (The tool guard already blocked the draft; this stops the model SAYING a date it does not have.)
  - Prompt rule **2c**: never call a person free on a day unless the tool says so; if the user claims a blocked day is free, correct them and give the tool's next-free date. Rule **2d**: `चालान/चलान/chalan` = challan (write "challan"), never "chalana". 0a example no longer pairs Roshan with "kal".
  - "dusre din" acceptance: `Session.suggested_date/suggested_for` remember the next-free date the tool offered when a date is blocked; new `_is_assent_or_next()` lets the user accept it ("दूसरे दिन / usi din / next free / haan / ok"), so the agent stops looping and prepares the offered date. Suggestion cleared once used/prepared.
- Files: `app/agent.py`, `CLAUDE.md`.
- Why: Transcript showed the data-level "no kal" fix working (0 ready / 1 need attention, asked kab tak) but the agent still *spoke* "kal", mis-said 12 Dec was free, misread चालान→chalana, and got stuck when the user said "दूसरे दिन".
- Verified: `python -m compileall app` OK; `_is_assent_or_next` (9 cases: dusre din/usi din/haan/next free True; नहीं/no/date/question False). In-memory seeded DB: parso (11 Dec) blocked → next_free + suggestion 14 Dec → user "दूसरे दिन लगा दे" → draft prepared due **Mon, 14 Dec**, suggestion cleared; 12 Dec blocked (holiday/leave) → next_free 14; date_note empty when date present or a draft is pending. (Live model wording not testable locally — `httpx` still missing; stubbed for tool/helper checks.)

### 2026-12-09 — Devanagari "हाँ" assent + no premature date claim (loop fix) (branch `Prabhat`)
- What (from a real transcript: agent said "11 Dec ke liye daal deta hu" then "11 leave hai"; after user said "हाँ/हां" it kept asking for the date again and again):
  - `_NEXT_OR_YES` now also matches Devanagari assent: **हाँ, हां, ठीक, ठिक, कर दो, कर दीजिए, लगा दो, रख दो, दे दो** (plus the earlier दूसरे दिन/usi din/next free/ha̅a̅n/ok). STT Hindi bolne pe Devanagari deta hai, isliye pehle "हाँ" capture nahi hota tha → suggestion (14 Dec) consume nahi hota tha → baar baar date poochhta tha. `_NEG_ASSENT` still rejects नहीं/no.
  - Prompt 0a: the work-while-you-talk acknowledgement must NOT announce/commit a date before the tool checks availability. If the user gave a day, say "Ji sir, date check karta hu", never "11 December ke liye daal deta hu"; only after the tool result tell blocked/free. (Fixes the "11 Dec daal deta hu" → "11 leave hai" contradiction.)
  - `run_turn`: `DATE_DISCIPLINE_NOTE` ab suppress hota hai jab `session.suggested_date` set ho (assent turn pe dobara "kab tak?" na poochhe).
- Files: `app/agent.py`, `CLAUDE.md`.
- Why: The data/guard was correct (aakhir me approval card due Mon 14 Dec sahi bana), par user "हाँ" bolta raha aur agent date dohrata raha; aur pehle date bole bina-check.
- Verified: `python -m compileall app` OK; `_is_assent_or_next` 10 cases (हाँ/हां/ठीक True; नहीं/नहीं कर दो/अभी/question False); in-memory seeded DB: parso blocked → suggestion 14 Dec → user "हाँ दे सकते हैं।" → draft prepared due **Mon, 14 Dec**, suggestion cleared. (`httpx` stub se helpers/execute_tool chalaye.)

### 2026-12-09 — Date memory, one voice per turn, steadier tone (branch `Prabhat-fixes`, from `Prabhat`)
- What:
  - Date guard now looks at the whole request, not only the last message: `Session.date_turns` / `_recent_date()` (last 6 turns, reset by `_finish_request()` when tasks are created, cancelled or dropped). `_has_date_words()` now understands Devanagari weekdays/months/number words (शुक्रवार, दिसंबर, ग्यारह तारीख), "11 tak/को/तक", "next week", "teen din mein".
  - "dusre din / haan" assent is accepted only within 2 turns of the offer and only for short replies (<= 6 words).
  - Prompt rule 0a2 "ONE VOICE PER TURN": no words before `prepare_tasks`/`confirm_task`, ask one combined question after the tool; do not pick a person when the user only answered the date. `DATE_DISCIPLINE_NOTE` no longer asks "kab tak?" before the tool (it was asked twice: before and after).
  - Voice: `SARVAM_TEMPERATURE` default 0.2 -> 0.05; the whole-clip TTS now returns mp3 like the stream endpoint (same codec on every line). Measured (crude F0, 8 lines): Roman text 29 Hz spread, Devanagari text 13-20 Hz, so keep `TTS_TRANSLITERATE=1`.
  - Tests: fixed the 3 failing tests (date words in the test sentences, merged-sentence expectation), added DateMemoryTests. 56 tests pass.
- Files: `app/agent.py`, `app/main.py`, `app/config.py`, `tests/*`, `CLAUDE.md`.
- Verified: unit tests; real gpt-4o conversation ("Roshan ko GST return" -> "15 December" -> "Roshan Kumar ko" -> "haan") created the task with the date from the earlier turn, one spoken message per turn; Sarvam mp3 full endpoint returns 200.

---

## Gemini Live voice mode (speech-to-speech, optional)

- **Switch:** `VOICE_ENGINE=gemini` + `GEMINI_API_KEY` (`/api/status` then reports `live_engine: "gemini"`, else `"classic"`). Env: `GEMINI_MODEL` (default `gemini-4-live`; on a setup failure the session retries `GEMINI_FALLBACK_MODEL`, default `gemini-3.8-live`), `GEMINI_VOICE` (`Charon`), `GEMINI_WS_URL`. The classic STT+LLM+TTS path is untouched.
- **Flow:** `GET /api/voice/token?engine=gemini` (with the page's `X-Session`) -> `{"url": "/ws/live?t=<60 s one-use ticket>"}`; the ticket is bound to that session id, so the websocket uses the SAME `agent.Session` as the rest of the page. `app/gemini_live.py` proxies to Gemini BidiGenerateContent.
- **Safety stays server-side:** Gemini only decides when to call a tool; `agent.execute_tool` runs it (approval gate, date guards, name matching). Each user turn calls `agent.begin_user_turn` (shared with `run_turn`: turn counter, date_turns, messages). Tool results may carry `tell_user` (lost/recap lines) and `note` (date discipline) for the model. `say` events are NOT forwarded (Gemini speaks itself); other `emit` events go to the browser as `agent_event`.
- **Browser protocol:** client sends binary PCM16 16 kHz mono, `{"type":"text","text"}` (queued until setup is done), `{"type":"stop"}`. Server sends binary PCM16 24 kHz, and JSON `state|user_text|ai_text|interrupted|turn_complete|agent_event|error`.
- **Reconnect:** `goAway`/close -> reconnect with the last `sessionResumptionUpdate` handle (max 5 times).
- **Tests/probe:** `tests/test_gemini_live.py` (fake local Gemini websocket); `scripts/gemini_probe.py` (needs a real key: lists Live models, prints time to first audio byte).
