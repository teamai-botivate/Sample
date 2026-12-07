"""Sarvam API keys as a pool: several keys can be set (SARVAM_API_KEY, SARVAM_API_KEY_2, SARVAM_API_KEY_3, ... or a comma list in
SARVAM_API_KEYS). Calls are spread over the keys and a key that fails (no credit, rate limit, invalid) is skipped for a while,
so the voice keeps working while at least one key is good."""
from __future__ import annotations

import itertools
import time

from . import config

COOLDOWN_SECONDS = 120
_bad: dict[str, float] = {}
_turn = itertools.count()


def keys() -> list[str]:
    found = [config.env("SARVAM_API_KEY")] + [k.strip() for k in config.env("SARVAM_API_KEYS").split(",")]
    found += [config.env(f"SARVAM_API_KEY_{i}") for i in range(2, 9)]
    seen: list[str] = []
    for k in found:
        if k and k not in seen:
            seen.append(k)
    return seen


def ordered() -> list[str]:
    """Healthy keys first, starting at a different key each call (round robin); keys in cooldown last."""
    ks = keys()
    if not ks:
        return []
    start = next(_turn) % len(ks)
    rotated = ks[start:] + ks[:start]
    now = time.time()
    return [k for k in rotated if _bad.get(k, 0) <= now] + [k for k in rotated if _bad.get(k, 0) > now]


def mark_bad(key: str) -> None:
    _bad[key] = time.time() + COOLDOWN_SECONDS


def available() -> bool:
    return bool(keys())
