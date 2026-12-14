"""Measured 'tells' from what the player said. Pure functions, no model involved.

Everything here is counted from the live transcript and from speaking events,
so when the detective says "that's your fourth 'I think'", it is true.

Deliberately NOT measured: stuttering or other speech differences. Some people
speak that way all the time, and scoring it would punish them for it. We count
hedging language and silences, which are choices about what to say and when.
"""

from __future__ import annotations

import re

HEDGES = [
    "i think", "i guess", "i suppose", "i believe", "maybe", "perhaps", "probably",
    "kind of", "sort of", "or something", "something like", "not sure",
    "i don't remember", "i can't remember", "if i remember", "i mean", "you know",
    "um", "uh", "er",
]
LONG_PAUSE_MS = 2500  # a silence this long inside your own statement
HEDGE_LIMIT = 6  # this many hedges or more costs all hedging points

_PATTERNS = [(h, re.compile(rf"(?<![\w']){re.escape(h)}(?![\w'])", re.I)) for h in HEDGES]
_REPEAT = re.compile(r"\b(\w{1,12})\s+\1\b", re.I)
_ALLOWED_REPEATS = {"had", "that", "very", "bye", "no", "so"}  # "had had", "very very"...


def count_hedges(text: str) -> dict[str, int]:
    found = {}
    for term, pattern in _PATTERNS:
        n = len(pattern.findall(text))
        if n:
            found[term] = n
    return found


def count_restarts(text: str) -> int:
    """Immediate word repeats ("the the", "I I") that aren't ordinary English."""
    return sum(1 for m in _REPEAT.finditer(text) if m.group(1).lower() not in _ALLOWED_REPEATS)


def analyse(transcript: str, speech_ms: int, pauses_ms: list[int], talkovers: int) -> dict:
    text = " ".join(transcript.split())[:6000]
    words = len(text.split())
    hedge_terms = count_hedges(text)
    hedges = sum(hedge_terms.values())
    speech_ms = max(0, min(int(speech_ms), 600_000))
    pauses = [max(0, min(int(p), 120_000)) for p in pauses_ms[:200]]
    long_pauses = [p for p in pauses if p >= LONG_PAUSE_MS]
    return {
        "words": words,
        "hedges": hedges,
        "hedge_terms": dict(sorted(hedge_terms.items(), key=lambda kv: -kv[1])),
        "restarts": count_restarts(text),
        "wpm": round(words / (speech_ms / 60_000)) if speech_ms >= 8_000 and words else None,
        "long_pauses": len(long_pauses),
        "longest_pause_ms": max(long_pauses) if long_pauses else None,
        "talkovers": max(0, min(int(talkovers), 50)),
    }


def describe(t: dict) -> str:
    """One plain sentence the detective can use, built only from measured numbers."""
    bits = []
    if t["hedges"]:
        top = ", ".join(f'"{k}"' for k in list(t["hedge_terms"])[:2])
        bits.append(f"hedged {t['hedges']} time{'s' if t['hedges'] != 1 else ''} ({top})")
    if t["long_pauses"]:
        bits.append(f"went silent for over {LONG_PAUSE_MS // 1000} seconds {t['long_pauses']} time{'s' if t['long_pauses'] != 1 else ''} mid-story")
    if t["restarts"]:
        bits.append(f"restarted yourself {t['restarts']} time{'s' if t['restarts'] != 1 else ''}")
    if not bits:
        return "gave a steady statement with no hedging or long silences"
    return "In your statement you " + ", ".join(bits)
