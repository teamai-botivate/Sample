"""Probe Gemini Live: lists models that support bidiGenerateContent, then opens a tiny Live session,
sends one text turn and prints the time to the first audio byte. Usage: GEMINI_API_KEY=... python scripts/gemini_probe.py [model]"""
import asyncio, base64, json, os, sys, time

import httpx
import websockets

KEY = os.environ.get("GEMINI_API_KEY", "").strip()
WS = os.environ.get("GEMINI_WS_URL", "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")


def list_models() -> list[str]:
    out, token = [], ""
    while True:
        r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": KEY, "pageSize": 200, "pageToken": token}, timeout=30)
        r.raise_for_status()
        j = r.json()
        for m in j.get("models", []):
            if "bidiGenerateContent" in m.get("supportedGenerationMethods", []):
                out.append(m["name"].split("/", 1)[1])
        token = j.get("nextPageToken", "")
        if not token:
            return out


async def probe(model: str) -> None:
    t0 = time.time()
    async with websockets.connect(f"{WS}?key={KEY}", max_size=None) as ws:
        await ws.send(json.dumps({"setup": {"model": f"models/{model}", "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": os.environ.get("GEMINI_VOICE", "Charon")}}}},
                                            "outputAudioTranscription": {}}}))
        while "setupComplete" not in json.loads(await ws.recv()):
            pass
        print(f"setup complete in {time.time() - t0:.2f}s")
        t1 = time.time()
        await ws.send(json.dumps({"realtimeInput": {"text": "Namaste, ek chhota sa greeting Hinglish me boliye."}}))
        total = 0
        first = None
        async for raw in ws:
            msg = json.loads(raw if isinstance(raw, str) else raw.decode())
            sc = msg.get("serverContent", {})
            for p in (sc.get("modelTurn") or {}).get("parts", []):
                d = (p.get("inlineData") or {}).get("data")
                if d:
                    total += len(base64.b64decode(d))
                    if first is None:
                        first = time.time() - t1
                        print(f"time to first audio byte: {first:.2f}s")
            if sc.get("outputTranscription"):
                print("said:", sc["outputTranscription"].get("text", ""))
            if sc.get("turnComplete"):
                break
        print(f"audio received: {total} bytes (~{total / 48000:.1f}s at 24 kHz)")


if __name__ == "__main__":
    if not KEY:
        sys.exit("Set GEMINI_API_KEY in the environment.")
    models = list_models()
    print("Live-capable models:", *models, sep="\n  ")
    model = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GEMINI_MODEL") or (models[0] if models else "")
    print("probing", model)
    asyncio.run(probe(model))
