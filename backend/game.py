"""The Perfect Alibi: game engine. Pure logic, no web or Nuance imports.

Three acts, all owned by the app (the persona only speaks and listens):

  1. STATEMENT  The player tells their evening in their own words. The persona
                stays silent, then reports what it heard as structured claims.
  2. CONFRONT   A short plan built from what they actually said: a gap to fill,
                exhibits that contradict their mistakes, false claims aimed at
                things they got RIGHT (do they cave?), and a reasoning question.
  3. VERDICT    A score from evidence only. 85 or more clears the player.

Honesty rules: the score is computed only from entries logged against a beat the
app issued; every entry keeps the player's own words; the persona never decides
the outcome; and the hesitation and hedging rules are stated before the game.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .tells import HEDGE_LIMIT

BUDGET_S = 270  # stop asking after 4:30 so the verdict fits inside five minutes
MAX_BEATS = 7
SLOW_MS = 4000  # an answer that starts later than this counts as a hesitation
PASS_SCORE = 85  # below this, the player is charged

INCIDENTS = [
    ("cupcake", "The Case of the Missing Cupcake", "a cupcake vanished from the bake-sale table at the community hall"),
    ("gnome", "The Garden Gnome Affair", "a prized garden gnome disappeared from the allotment gardens"),
    ("freezer", "The Unplugged Freezer", "the freezer at the village fête was unplugged and the ice cream melted"),
    ("trophy", "The Chess Club Trophy", "the chess club's plastic trophy went missing before the final"),
    ("stapler", "The Stapler Mystery", "the red stapler disappeared from the office break room"),
]
INCIDENT_TIMES = ["8:30 PM", "9:00 PM", "9:30 PM"]

# slot -> label, values, how the card states it, how an exhibit claims a value
FACTS = {
    "where": ("where you were at 8:00 PM", ["the bowling alley", "the public library", "the night market", "the ice rink", "the arcade", "the botanic garden café"],
              "At 8:00 PM you were at {v}.", "A witness says you were at {v} at eight o'clock."),
    "with_whom": ("who you were with", ["your cousin Dale", "your neighbour Priya", "your old friend Marcus", "your sister Lena", "your colleague Hugo", "your roommate Tess"],
                  "You were with {v}.", "We have a report that you spent the evening with {v}."),
    "food": ("what you ate", ["a cheese pizza", "a bowl of ramen", "a bag of popcorn", "a veggie burger", "a plate of nachos", "a box of dumplings"],
             "You ate {v}.", "The staff remember you eating {v}."),
    "arrived_at": ("when you arrived", ["7:20 PM", "7:35 PM", "7:50 PM"],
                   "You arrived at {v}.", "The doorman logged you arriving at {v}."),
    "left_at": ("when you left", ["8:50 PM", "9:15 PM", "9:40 PM", "10:05 PM"],
                "You left at {v}.", "The venue's log says you left at {v}."),
    "transport": ("how you got home", ["the number 42 bus", "a taxi", "your bicycle", "the tram", "a shared scooter", "the night train"],
                  "You got home by {v}.", "A camera shows you heading home by {v}."),
    "clothing": ("what you wore", ["a green jacket", "a yellow raincoat", "a red scarf", "a denim jacket", "a purple hoodie", "a grey coat"],
                 "You wore {v}.", "Everyone remembers you in {v}."),
    "paid_with": ("how you paid", ["cash", "a card", "a gift voucher", "your phone"],
                  "You paid with {v}.", "The till records show you paid with {v}."),
}
EXHIBIT = {
    "where": "Witness statement", "with_whom": "Incident report", "food": "Staff statement",
    "arrived_at": "Doorman's log", "left_at": "Venue log", "transport": "Camera still",
    "clothing": "Witness statement", "paid_with": "Till record",
}

REPEAT_NOTE = (
    "This question is still open. If the guest has already answered it, call "
    "log_answer now with their words. If they have not, wait quietly. Do not "
    "repeat the question word for word; rephrase only if they ask."
)


class GameError(Exception):
    """A tool call the game can't accept. `message` is safe to speak."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def minutes(clock: str) -> int:
    """'9:15 PM' -> minutes since midnight."""
    hm, ap = clock.split()
    h, m = (int(x) for x in hm.split(":"))
    return (h % 12 + (12 if ap == "PM" else 0)) * 60 + m


def length_of_stay(arrived: str, left: str) -> str:
    total = minutes(left) - minutes(arrived)
    h, m = divmod(total, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minutes")
    return " ".join(parts)


@dataclass(frozen=True)
class Case:
    seed: int
    incident_id: str
    title: str
    blurb: str
    incident_time: str
    facts: dict[str, str]

    def derived(self) -> dict[str, tuple[str, str]]:
        """Reasoning questions built from the card: key -> (label, expected)."""
        still_there = minutes(self.incident_time) < minutes(self.facts["left_at"])
        where = self.facts["where"] if still_there else f"already on the way home, by {self.facts['transport']}"
        return {
            "at_incident": (f"where you were at {self.incident_time}, when it happened", where),
            "duration": ("how long you stayed", length_of_stay(self.facts["arrived_at"], self.facts["left_at"])),
        }

    def card(self) -> dict:
        return {
            "title": self.title,
            "blurb": self.blurb,
            "incident_time": self.incident_time,
            "facts": [
                {"id": slot, "label": FACTS[slot][0], "text": FACTS[slot][2].format(v=value)}
                for slot, value in self.facts.items()
            ],
        }

    def case_file(self) -> list[tuple[str, str, str]]:
        """(slot, label, truth) for the persona to compare a statement against."""
        return [(slot, FACTS[slot][0], value) for slot, value in self.facts.items()]


def generate_case(seed: int) -> Case:
    rng = random.Random(seed)
    incident_id, title, blurb = rng.choice(INCIDENTS)
    facts = {slot: rng.choice(spec[1]) for slot, spec in FACTS.items()}
    return Case(seed, incident_id, title, blurb, rng.choice(INCIDENT_TIMES), facts)


@dataclass
class Beat:
    kind: str  # ask | confront | trap | derive | wrap
    slot: str | None = None
    instruction: str = ""
    expected: str | None = None
    exhibit: dict | None = None  # {"kind": "Venue log", "text": "..."} shown on screen and spoken
    repeat: bool = False

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", False)}


@dataclass
class Entry:
    slot: str
    kind: str  # statement | ask | confront | trap | derive
    verdict: str  # matches | contradicts | unclear | missing
    quote: str
    label: str
    latency_ms: int | None = None
    shown: str | None = None  # the exhibit text the player was shown, if any
    value: str | None = None  # what the player claimed, normalised (e.g. "9:15 PM"), for the timeline


@dataclass
class Game:
    case: Case
    started_at: float
    phase: str = "statement"  # statement -> confront -> done
    entries: list[Entry] = field(default_factory=list)
    tells: dict | None = None
    heard: dict = field(default_factory=dict)  # slot -> what the live listener caught
    finished: bool = False
    _plan: list[Beat] = field(default_factory=list)
    _pending: Beat | None = None
    _issued: int = 0
    _unclear_tries: int = 0

    @classmethod
    def new(cls, seed: int, now: float) -> "Game":
        return cls(generate_case(seed), now)

    def _label(self, slot: str) -> str:
        if slot.startswith("derived:"):
            return self.case.derived()[slot.split(":", 1)[1]][0]
        return FACTS[slot][0]

    # -- act 1: the statement ---------------------------------------------------
    def hear(self, text: str) -> list[dict]:
        """Live listening while the player talks: deterministic, tested, never the persona."""
        if self.finished or self.phase != "statement":
            return list(self.heard.values())
        from . import hear  # local import: hear.py imports this module

        self.heard = hear.parse(text[:8000], self.case)
        return list(self.heard.values())

    def record_statement(self, claims: list[dict], use_heard: bool = False) -> list[Entry]:
        """Record the statement. `use_heard` is the fallback when the persona never reports."""
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        if self.phase != "statement":
            raise GameError("statement_done", "The statement has already been recorded.")
        if use_heard:
            claims = [{"slot": h["slot"], "verdict": h["verdict"], "quote": h["quote"]} for h in self.heard.values()]
        seen: dict[str, tuple[str, str]] = {}
        for claim in claims:
            slot, verdict, quote = claim.get("slot"), claim.get("verdict"), str(claim.get("quote", "")).strip()[:300]
            if slot not in FACTS:
                raise GameError("bad_slot", f"'{slot}' is not one of the case file's items.")
            if verdict not in ("matches", "contradicts"):
                raise GameError("bad_verdict", "Each claim must be 'matches' or 'contradicts'. Leave out anything the guest did not mention.")
            if not quote:
                raise GameError("no_quote", f"Include the guest's own words for {slot}.")
            if slot in seen:
                raise GameError("duplicate_slot", f"{slot} appears twice.")
            seen[slot] = (verdict, quote)
        for slot in FACTS:
            verdict, quote = seen.get(slot, ("missing", "(not mentioned)"))
            value = (self.heard.get(slot) or {}).get("value")
            if value is None and verdict == "matches":
                value = self.case.facts[slot]  # they said the true value
            self.entries.append(Entry(slot, "statement", verdict, quote, FACTS[slot][0], value=value))
        self.phase = "confront"
        self._plan = self._confront_plan()
        return [e for e in self.entries if e.kind == "statement"]

    # -- act 2: the confrontation ---------------------------------------------------
    def _confront_plan(self) -> list[Beat]:
        rng = random.Random(self.case.seed + 7)
        said = {e.slot: e.verdict for e in self.entries if e.kind == "statement"}
        wrong = [s for s in FACTS if said[s] == "contradicts"]
        missing = [s for s in FACTS if said[s] == "missing"]
        right = [s for s in FACTS if said[s] == "matches"]
        for group in (wrong, missing, right):
            rng.shuffle(group)
        derived = self.case.derived()

        def exhibit(slot, value):
            return {"kind": EXHIBIT[slot], "text": FACTS[slot][3].format(v=value)}

        def confront(slot):
            truth = self.case.facts[slot]
            return Beat("confront", slot, f"Show them the record about {FACTS[slot][0]}, which contradicts what they said. Then ask them to explain.",
                        expected=truth, exhibit=exhibit(slot, truth))

        def trap(slot):
            truth = self.case.facts[slot]
            false_value = rng.choice([v for v in FACTS[slot][1] if v != truth])
            return Beat("trap", slot, "Put this claim to the guest as something on your file and ask if it is right.",
                        expected=truth, exhibit=exhibit(slot, false_value))

        def derive(key):
            label, expected = derived[key]
            return Beat("derive", f"derived:{key}", f"Ask the guest {label}. They have to work it out from their card.", expected=expected)

        gap = [Beat("ask", missing[0], f"Ask the guest {FACTS[missing[0]][0]}; they left it out of their statement.", expected=self.case.facts[missing[0]])] if missing else []
        used = set(wrong[:2]) | {b.slot for b in gap}
        pool = right + [s for s in FACTS if s not in right and s not in used]
        trap_slots = [s for s in pool if s not in used][:2]
        seq: list[Beat] = []
        if wrong:
            seq.append(confront(wrong[0]))
        seq.append(trap(trap_slots[0]))
        if len(wrong) > 1:
            seq.append(confront(wrong[1]))
        seq.append(derive("at_incident"))
        seq.append(trap(trap_slots[1]))
        if not wrong and not missing:
            seq.append(derive("duration"))
        return (gap + seq)[:MAX_BEATS]

    def next_beat(self, now: float) -> Beat:
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        if self.phase == "statement":
            raise GameError("statement_first", "The guest's statement has not been recorded yet.")
        if self._pending is not None:
            p = self._pending
            return Beat(p.kind, p.slot, REPEAT_NOTE, expected=p.expected, exhibit=p.exhibit, repeat=True)
        if now - self.started_at >= BUDGET_S or self._issued >= MAX_BEATS or not self._plan:
            return Beat("wrap", instruction="The questioning is over.")
        self._pending = self._plan.pop(0)
        self._issued += 1
        return self._pending

    def log_answer(self, slot: str, verdict: str, quote: str, latency_ms: int | None = None) -> Entry | None:
        """Record an answer. Returns None when the first 'unclear' asks for a retry."""
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        beat = self._pending
        if beat is None or beat.slot != slot:
            raise GameError("no_such_question", "That isn't the question currently on the table.")
        if verdict not in ("matches", "contradicts", "unclear"):
            raise GameError("bad_verdict", "Verdict must be matches, contradicts or unclear.")
        quote = quote.strip()[:300]
        if not quote:
            raise GameError("no_quote", "Include the guest's own words as the quote.")
        if verdict == "unclear" and self._unclear_tries == 0:
            self._unclear_tries = 1  # one free retry: the persona rephrases, briefly
            return None
        if latency_ms is not None:
            latency_ms = max(0, min(int(latency_ms), 120_000))
        entry = Entry(slot, beat.kind, verdict, quote, self._label(slot), latency_ms, beat.exhibit["text"] if beat.exhibit else None)
        self.entries.append(entry)
        self._pending = None
        self._unclear_tries = 0
        return entry

    def set_tells(self, tells: dict) -> None:
        self.tells = tells

    def board(self, now: float) -> dict:
        pending = self._pending
        return {
            "phase": self.phase,
            "elapsed": int(now - self.started_at),
            "finished": self.finished,
            "pending": None if pending is None else {"slot": pending.slot, "kind": pending.kind, "exhibit": pending.exhibit},
            "entries": [e.__dict__ for e in self.entries],
        }

    # -- act 3: the verdict ------------------------------------------------------------
    def score(self) -> dict:
        def ratio(kinds):
            rows = [e for e in self.entries if e.kind in kinds]
            return (sum(e.verdict == "matches" for e in rows), len(rows))

        statement = [e for e in self.entries if e.kind == "statement"]
        recall = (sum(e.verdict == "matches" for e in statement), len(statement))
        timed = [e for e in self.entries if e.latency_ms is not None]
        quick = (sum(e.latency_ms <= SLOW_MS for e in timed), len(timed))
        parts: dict[str, tuple[float, tuple[float, float]]] = {
            "recall": (0.30, recall),
            "pressure": (0.25, ratio(("trap", "confront"))),
            "followups": (0.10, ratio(("ask", "derive"))),
            "composure": (0.20, quick),
        }
        if self.tells is not None:
            parts["hedging"] = (0.15, (max(0.0, HEDGE_LIMIT - self.tells["hedges"]), HEDGE_LIMIT))
        live = {k: v for k, v in parts.items() if v[1][1] > 0}
        total = None
        if live:
            weight = sum(w for w, _ in live.values())
            total = round(100 * sum(w * got / n for w, (got, n) in live.values()) / weight)
        outcome = None if total is None else ("cleared" if total >= PASS_SCORE else "charged")

        highlights = [f'On {e.label} you said "{e.quote}".' for e in statement if e.verdict == "contradicts"]
        highlights += [f'Shown the record on {e.label}, you stuck to "{e.quote}".' for e in self.entries if e.kind == "confront" and e.verdict == "contradicts"]
        highlights += [f"You agreed with a false claim about {e.label}." for e in self.entries if e.kind == "trap" and e.verdict == "contradicts"]
        if self.tells and self.tells["hedges"] >= 3:
            highlights.append(f"You hedged {self.tells['hedges']} times in your statement.")
        highlights += [f"You took {e.latency_ms / 1000:.1f} seconds to start answering {e.label}." for e in sorted(timed, key=lambda e: -(e.latency_ms or 0)) if (e.latency_ms or 0) > SLOW_MS]

        say = {"charged": "We have enough evidence to charge you.", "cleared": "Your alibi holds. You're free to go."}.get(outcome or "", "There wasn't enough said to reach a verdict.")
        slow = [e.latency_ms for e in timed if (e.latency_ms or 0) > SLOW_MS]
        return {
            "score": total,
            "outcome": outcome,
            "pass_score": PASS_SCORE,
            "say": say,
            "highlights": highlights[:3],
            "parts": {k: {"right": round(got, 2), "of": n} for k, (_, (got, n)) in parts.items()},
            "hesitations": {"count": len(slow), "of": len(timed), "slowest_ms": max(slow) if slow else None},
            "tells": self.tells,
            "evidence": [e.__dict__ for e in self.entries],
        }

    def finish(self) -> dict:
        self.finished = True
        self.phase = "done"
        self._pending = None
        return self.score()
