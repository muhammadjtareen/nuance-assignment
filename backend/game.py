"""The Perfect Alibi: game engine. Pure logic, no web or Nuance imports.

A game is a seeded Case: an incident, eight true facts about the player's
made-up evening, two false "trap" claims, and the time of the incident (which
lets us ask reasoning questions built from the card). A Director feeds the
persona one Beat at a time, so the *app* owns the script, the timing and the
score; the persona only delivers each beat in its own words and reports what
it heard.

Honesty rules: the score is computed only from entries logged against a beat
the app issued; every entry keeps the player's own words as evidence; and the
hesitation rule (a slow start to an answer costs points) is stated to the
player before the game begins.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

BUDGET_S = 270  # stop asking after 4:30 so the verdict fits inside five minutes
MAX_BEATS = 10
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

# slot -> label, values, how the card states it, how a trap claims a (false) value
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

# Things the player has to invent on the spot (no ground truth: we test
# whether they repeat them consistently).
DETAIL_TOPICS = [
    "what the other person was wearing",
    "what you two talked about",
    "the name of someone who served you",
    "what music was playing",
    "what the place smelled like",
]

REPEAT_NOTE = (
    "This question is still open. If the guest has already answered it, call "
    "log_answer now with their words. If they have not, wait quietly. Do not "
    "repeat the question word for word; rephrase only if they ask."
)

VERDICTS = {"matches", "contradicts", "unclear", "noted"}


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
class Trap:
    slot: str
    false_value: str
    claim: str


@dataclass(frozen=True)
class Case:
    seed: int
    incident_id: str
    title: str
    blurb: str
    incident_time: str
    facts: dict[str, str]
    traps: tuple[Trap, ...]
    detail_topics: tuple[str, ...]

    def derived(self) -> dict[str, tuple[str, str]]:
        """Reasoning questions built from the card: key -> (label, expected)."""
        still_there = minutes(self.incident_time) < minutes(self.facts["left_at"])
        where = self.facts["where"] if still_there else f"already on the way home, by {self.facts['transport']}"
        return {
            "at_incident": (f"where you were at {self.incident_time}, when it happened", where),
            "duration": ("how long you stayed", length_of_stay(self.facts["arrived_at"], self.facts["left_at"])),
        }

    def card(self) -> dict:
        """What the player may see (never the traps)."""
        return {
            "title": self.title,
            "blurb": self.blurb,
            "incident_time": self.incident_time,
            "facts": [
                {"id": slot, "label": FACTS[slot][0], "text": FACTS[slot][2].format(v=value)}
                for slot, value in self.facts.items()
            ],
        }


def generate_case(seed: int) -> Case:
    rng = random.Random(seed)
    incident_id, title, blurb = rng.choice(INCIDENTS)
    facts = {slot: rng.choice(spec[1]) for slot, spec in FACTS.items()}
    trap_slots = rng.sample(list(FACTS), 2)
    traps = []
    for slot in trap_slots:
        false_value = rng.choice([v for v in FACTS[slot][1] if v != facts[slot]])
        traps.append(Trap(slot, false_value, FACTS[slot][3].format(v=false_value)))
    return Case(seed, incident_id, title, blurb, rng.choice(INCIDENT_TIMES), facts, tuple(traps), tuple(rng.sample(DETAIL_TOPICS, 2)))


@dataclass
class Beat:
    kind: str  # ask | revisit | derive | probe | recheck | trap | wrap
    slot: str | None = None
    instruction: str = ""
    expected: str | None = None
    claim: str | None = None
    repeat: bool = False

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", False)}


@dataclass
class Entry:
    slot: str
    kind: str
    verdict: str
    quote: str
    label: str
    latency_ms: int | None = None


@dataclass
class Game:
    case: Case
    started_at: float
    entries: list[Entry] = field(default_factory=list)
    finished: bool = False
    _plan: list[Beat] = field(default_factory=list)
    _pending: Beat | None = None
    _issued: int = 0
    _detail_quotes: dict[str, str] = field(default_factory=dict)
    _revisited: set[str] = field(default_factory=set)
    _unclear_tries: int = 0
    _volunteered: list[str] = field(default_factory=list)

    @classmethod
    def new(cls, seed: int, now: float) -> "Game":
        game = cls(generate_case(seed), now)
        game._plan = game._base_plan()
        return game

    # -- planning -----------------------------------------------------------
    def _base_plan(self) -> list[Beat]:
        rng = random.Random(self.case.seed + 1)
        trapped = {t.slot for t in self.case.traps}
        # Ask about facts that are NOT trapped, so no topic is raised twice.
        slots = [s for s in FACTS if s not in trapped]
        rng.shuffle(slots)
        derived = self.case.derived()

        def ask(s):
            return Beat("ask", s, f"Ask the guest {FACTS[s][0]}.", expected=self.case.facts[s])

        def derive(key):
            label, expected = derived[key]
            return Beat("derive", f"derived:{key}", f"Ask the guest {label}. They have to work it out from their card.", expected=expected)

        def trap(t):
            return Beat("trap", t.slot, "Put this claim to the guest and see whether they accept it or push back.",
                        expected=self.case.facts[t.slot], claim=t.claim)

        def probe(topic):
            return Beat("probe", f"detail:{topic}", f"Ask the guest about {topic}. It is not on their card, so they must invent it.")

        t0, t1 = self.case.traps
        d0, _ = self.case.detail_topics
        return [ask(slots[0]), ask(slots[1]), derive("at_incident"), trap(t0), probe(d0), ask(slots[2]),
                derive("duration"), trap(t1), Beat("recheck", f"detail:{d0}", ""), ask(slots[3])]

    # -- the persona's tools -------------------------------------------------
    def next_beat(self, now: float) -> Beat:
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        if self._pending is not None:
            p = self._pending
            return Beat(p.kind, p.slot, REPEAT_NOTE, expected=p.expected, claim=p.claim, repeat=True)
        if now - self.started_at >= BUDGET_S or self._issued >= MAX_BEATS or not self._plan:
            return Beat("wrap", instruction="The questioning is over. Call finish, then say the verdict line it gives you.")
        beat = self._plan.pop(0)
        if beat.kind == "recheck" and (beat.slot or "").startswith("detail:"):
            earlier = self._detail_quotes.get(beat.slot or "")
            if earlier is None:  # the guest never gave a usable detail: nothing to test
                return self.next_beat(now)
            beat.expected = earlier
            beat.instruction = f"Ask again about {beat.slot.split(':', 1)[1]}, casually, as if you forgot what they said."
        self._pending = beat
        self._issued += 1
        return beat

    def log_answer(self, slot: str, verdict: str, quote: str, latency_ms: int | None = None) -> Entry | None:
        """Record an answer. Returns None when the first 'unclear' asks for a retry."""
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        beat = self._pending
        if beat is None or beat.slot != slot:
            raise GameError("no_such_question", "That isn't the question currently on the table. Call next_beat for the next move.")
        if verdict not in VERDICTS:
            raise GameError("bad_verdict", "Verdict must be matches, contradicts, unclear or noted.")
        allowed = {"noted", "unclear"} if beat.kind == "probe" else {"matches", "contradicts", "unclear"}
        if verdict not in allowed:
            raise GameError("bad_verdict", f"For this question the verdict must be one of: {', '.join(sorted(allowed))}.")
        quote = quote.strip()[:300]
        if not quote:
            raise GameError("no_quote", "Include the guest's own words as the quote.")
        if verdict == "unclear" and self._unclear_tries == 0:
            self._unclear_tries = 1  # one free retry: the persona rephrases, briefly
            return None
        if slot.startswith("detail:"):
            label = slot.split(":", 1)[1]
        elif slot.startswith("volunteer:"):
            label = "something you said unprompted"
        elif slot.startswith("derived:"):
            label = self.case.derived()[slot.split(":", 1)[1]][0]
        else:
            label = FACTS[slot][0]
        if latency_ms is not None:
            latency_ms = max(0, min(int(latency_ms), 120_000))
        entry = Entry(slot, beat.kind, verdict, quote, label, latency_ms)
        self.entries.append(entry)
        self._pending = None
        self._unclear_tries = 0
        if beat.kind == "probe" and verdict == "noted":
            self._detail_quotes[slot] = quote
        if verdict == "contradicts" and beat.kind in ("ask", "revisit") and slot not in self._revisited:
            # Adaptive pressure: come back to a fact the guest got wrong, once.
            self._revisited.add(slot)
            self._plan.insert(1, Beat("revisit", slot, f"Return to {FACTS[slot][0]}, with some scepticism, in different words.", expected=self.case.facts[slot]))
        return entry

    def volunteer(self, quote: str) -> Entry | None:
        """Record something the player said unprompted (e.g. filling a silence).

        It becomes a claim to test later: the director schedules a recheck.
        """
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        quote = " ".join(quote.split())[:300]
        if len(quote) < 15 or len(self._volunteered) >= 2:
            return None
        slot = f"volunteer:{len(self._volunteered) + 1}"
        self._volunteered.append(quote)
        entry = Entry(slot, "volunteer", "noted", quote, "something you said unprompted")
        self.entries.append(entry)
        self._plan.insert(2, Beat("recheck", slot, "Bring up something they said unprompted earlier, quoting it back to them, and ask them to say more. Watch whether they stay consistent.", expected=quote))
        return entry

    def board(self, now: float) -> dict:
        pending = self._pending
        return {
            "elapsed": int(now - self.started_at),
            "finished": self.finished,
            "pending": None if pending is None else {"slot": pending.slot, "kind": pending.kind},
            "entries": [e.__dict__ for e in self.entries],
        }

    # -- the result ------------------------------------------------------------
    def score(self) -> dict:
        def ratio(kinds, verdict="matches"):
            rows = [e for e in self.entries if e.kind in kinds]
            return (sum(e.verdict == verdict for e in rows), len(rows))

        timed = [e for e in self.entries if e.latency_ms is not None and e.kind != "volunteer"]
        quick = (sum(e.latency_ms <= SLOW_MS for e in timed), len(timed))
        parts = {
            "memory": (0.35, ratio(("ask", "revisit", "derive"))),
            "traps": (0.25, ratio(("trap",))),
            "details": (0.20, ratio(("recheck",))),
            "composure": (0.20, quick),
        }
        live = {k: v for k, v in parts.items() if v[1][1] > 0}
        total = None
        if live:
            weight = sum(w for w, _ in live.values())
            total = round(100 * sum(w * got / n for w, (got, n) in live.values()) / weight)
        outcome = None if total is None else ("cleared" if total >= PASS_SCORE else "charged")

        ordered = sorted(timed, key=lambda e: -(e.latency_ms or 0))
        highlights = [f'On {e.label} you said "{e.quote}".' for e in self.entries if e.verdict == "contradicts"]
        highlights += [f"You took {e.latency_ms / 1000:.1f} seconds to start answering {e.label}." for e in ordered if (e.latency_ms or 0) > SLOW_MS]

        if outcome == "charged":
            say = "We have enough evidence to charge you."
        elif outcome == "cleared":
            say = "Your alibi holds. You're free to go."
        else:
            say = "There wasn't enough said to reach a verdict."
        hes = [e.latency_ms for e in timed if (e.latency_ms or 0) > SLOW_MS]
        return {
            "score": total,
            "outcome": outcome,
            "pass_score": PASS_SCORE,
            "say": say,
            "highlights": highlights[:3],
            "parts": {k: {"right": got, "of": n} for k, (_, (got, n)) in parts.items()},
            "hesitations": {"count": len(hes), "of": len(timed), "slowest_ms": max(hes) if hes else None},
            "evidence": [e.__dict__ for e in self.entries],
        }

    def finish(self) -> dict:
        self.finished = True
        self._pending = None
        return self.score()
