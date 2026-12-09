"""Claude (Anthropic Messages API) as the chat model: same inputs/outputs as the OpenAI streaming call in agent.py.

Takes OpenAI-style messages + tool definitions, streams the answer, and returns an OpenAI-style assistant message
({"role": "assistant", "content": text|None, "tool_calls": [...]}), so the rest of the agent does not change.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

import httpx

from . import config

API_VERSION = "2023-06-01"

SPEAK_RULE = ("\n\nOUTPUT RULE (strict): every word you write is spoken aloud to the user. Never write your reasoning, notes to yourself or "
              "English analysis such as 'The user wants...', 'I should...', 'No day given'. Before a tool call write NOTHING. After the tool answers, "
              "write only the one short natural sentence to say to Sir (Hinglish, polite, 'aap').")


_NARRATION = re.compile(r"^\W*(the user|user|the admin|i should|i need|i must|i will|i'll|i can|let me|so|no day|parso is|kal is|today is|they |he |she |this means|note:)", re.I)


def drop_narration(text: str) -> str:
    """Claude sometimes writes its own reasoning ("The user gave only a date, I should ask...") before the real sentence. Those sentences are
    never spoken: only the sentences that are not self-talk are kept."""
    parts = re.split(r"(?<=[.!?।])\s+", text.strip())
    kept = [p for p in parts if p and not _NARRATION.match(p)]
    return " ".join(kept).strip()


class ClaudeError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


def to_claude(messages: list[dict[str, Any]], tool_defs: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """OpenAI chat messages -> (system text, Claude turns, Claude tools). Turns strictly alternate user/assistant."""
    system = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
    turns: list[dict[str, Any]] = []

    def add(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "tool":
            add("user", [{"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""), "content": str(m.get("content") or "")}])
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if (m.get("content") or "").strip():
                blocks.append({"type": "text", "text": str(m["content"]).strip()})
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                try:
                    inp = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    inp = {}
                blocks.append({"type": "tool_use", "id": tc.get("id", ""), "name": fn.get("name", ""), "input": inp if isinstance(inp, dict) else {}})
            add("assistant", blocks)
        else:
            text = str(m.get("content") or "").strip()
            if text:
                add("user", [{"type": "text", "text": text}])
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": [{"type": "text", "text": "(start of conversation)"}]})
    tools = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
              "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}} for t in tool_defs]
    return system, turns, tools


def _thinking_off(model: str) -> dict[str, Any]:
    """Current Claude models think by default and that time counts inside max_tokens; a fast voice agent does not want it."""
    return {"type": "disabled"} if "haiku" in model.lower() else {"type": "between_tools"}


async def claude_once(client: httpx.AsyncClient, messages: list[dict[str, Any]], tool_defs: list[dict[str, Any]],
                      on_delta: Callable[[str], None] | None, model: str) -> dict[str, Any]:
    key = config.ANTHROPIC_API_KEY()
    if not key:
        raise ClaudeError("key_missing", "The AI key is not set on this server.")
    system, turns, tools = to_claude(messages, tool_defs)
    body: dict[str, Any] = {"model": model, "max_tokens": 1024, "messages": turns, "stream": True, "tools": tools,
                            "tool_choice": {"type": "auto"}, "thinking": _thinking_off(model)}
    body["system"] = [{"type": "text", "text": system + SPEAK_RULE, "cache_control": {"type": "ephemeral"}}]  # the long prompt is cached: faster + cheaper
    headers = {"x-api-key": key, "anthropic-version": API_VERSION, "content-type": "application/json"}
    text_parts: list[str] = []
    blocks: dict[int, dict[str, Any]] = {}
    try:
        for attempt in (0, 1):
            async with client.stream("POST", f"{config.ANTHROPIC_BASE_URL()}/messages", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    raw = (await resp.aread()).decode("utf-8", "ignore")
                    low = raw.lower()
                    if attempt == 0 and resp.status_code == 400 and "thinking" in low:
                        body.pop("thinking", None)
                        continue
                    if resp.status_code == 401:
                        raise ClaudeError("auth", "The AI key of this server is not valid.")
                    if resp.status_code == 429 or "credit balance" in low:
                        raise ClaudeError("quota" if "credit" in low else "rate", "The AI service is busy or out of credit. Please try again in a moment.")
                    if resp.status_code in (400, 404):
                        raise ClaudeError("model", "The AI model is not available right now.")
                    raise ClaudeError("other", "The AI service could not answer right now.")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    kind = ev.get("type")
                    if kind == "content_block_start":
                        cb = ev.get("content_block") or {}
                        if cb.get("type") == "tool_use":
                            blocks[ev.get("index", 0)] = {"id": cb.get("id", ""), "name": cb.get("name", ""), "args": ""}
                    elif kind == "content_block_delta":
                        d = ev.get("delta") or {}
                        if d.get("type") == "text_delta" and d.get("text"):
                            text_parts.append(d["text"])  # held back: words written before a tool call are reasoning, never spoken
                        elif d.get("type") == "input_json_delta":
                            slot = blocks.get(ev.get("index", 0))
                            if slot is not None:
                                slot["args"] += d.get("partial_json", "")
                    elif kind == "error":
                        raise ClaudeError("other", "The AI service could not answer right now.")
                break
    except httpx.HTTPError:
        raise ClaudeError("other", "Could not reach the AI service. Please try again.")
    said = "".join(text_parts).strip()
    if blocks:
        said = ""  # a turn that calls a tool speaks only after the tool answered
    else:
        said = drop_narration(said)
        if said and on_delta:
            on_delta(said)
    msg: dict[str, Any] = {"role": "assistant", "content": said or None}
    if blocks:
        msg["tool_calls"] = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": b["args"] or "{}"}}
                             for _, b in sorted(blocks.items())]
    return msg
