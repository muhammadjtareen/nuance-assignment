"""Deterministic 'listening': turn what the player said into claims about the case.

No model is involved, so the board can react while the player is still talking,
and every pin on screen can be traced to the player's own words. The persona's
reading of the statement is merged on top of this and wins when they differ; this
module is also the fallback if she fails to report.

It understands the values the generator can produce (small fixed pools), plus
times said as digits ("7:35") or words ("seven thirty five", "quarter to eight").
It is deliberately conservative: when unsure it says nothing, and the detective
asks about it instead.
"""

from __future__ import annotations

import re

from .game import FACTS, Case, minutes

KEYWORDS: dict[str, dict[str, list[str]]] = {
    "where": {
        "the bowling alley": ["bowling"], "the public library": ["library"], "the night market": ["night market", "market"],
        "the ice rink": ["ice rink", "rink", "skating"], "the arcade": ["arcade"], "the botanic garden café": ["botanic", "garden", "café", "cafe"],
    },
    "with_whom": {
        "your cousin Dale": ["dale"], "your neighbour Priya": ["priya"], "your old friend Marcus": ["marcus"],
        "your sister Lena": ["lena"], "your colleague Hugo": ["hugo"], "your roommate Tess": ["tess"],
    },
    "food": {
        "a cheese pizza": ["pizza"], "a bowl of ramen": ["ramen"], "a bag of popcorn": ["popcorn"],
        "a veggie burger": ["burger"], "a plate of nachos": ["nachos", "nacho"], "a box of dumplings": ["dumpling", "dumplings"],
    },
    "transport": {
        "the number 42 bus": ["bus"], "a taxi": ["taxi", "cab"], "your bicycle": ["bicycle", "bike", "cycled", "cycling"],
        "the tram": ["tram"], "a shared scooter": ["scooter"], "the night train": ["train"],
    },
    "clothing": {
        "a green jacket": ["green"], "a yellow raincoat": ["yellow", "raincoat"], "a red scarf": ["red", "scarf"],
        "a denim jacket": ["denim"], "a purple hoodie": ["purple", "hoodie"], "a grey coat": ["grey", "gray"],
    },
    "drank": {
        "a hot chocolate": ["chocolate"], "a lemonade": ["lemonade"], "an iced tea": ["tea"],
        "a ginger ale": ["ginger"], "a black coffee": ["coffee"], "a milkshake": ["milkshake", "shake"],
    },
}

TIME_TOLERANCE_MIN = 5  # "around seven thirty" counts for 7:35

_UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_TEENS = {"thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_HOUR = "|".join(_UNITS)
_MIN_WORDS = r"(?:(?:twenty|thirty|forty|fifty)(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine))?|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|(?:oh|o)[\s-](?:one|two|three|four|five|six|seven|eight|nine)|five)"

_ARRIVE = re.compile(r"\b(arriv\w*|got (?:there|in|here)|get there|showed up|turned up|came in|walked in|reached|checked in|entered)\b")
_LEAVE = re.compile(r"\b(left|leave|leaving|head(?:ed)? home|went home|go home|walked out|set off|checked out|until|till|stayed (?:till|until))\b")

_DIGIT_TIME = re.compile(r"(?<![\d:])(\d{1,2})[:.](\d{2})\s*(a\.?m\.?|p\.?m\.?)?(?!\d)")
_WORD_TIME = re.compile(rf"\b({_HOUR})\s+({_MIN_WORDS})\b")
_RELATIVE = re.compile(rf"\b(half past|quarter past|quarter to|ten past|ten to|five past|five to)\s+({_HOUR})\b")
_MIXED = re.compile(rf"(?<![\d:])\b({_HOUR}|\d{{1,2}})\s+([0-5]\d)\s*(?:a\.?m\.?|p\.?m\.?)?(?!\d)(?!\s*(?:people|minutes|hours|of|times|things|friends|dollars|pounds))")  # "seven 50 PM", "7 50"
_BARE = re.compile(rf"\b(?:at|around|about|by|until|till|roughly)\s+({_HOUR}|\d{{1,2}})(?:\s+o'?clock)?\b(?!\s*(?:people|minutes|hours|of|times|things|friends))")


def _words_to_minutes(text: str) -> int | None:
    text = text.replace("-", " ").strip()
    parts = text.split()
    if parts and parts[0] in ("oh", "o") and len(parts) == 2 and parts[1] in _UNITS:
        return _UNITS[parts[1]]
    if text in _TEENS:
        return _TEENS[text]
    if text == "ten":
        return 10
    if text == "eleven":
        return 11
    if text == "twelve":
        return 12
    if text in _UNITS:
        return _UNITS[text]
    if parts and parts[0] in _TENS:
        return _TENS[parts[0]] + (_UNITS.get(parts[1], 0) if len(parts) > 1 else 0)
    return None


def _clock(hour: int, minute: int) -> int | None:
    """Evening convention: every time the player says is PM."""
    if not (1 <= hour <= 12) or not (0 <= minute < 60):
        return None
    return (hour % 12 + 12) * 60 + minute


def format_clock(total: int) -> str:
    h, m = divmod(total, 60)
    return f"{(h % 12) or 12}:{m:02d} {'PM' if h >= 12 else 'AM'}"


def find_times(text: str) -> list[tuple[int, int]]:
    """Every time mentioned: (position in text, minutes since midnight), in order."""
    low = text.lower()
    found: dict[int, int] = {}
    for m in _DIGIT_TIME.finditer(low):
        t = _clock(int(m.group(1)), int(m.group(2)))
        if t is not None:
            found[m.start()] = t
    for m in _WORD_TIME.finditer(low):
        minute = _words_to_minutes(m.group(2))
        t = _clock(_UNITS[m.group(1)], minute) if minute is not None else None
        if t is not None:
            found[m.start()] = t
    for m in _MIXED.finditer(low):
        raw = m.group(1)
        hour = int(raw) if raw.isdigit() else _UNITS[raw]
        t = _clock(hour, int(m.group(2)))
        if t is not None and not any(abs(m.start() - p) < 14 for p in found):
            found[m.start()] = t
    for m in _RELATIVE.finditer(low):
        phrase, hour = m.group(1), _UNITS[m.group(2)]
        if phrase == "half past":
            t = _clock(hour, 30)
        elif phrase.endswith("past"):
            t = _clock(hour, {"quarter past": 15, "ten past": 10, "five past": 5}[phrase])
        else:
            back = {"quarter to": 15, "ten to": 10, "five to": 5}[phrase]
            t = _clock(hour - 1 or 12, 60 - back)
        if t is not None:
            found[m.start()] = t
    covered = [(p, p + 14) for p in found]
    for m in _BARE.finditer(low):
        raw = m.group(1)
        hour = int(raw) if raw.isdigit() else _UNITS[raw]
        if hour in (6, 7, 8, 9, 10, 11, 12) and not any(a <= m.start() + 3 <= b or a <= m.start(1) <= b for a, b in covered):
            t = _clock(hour, 0)
            if t is not None:
                found[m.start(1)] = t
    return sorted(found.items())


def _closest_trigger(low: str, pos: int) -> str | None:
    """Which kind of event the time at `pos` belongs to, from the words just before it."""
    window_start = max(0, pos - 70)
    before = low[window_start:pos]
    best: tuple[int, str] | None = None
    for kind, rx in (("arrived_at", _ARRIVE), ("left_at", _LEAVE)):
        for m in rx.finditer(before):
            distance = len(before) - m.end()
            if best is None or distance < best[0]:
                best = (distance, kind)
    return best[1] if best else None


def _snippet(text: str, start: int, end: int) -> str:
    """The sentence the player actually said, cut at word boundaries if it is long."""
    left = max((text.rfind(c, 0, start) for c in ".!?"), default=-1) + 1
    rights = [i for i in (text.find(c, end) for c in ".!?") if i != -1]
    right = min(rights) + 1 if rights else len(text)
    sentence = text[left:right].strip(" .,;")
    if len(sentence) <= 110:
        return sentence
    a = text.rfind(" ", left, max(left, start - 45))
    a = left if a == -1 else a
    b = text.find(" ", min(len(text), end + 45))
    b = right if b == -1 or b > right else b
    return ("…" if a > left else "") + text[a:b].strip(" .,;") + ("…" if b < right else "")


def parse(text: str, case: Case) -> dict[str, dict]:
    """slot -> {slot, label, value, verdict, quote, previous}. Last mention wins; earlier different values are `previous`."""
    low = text.lower()
    heard: dict[str, dict] = {}

    for slot, values in KEYWORDS.items():
        mentions: list[tuple[int, int, str]] = []
        for value, words in values.items():
            for w in words:
                for m in re.finditer(rf"(?<!\w){re.escape(w)}(?!\w)", low):
                    mentions.append((m.start(), m.end(), value))
        if mentions:
            mentions.sort()
            start, end, value = mentions[-1]  # the last mention wins (people correct themselves)
            earlier = [v for v in dict.fromkeys(m[2] for m in mentions) if v != value]
            heard[slot] = {
                "slot": slot, "label": FACTS[slot][0], "value": value,
                "verdict": "matches" if value == case.facts[slot] else "contradicts",
                "quote": _snippet(text, start, end), "previous": earlier,
            }

    by_slot: dict[str, list[tuple[int, int]]] = {}
    for pos, t in find_times(text):
        slot = _closest_trigger(low, pos)
        if slot is not None:
            by_slot.setdefault(slot, []).append((pos, t))
    for slot, mentions in by_slot.items():
        pos, t = mentions[-1]
        truth = minutes(case.facts[slot])
        earlier: list[str] = []
        for _, other in mentions[:-1]:
            if abs(other - t) > TIME_TOLERANCE_MIN and format_clock(other) not in earlier:
                earlier.append(format_clock(other))
        heard[slot] = {
            "slot": slot, "label": FACTS[slot][0], "value": format_clock(t),
            "verdict": "matches" if abs(t - truth) <= TIME_TOLERANCE_MIN else "contradicts",
            "quote": _snippet(text, pos, pos + 12), "previous": earlier,
        }
    return heard


def parse_for(quote: str, case: Case, slot: str) -> dict[str, dict]:
    """Read her quote of an answer. Like parse(), but when the open question is about a time, a bare
    time in the quote ("I might have been seven twenty") is the answer even with no 'arrived' word near it."""
    heard = parse(quote, case)
    if slot in ("arrived_at", "left_at") and slot not in heard:
        times = find_times(quote)
        if times:
            pos, t = times[-1]
            truth = minutes(case.facts[slot])
            earlier = [format_clock(o) for _, o in times[:-1] if abs(o - t) > TIME_TOLERANCE_MIN]
            heard[slot] = {
                "slot": slot, "label": FACTS[slot][0], "value": format_clock(t),
                "verdict": "matches" if abs(t - truth) <= TIME_TOLERANCE_MIN else "contradicts",
                "quote": _snippet(quote, pos, pos + 12), "previous": list(dict.fromkeys(earlier)),
            }
    return heard
