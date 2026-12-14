"""Measured 'tells' from what the player said. Pure functions, no model involved.

Everything here is counted from the live transcript and from speaking events,
so when the detective says "that's your fourth 'I think'", it is true.

Fillers ("um", "uh") and restarts (a repeated word, a cut-off like "I was with--")
ARE counted, because the game's rules reward a smooth, convincing account and the
player is told so. They are a count of words in a transcript, not a judgement of
how anyone speaks, and they weigh little in the score. The verdict screen says so.
"""

from __future__ import annotations

import re

HEDGES = [
    "i think", "i guess", "i suppose", "i believe", "maybe", "perhaps", "probably",
    "kind of", "sort of", "or something", "something like", "not sure",
    "i don't remember", "i can't remember", "if i remember", "i mean", "you know",
    "um", "uh", "er",
]
# Story craft, counted from the words (a rough, honest measure; the screen says so):
_CONNECT = re.compile(r"\b(then|after that|afterwards|after|before|while|until|next|first|later|finally|once|as soon as|by the time)\b", re.I)
_REASON = re.compile(r"\b(because|since|so that|that's why|which is why|the reason|so we|so i)\b", re.I)
_SENSORY = re.compile(
    r"\b(loud|quiet|noisy|crowded|packed|busy|empty|cold|freezing|warm|hot|cosy|cozy|bright|dark|dim|smell\w*|sweet|salty|spicy|crispy|delicious|tasty|steaming|"
    r"rain\w*|music|laugh\w*|crowd|queue|line|window|door|table|corner|noise|lights?|colou?r\w*)\b", re.I)
_NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b")
_NUMBERISH = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirty|forty|fifty|twenty|fifteen)\b", re.I)
LONG_PAUSE_MS = 2500  # a silence this long inside your own statement
HEDGE_LIMIT = 6  # this many hedges or more costs all hedging points

_PATTERNS = [(h, re.compile(rf"(?<![\w']){re.escape(h)}(?![\w'])", re.I)) for h in HEDGES]
_FILLER = re.compile(r"(?<![\w'])(?:u+m+|u+h+|e+r+m*|u+h+m+)(?![\w'])", re.I)
_CUTOFF = re.compile(r"\w--")
_REPEAT = re.compile(r"\b(\w{1,12})\s+\1\b", re.I)
_ALLOWED_REPEATS = {"had", "that", "very", "bye", "no", "so"}  # "had had", "very very"...


def count_hedges(text: str) -> dict[str, int]:
    found = {}
    for term, pattern in _PATTERNS:
        n = len(pattern.findall(text))
        if n:
            found[term] = n
    return found


def count_fillers(text: str) -> int:
    """"um", "uh", "er" and their stretched forms. (Not "umbrella", "hurt", "very".)"""
    return len(_FILLER.findall(text))


def count_restarts(text: str) -> int:
    """Immediate word repeats ("the the", "I I") that aren't ordinary English, and cut-offs ("with--")."""
    repeats = sum(1 for m in _REPEAT.finditer(text) if m.group(1).lower() not in _ALLOWED_REPEATS)
    return repeats + len(_CUTOFF.findall(text))


def analyse(transcript: str, speech_ms: int, pauses_ms: list[int], talkovers: int, turn_words: list[int] | None = None) -> dict:
    text = " ".join(transcript.split())[:6000]
    words = len(text.split())
    hedge_terms = count_hedges(text)
    hedges = sum(hedge_terms.values())
    speech_ms = max(0, min(int(speech_ms), 600_000))
    pauses = [max(0, min(int(p), 120_000)) for p in pauses_ms[:200]]
    long_pauses = [p for p in pauses if p >= LONG_PAUSE_MS]
    turns = [max(0, min(int(n), 400)) for n in (turn_words or [])[:200] if n]
    return {
        "words": words,
        "hedges": hedges,
        "hedge_terms": dict(sorted(hedge_terms.items(), key=lambda kv: -kv[1])),
        "restarts": count_restarts(text),
        "fillers": count_fillers(text),
        "avg_turn_words": round(sum(turns) / len(turns), 1) if turns else None,
        "wpm": round(words / (speech_ms / 60_000)) if speech_ms >= 8_000 and words else None,
        "long_pauses": len(long_pauses),
        "longest_pause_ms": max(long_pauses) if long_pauses else None,
        "talkovers": max(0, min(int(talkovers), 50)),
        "connectors": len(_CONNECT.findall(text)),
        "reasons": len(_REASON.findall(text)),
        "sensory": len(_SENSORY.findall(text)),
        "specifics": len(_NAME.findall(text)) + len(_NUMBERISH.findall(text)),
        "answers": len(turns),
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
