# Autorocket AI Agent — sample

A small, self-contained demo of the "live AI Agent that assigns tasks": talk or type (English / हिन्दी / Hinglish), watch the agent work step by step, see it fill the real Assign Task form, approve, and the task is created.

- **Brain:** OpenAI chat model with tools (`find_employee`, `check_availability`, `list_tasks`, `prepare_task`, `confirm_task`, …). The model never touches the database; the tools validate everything.
- **Approval gate (enforced in code):** a task is created only after a draft was shown and the user answered in a LATER turn (or pressed Confirm). Leave / holiday / Sunday / past dates are refused.
- **Listening:** AssemblyAI streaming straight from the browser (short-lived token from the server; the key never reaches the browser). **Speaking:** OpenAI TTS per sentence, browser voice as fallback.
- **Data:** SQLite, created and filled with dummy data on start (works on Render's free temporary disk). "Reset demo data" button restores it.

## Run locally
```
python -m venv .venv && .venv\Scripts\activate    # (source .venv/bin/activate on Mac/Linux)
pip install -r requirements.txt
copy .env.example .env     # then put OPENAI_API_KEY and ASSEMBLYAI_API_KEY inside
uvicorn app.main:app --reload
```
Open http://localhost:8000. Tests: `python -m unittest discover -s tests`.

## Deploy on Render
New → Blueprint → this repo (`render.yaml`). Set the env vars `OPENAI_API_KEY`, `ASSEMBLYAI_API_KEY`, `DEMO_PASSCODE` (the passcode people must enter; recommended because the URL is public and the keys cost money). Daily/minute limits are built in (`MAX_AGENT_CALLS_PER_DAY`, …).

## Try
- "Roshan Kumar ko kal GST return ka task do" → resolves, fills, asks to confirm.
- "Roshan ko task do" → asks which Roshan (Kumar / Jain).
- Roshan Kumar is on leave in 2 days → the agent refuses and offers the next free date.
- "Roshan Kumar ke kitne pending tasks hain?" → answers from the data.

## Not in this sample
Real login/tenancy, the production database, true speech-to-speech streaming. It shows the experience and the safety model, not the production integration.

## Docker
```
docker build -t autorocket-sample .
docker run --rm -p 8000:8000 --env-file .env autorocket-sample
```
or `docker compose up --build`. Render uses the same Dockerfile (`render.yaml`, runtime: docker).
