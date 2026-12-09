"""Settings, all from environment variables (see .env.example). Nothing secret is ever written in code."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_int(name: str, default: int) -> int:
    try:
        v = int(env(name, str(default)))
        return v if v > 0 else default
    except ValueError:
        return default


def load_dotenv(path: str = ".env") -> None:
    """Tiny .env reader for local runs (Render sets real environment variables). Existing variables win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()

OPENAI_API_KEY = lambda: env("OPENAI_API_KEY")                 # noqa: E731  (read at call time: tests and Render can change it)
ASSEMBLYAI_API_KEY = lambda: env("ASSEMBLYAI_API_KEY")         # noqa: E731
OPENAI_MODEL = lambda: env("OPENAI_MODEL", "gpt-4o")      # noqa: E731  (fastest model that passed all the agent's checks)
OPENAI_FALLBACK_MODEL = lambda: env("OPENAI_FALLBACK_MODEL", "gpt-4o-mini")  # noqa: E731
OPENAI_REASONING_EFFORT = lambda: env("OPENAI_REASONING_EFFORT", "none")  # noqa: E731  (no thinking time: only used by the newer model families)
OPENAI_TTS_MODEL = lambda: env("OPENAI_TTS_MODEL", "tts-1")  # noqa: E731
OPENAI_TTS_VOICE = lambda: env("OPENAI_TTS_VOICE", "onyx")    # noqa: E731
OPENAI_BASE_URL = lambda: env("OPENAI_BASE_URL", "https://api.openai.com/v1")  # noqa: E731

# Chat-model provider: "openai" (default) or "groq" (Groq is OpenAI-compatible and hosts the open GPT-OSS models).
# Only the CHAT model uses this switch; OpenAI TTS below still uses OPENAI_API_KEY/OPENAI_BASE_URL.
LLM_PROVIDER = lambda: env("LLM_PROVIDER", "openai").strip().lower()  # noqa: E731
GROQ_API_KEY = lambda: env("GROQ_API_KEY")  # noqa: E731
GROQ_BASE_URL = lambda: env("GROQ_BASE_URL", "https://api.groq.com/openai/v1")  # noqa: E731
GROQ_MODEL = lambda: env("GROQ_MODEL", "openai/gpt-oss-120b")  # noqa: E731
GROQ_FALLBACK_MODEL = lambda: env("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")  # noqa: E731
GROQ_REASONING_EFFORT = lambda: env("GROQ_REASONING_EFFORT", "low")  # noqa: E731  ("low" = fastest reasoning for GPT-OSS)


def ai_key() -> str:
    """The key for the chat model: the Groq key when LLM_PROVIDER=groq, otherwise the OpenAI key."""
    return GROQ_API_KEY() if LLM_PROVIDER() == "groq" else OPENAI_API_KEY()


def llm_base_url() -> str:
    """The chat-completions base URL for the active provider."""
    return GROQ_BASE_URL() if LLM_PROVIDER() == "groq" else OPENAI_BASE_URL()


def llm_model() -> str:
    """The chat model for the active provider."""
    return GROQ_MODEL() if LLM_PROVIDER() == "groq" else OPENAI_MODEL()


def llm_fallback_model() -> str:
    """The fallback chat model for the active provider (used when the primary model is unknown/unavailable)."""
    return GROQ_FALLBACK_MODEL() if LLM_PROVIDER() == "groq" else OPENAI_FALLBACK_MODEL()
OPENAI_TTS_STYLE = lambda: env("OPENAI_TTS_STYLE", "Voice: a warm, polite young Indian woman from India, native Indian English accent (like a helpful Indian office colleague), never an American or British accent. Speak Hindi, Hinglish and English words with natural Indian pronunciation, including Indian names like Roshan, Sunil, Priya. Speak like a real person in a natural phone conversation: natural rhythm, small pauses, warm and respectful (calls the user Sir), never like reading a script. Tone: calm, friendly, professional. Keep exactly the same voice, pitch, pace and energy in every reply. Do not whisper, do not exaggerate.")  # noqa: E731
ASSEMBLYAI_TOKEN_URL = lambda: env("ASSEMBLYAI_TOKEN_URL", "https://streaming.assemblyai.com/v3/token")  # noqa: E731
ASSEMBLYAI_WS_URL = lambda: env("ASSEMBLYAI_WS_URL", "wss://streaming.assemblyai.com/v3/ws")  # noqa: E731
SPEECH_MODEL = lambda: env("ASSEMBLYAI_SPEECH_MODEL", "universal-3-6-pro")  # noqa: E731
DB_PATH = lambda: env("DB_PATH", os.path.join("data", "sample.db"))  # noqa: E731

# Cost guards for a public demo URL
MAX_AGENT_CALLS_PER_DAY = lambda: env_int("MAX_AGENT_CALLS_PER_DAY", 300)   # noqa: E731
MAX_AGENT_CALLS_PER_MINUTE = lambda: env_int("MAX_AGENT_CALLS_PER_MINUTE", 20)  # noqa: E731
MAX_TTS_PER_DAY = lambda: env_int("MAX_TTS_PER_DAY", 600)      # noqa: E731
MAX_TOKENS_PER_DAY = lambda: env_int("MAX_VOICE_TOKENS_PER_DAY", 100)  # noqa: E731


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> str:
    return now_ist().strftime("%Y-%m-%d")

# ElevenLabs voice (optional): when both are set every spoken line uses it, otherwise the OpenAI voice above
ELEVENLABS_API_KEY = lambda: env("ELEVENLABS_API_KEY")                       # noqa: E731
ELEVENLABS_VOICE_ID = lambda: env("ELEVENLABS_VOICE_ID")                     # noqa: E731
ELEVENLABS_MODEL = lambda: env("ELEVENLABS_MODEL", "eleven_flash_v2_5")      # noqa: E731
ELEVENLABS_URL = lambda: env("ELEVENLABS_URL", "https://api.elevenlabs.io/v1")  # noqa: E731
ADMIN_NAME = "Satyendra"
SARVAM_API_KEY = lambda: env("SARVAM_API_KEY")                               # noqa: E731
SARVAM_SPEAKER = lambda: env("SARVAM_SPEAKER", "shubh")                      # noqa: E731
SARVAM_TEMPERATURE = lambda: min(1.0, max(0.01, float(env("SARVAM_TEMPERATURE", "0.05") or 0.05)))  # noqa: E731  (lower = every clip sounds more alike)
SARVAM_MODEL = lambda: env("SARVAM_MODEL", "bulbul:v3")                      # noqa: E731
SARVAM_URL = lambda: env("SARVAM_URL", "https://api.sarvam.ai/text-to-speech")  # noqa: E731
SARVAM_STT_URL = lambda: env("SARVAM_STT_URL", "wss://api.sarvam.ai/speech-to-text-realtime/ws")  # noqa: E731
SARVAM_TRANSLITERATE_URL = lambda: env("SARVAM_TRANSLITERATE_URL", "https://api.sarvam.ai/transliterate")  # noqa: E731
# Roman Hinglish -> Devanagari for the Hindi voice only (the screen keeps the Roman text). Default on; set 0 to disable.
TTS_TRANSLITERATE = lambda: env("TTS_TRANSLITERATE", "1").strip().lower() not in ("0", "false", "no", "off")  # noqa: E731

# Gemini Live (one speech-to-speech model instead of STT + LLM + TTS). Off unless VOICE_ENGINE=gemini and a key exists.
GEMINI_API_KEY = lambda: env("GEMINI_API_KEY") or env("GOOGLE_API_KEY")        # noqa: E731
GEMINI_MODEL = lambda: env("GEMINI_MODEL", "gemini-4-live")                    # noqa: E731
GEMINI_FALLBACK_MODEL = lambda: env("GEMINI_FALLBACK_MODEL", "gemini-3.8-live")  # noqa: E731
GEMINI_VOICE = lambda: env("GEMINI_VOICE", "Charon")                           # noqa: E731
GEMINI_WS_URL = lambda: env("GEMINI_WS_URL", "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")  # noqa: E731
VOICE_ENGINE = lambda: env("VOICE_ENGINE", "classic").lower()                  # noqa: E731  (classic | gemini)
