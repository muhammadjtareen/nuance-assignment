"""The Perfect Alibi: game engine. Pure logic, no web or Nuance imports.

One continuous, detective-led interview. The detective (the persona) speaks;
THE APP decides what she says next, from what the player has actually said:

  * a mistake is challenged straight away, with an exhibit pinned on the timeline;
  * the story is walked in order, skipping anything the player already volunteered;
  * false claims are aimed at things the player got RIGHT (do they cave?);
  * two reasoning questions are built from the card.

Answers to plain questions are read by the deterministic listener (hear.py), so
there is no tool round-trip and no dead air. The persona only reports on the
harder moves (exhibits, false claims, reasoning). The score comes from evidence
alone; 85 or more clears the player.

Honesty rules: the score is computed only from entries logged against a beat the
app issued; every entry keeps the player's own words; the persona never decides
the outcome; and the hesitation and hedging rules are stated before the game.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from .tells import HEDGE_LIMIT, count_fillers, count_hedges

BUDGET_S = 225  # stop asking new questions at 3:45, counted from pressing Start, so the verdict fits well inside five minutes
MAX_BEATS = 13
GRACE_S = 15  # an open question may run this long past the budget before we wrap
SLOW_MS = 4000  # an answer that starts later than this counts as a hesitation
PASS_SCORE = 85  # below this, the player is charged

INCIDENTS = [
    ("cupcake", "The Case of the Missing Cupcake", "a cupcake vanished from the bake-sale table at the community hall"),
    ("gnome", "The Garden Gnome Affair", "a prized garden gnome disappeared from the allotment gardens"),
    ("freezer", "The Unplugged Freezer", "the freezer at the village fête was unplugged and the ice cream melted"),
    ("trophy", "The Chess Club Trophy", "the chess club's plastic trophy went missing before the final"),
    ("stapler", "The Stapler Mystery", "the red stapler disappeared from the office break room"),
    ("pie", "The Vanishing Pie", "a cooling apple pie vanished from the bakery windowsill"),
    ("karaoke", "The Karaoke Microphone", "the karaoke microphone went missing in the middle of the pub quiz night"),
    ("duck", "The Mascot Mix-up", "the school football team's giant duck costume disappeared before the big game"),
    ("pumpkin", "The Champion Pumpkin", "the prize-winning pumpkin vanished from the county fair"),
    ("disco", "The Disco Ball Incident", "the disco ball went missing from the roller rink on retro night"),
    ("kite", "The Kite Festival Caper", "the record-breaking dragon kite disappeared from the festival tent"),
    ("slippers", "The Golden Slippers", "the golden slippers vanished from the amateur dance contest"),
]
INCIDENT_TIMES = ["8:15 PM", "8:30 PM", "9:00 PM", "9:30 PM", "9:45 PM"]
# She also talks about HOW the guest is speaking (never their body or feelings). One line per kind of tell.
# She picks at vague wording, quoting the guest's own words back at them. One challenge per kind of vagueness.
_APPROX = re.compile(r"\b(around|about|roughly|approximately|sometime|somewhere|ish)\b(?:\s+\w+){0,2}", re.I)
_UNSURE = re.compile(r"\b(i think|i guess|i believe|maybe|probably|i suppose|not sure|sort of|kind of)\b(?:\s+\w+){0,2}", re.I)
_VAGUE = re.compile(r"\b(some (?:food|drink|friends?|place)|something|stuff|whatever|the place|a friend|a friend of mine|normal food|a thing|some people)\b", re.I)
EXACTLY = {
    "arrived_at": "Exactly when?", "left_at": "Exactly when?", "where": "Where exactly?", "with_whom": "Who exactly? Give me a name.",
    "food": "Which one exactly?", "drank": "Which one exactly?", "transport": "Which one exactly?", "clothing": "What exactly?",
}
NITPICKS = {
    "approx": ['You said "{w}". "{a}" is not a time or a place. {x}', 'Hold on. "{w}"? An honest alibi is not "{a}". {x}', '"{w}". That is a guess, not a memory. {x}'],
    "unsure": ['You said "{w}". Either you know or you do not. {x}', '"{w}"? You think. I do not want what you think. {x}', 'Hm. "{w}". People who were there do not guess. {x}'],
    "vague": ['"{w}". That tells me nothing. {x}', 'You said "{w}". I need something I can check. {x}', '"{w}"? Be specific. {x}'],
}
PROBES = {
    "stumble": ["You keep stumbling over your words. Any reason for that?", "You are tripping over your own words. Why is that?"],
    "slow": ["You took a long time to answer that. Any reason?", "That was a very long pause. What were you thinking about?", "Why did you need so long to answer that?"],
}
CHARGES = {
    "cupcake": "the unlawful removal of one cupcake", "gnome": "the abduction of one garden gnome", "freezer": "the criminal unplugging of a freezer",
    "trophy": "tampering with a plastic trophy", "stapler": "the disappearance of one red stapler", "pie": "the vanishing of one apple pie",
    "karaoke": "the unauthorised removal of a karaoke microphone", "duck": "the abduction of a giant duck costume", "pumpkin": "the disappearance of a champion pumpkin",
    "disco": "the removal of one disco ball", "kite": "the disappearance of a record-breaking kite", "slippers": "the theft of one pair of golden slippers",
}
RAPID_FROM, RAPID_TO = 2, 5  # asks number 3 to 5 are the rapid-fire round
CLAIM_CHANCE = 0.4  # how often the detective puts a TRUE claim to you (so "no" to everything is not a strategy)

# Other ways the file can word a claim about a slot: (kind of exhibit, template). The first is FACTS[slot][3].
ALT_CLAIMS = {
    "where": [("Security camera", "A security camera places you at {v} around eight o'clock."), ("Text message", "A friend's message says you were at {v} at eight.")],
    "with_whom": [("Witness statement", "A neighbour saw you that evening with {v}."), ("Photo", "A photo from the night shows you next to {v}.")],
    "food": [("Photo", "A photo from the night shows {v} in front of you."), ("Witness statement", "A witness remembers you with {v}.")],
    "arrived_at": [("Security camera", "The door camera caught you walking in at {v}."), ("Witness statement", "A witness says you came in at {v}.")],
    "left_at": [("Security camera", "The door camera caught you leaving at {v}."), ("Witness statement", "A witness says you walked out at {v}.")],
    "transport": [("Witness statement", "A witness saw you leave on {v}."), ("Security camera", "The street camera shows you leaving by {v}.")],
    "clothing": [("Security camera", "The camera footage shows you in {v}."), ("Photo", "A photo from the night shows you in {v}.")],
    "drank": [("Witness statement", "A witness saw you with {v}."), ("Photo", "A photo from the night shows {v} at your table.")],
}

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
    "drank": ("what you drank", ["a hot chocolate", "a lemonade", "an iced tea", "a ginger ale", "a black coffee", "a milkshake"],
              "You drank {v}.", "The staff remember you ordering {v}."),
}
EXHIBIT = {
    "where": "Witness statement", "with_whom": "Incident report", "food": "Staff statement",
    "arrived_at": "Doorman's log", "left_at": "Venue log", "transport": "Camera still",
    "clothing": "Witness statement", "drank": "Staff statement",
}

CORE_ORDER = ["arrived_at", "where", "with_whom", "food", "drank", "left_at", "transport", "clothing"]  # the evening, in order
REVISION_SLOTS = ["arrived_at", "where", "with_whom", "food", "left_at", "transport"]  # where the listener is reliable


def _short_reason(reason: str) -> str:
    """A reason as she says it aloud: quotes cut to a few words, and the stock endings made shorter."""
    def clip(m: "re.Match[str]") -> str:
        words = m.group(1).split()
        return '"' + (" ".join(words[:5]) + "..." if len(words) > 6 else m.group(1)) + '"'

    text = re.sub(r'"([^"]*)"', clip, reason)
    return text.replace(", and the record says otherwise", ", but the record disagrees")


def _same(a: str, b: str) -> bool:
    """The same answer: identical, or two clock times within the listener's tolerance."""
    if a == b:
        return True
    try:
        return abs(minutes(a) - minutes(b)) <= 5
    except (ValueError, IndexError):
        return False


# The exact words for each plain question. The persona says these; she does not invent her own.
QUESTIONS = {
    "arrived_at": ["When did you get there?", "What time did you show up?", "When did you arrive?"],
    "where": ["Where were you at eight o'clock?", "At eight o'clock, where exactly were you?", "Eight o'clock. Where were you?"],
    "with_whom": ["Who were you with?", "Who was with you that night?", "Who else was there?"],
    "food": ["What did you eat?", "What did you have to eat?", "What was on your plate?"],
    "drank": ["What did you drink?", "What were you drinking?", "What was in your glass?"],
    "left_at": ["When did you leave?", "What time did you head out?", "When did you walk out of there?"],
    "transport": ["How did you get home?", "How did you travel home?", "What did you take home?"],
    "clothing": ["What were you wearing?", "What did you have on?", "Describe what you wore."],
}
CONFRONT_TAILS = ["Explain that.", "Care to explain?", "How do you account for that?", "Walk me through that.", "That is not what you told me. Explain."]
TRAP_TAILS = ["Is that right?", "Does that sound right to you?", "Is that true?", "Think carefully. Is that right?"]  # all worded so that "no" means "I reject it"
MOODS = ["clipped, impatient and hard to impress", "quietly menacing, like a cop who already suspects you", "sarcastic and bored, like a cop who has heard it all", "weary, disappointed and relentless"]

REPEAT_ASK = "They did not give a usable answer. Press them once more on the same point, in different words, in one blunt sentence."

REPEAT_NOTE = (
    "This question is still open. If the guest has already answered it, call "
    "log_answer now with their words. If they have not, wait quietly. Do not "
    "repeat the question word for word; rephrase only if they ask."
)


_STRONG_NO = re.compile(r"\b(deny|denied|wrong|false|untrue|never|nope|nah)\b", re.I)
_NO = re.compile(r"(^|[.!?,]\s*)(no|not)\b|\b(not|n't|isn't|wasn't|didn't|doesn't|don't|haven't|hadn't|can't)\b", re.I)
_YES = re.compile(r"\b(yes|yeah|yep|yup|correct|true|sure|exactly|that is right|that's right|i did|i was there)\b", re.I)


def claim_polarity(answer: str) -> str | None:
    """Did they REJECT a claim put to them ("reject"), AGREE with it ("agree"), or can't we tell (None)?

    A deterministic check, because the model inverted this once ("No, it does not sound right to me"
    was scored as agreeing). Every false-claim question is worded so that "no" means "I reject it".
    """
    text = " ".join(answer.split())
    if _STRONG_NO.search(text):
        return "reject"
    no, yes = bool(_NO.search(text)), bool(_YES.search(text))
    if no and not yes:
        return "reject"
    if yes and not no:
        return "agree"
    if no and yes and re.match(r"\W*(no|nope|nah|not)\b", text, re.I):
        return "reject"  # "No, that's not right": it starts with a no
    return None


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
    kind: str  # ask | confront | revision | trap | derive | wrap
    slot: str | None = None
    instruction: str = ""
    expected: str | None = None
    exhibit: dict | None = None  # {"kind": "Venue log", "text": "..."} shown on screen and spoken
    repeat: bool = False
    say: str = ""  # the exact words she speaks for this move (after a few words of reaction)
    claim_true: bool = False  # a trap whose claim is TRUE: agreeing is right
    rapid: bool = False  # part of the rapid-fire round: the page shows a short countdown

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", False)}


@dataclass
class Entry:
    slot: str
    kind: str  # ask | confront | revision | trap | derive
    verdict: str  # matches | contradicts | unclear | missing
    quote: str
    label: str
    latency_ms: int | None = None
    shown: str | None = None  # the exhibit text the player was shown, if any
    value: str | None = None  # what the player claimed, normalised (e.g. "9:15 PM"), for the timeline
    volunteered: bool = False  # said before being asked (counts toward "detail")
    claim_true: bool = False  # a trap where the claim was true


@dataclass
class Game:
    case: Case
    started_at: float
    phase: str = "interview"  # interview -> done
    entries: list[Entry] = field(default_factory=list)
    tells: dict | None = None
    heard: dict = field(default_factory=dict)  # slot -> what the live listener caught
    finished: bool = False
    _pending: Beat | None = None
    _issued: int = 0
    _asked: dict = field(default_factory=dict)
    _confronted: set = field(default_factory=set)
    _trapped: set = field(default_factory=set)
    _probed: set = field(default_factory=set)
    _last_probe: int = -9
    _rapid_on: bool = False
    _replies: dict = field(default_factory=dict)  # answer number -> the reply already given, so a retried request is not logged twice
    _again: set = field(default_factory=set)
    _last_again: int = -9
    _last_tells: int = 0  # how many tells (slow start, hedges, vagueness, a face event) stacked up on the last answer
    face: dict | None = None  # measured on the guest's device: expression events, tied to the question being answered
    _nitpicked: set = field(default_factory=set)
    _last_nit: int = -9
    _said: list = field(default_factory=list)  # what the detective has said so far, so she never contradicts or repeats herself
    _derived: set = field(default_factory=set)
    _since_pressure: int = 0
    _unclear_tries: int = 0
    _locked: dict = field(default_factory=dict)  # slot -> the pin read from the persona's quote (clean text beats noisy speech-to-text)
    _hist: dict = field(default_factory=dict)  # slot -> versions given, as read from her quotes
    _seen: dict = field(default_factory=dict)  # slot -> every distinct version they have given, in order
    _revised: set = field(default_factory=set)

    @classmethod
    def new(cls, seed: int, now: float) -> "Game":
        return cls(generate_case(seed), now)

    # -- variety, seeded per case so a game is repeatable and different games differ -----------
    def _pick(self, key: str, options: list[str], offset: int = 0) -> str:
        rng = random.Random(f"{self.case.seed}:{key}")
        return options[(rng.randrange(len(options)) + offset) % len(options)]

    def ask_words(self, slot: str, offset: int = 0) -> str:
        return self._pick(f"q:{slot}", QUESTIONS[slot], offset)

    @property
    def mood(self) -> str:
        return self._pick("mood", MOODS)

    @property
    def order(self) -> list[str]:
        """The evening in a believable order, with the middle shuffled per game."""
        rng = random.Random(f"{self.case.seed}:order")
        extras = ["with_whom", "food", "drank", "transport", "clothing"]
        rng.shuffle(extras)
        kept = extras[:3]  # she never asks about everything on the card, so you can't just rehearse the order
        return ["arrived_at", "where", *[k for k in kept if k != "transport"], "left_at", *([k for k in kept if k == "transport"])]

    def _label(self, slot: str) -> str:
        if slot.startswith("derived:"):
            return self.case.derived()[slot.split(":", 1)[1]][0]
        return FACTS[slot][0]

    # -- listening ----------------------------------------------------------------
    def hear(self, text: str) -> list[dict]:
        """Live listening while the player talks: deterministic, tested, never the persona."""
        if self.finished:
            return list(self.heard.values())
        from . import hear  # local import: hear.py imports this module

        parsed = hear.parse(text[:8000], self.case)
        for slot, pin in parsed.items():
            if slot in self._locked:
                continue
            seen = self._seen.setdefault(slot, [])
            for v in [*pin["previous"], pin["value"]]:
                if not any(_same(v, o) for o in seen):
                    seen.append(v)
            pin["previous"] = [v for v in seen if not _same(v, pin["value"])]
        for slot, pin in self._locked.items():
            parsed[slot] = dict(pin)  # speech-to-text garbles numbers ("seven fifty" -> "1050"); her quote does not
        self.heard = parsed
        return list(self.heard.values())

    def _lock_from_quote(self, slot: str, quote: str) -> None:
        """What she reports the guest said is the cleanest reading we get, so the board shows that."""
        if claim_polarity(quote) == "reject":
            return
        from . import hear

        for sl, pin in hear.parse_for(quote, self.case, slot).items():
            hist = self._hist.setdefault(sl, [])
            for v in [*pin["previous"], pin["value"]]:
                hist[:] = [o for o in hist if not _same(v, o)] + [v]
            pin["previous"] = [v for v in hist if not _same(v, pin["value"])]
            self._locked[sl] = pin
            self.heard[sl] = dict(pin)
            self._seen[sl] = list(hist)

    def said(self) -> list[str]:
        return list(self._said)

    def revisions(self) -> list[dict]:
        """Details they have changed their story on: every earlier version, then the current one."""
        out = []
        for slot in REVISION_SLOTS:
            pin = self.heard.get(slot)
            if pin and pin.get("previous"):
                out.append({"slot": slot, "label": FACTS[slot][0], "previous": pin["previous"], "value": pin["value"]})
        return out

    def _resolved(self) -> dict[str, Entry]:
        return {e.slot: e for e in self.entries if e.kind == "ask"}

    def _absorb(self) -> None:
        """Things the player volunteered before being asked count as answered."""
        done = self._resolved()
        for slot in CORE_ORDER:
            pin = self.heard.get(slot)
            if pin and slot not in done and not (self._pending and self._pending.slot == slot):
                self.entries.append(Entry(slot, "ask", pin["verdict"], pin["quote"], FACTS[slot][0], value=pin["value"], volunteered=True))

    def turn(self, text: str, latency_ms: int | None = None) -> dict:
        """The player finished speaking. Resolve a plain question from what the listener caught."""
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        self.hear(text)
        beat = self._pending
        if beat is not None and beat.kind in ("probe", "nitpick", "again"):
            self._pending = None
            return {"resolved": True, "final": True}
        if beat is None or beat.kind != "ask":
            return {"resolved": False, "final": False, "waiting": beat is not None}
        pin = self.heard.get(beat.slot)
        if latency_ms is not None:
            latency_ms = max(0, min(int(latency_ms), 120_000))
        if pin:
            self.entries.append(Entry(beat.slot, "ask", pin["verdict"], pin["quote"], FACTS[beat.slot][0], latency_ms, value=pin["value"]))
            self._pending = None
            return {"resolved": True, "final": True}
        if self._asked.get(beat.slot, 1) >= 2:
            self.entries.append(Entry(beat.slot, "ask", "missing", "(no usable answer)", FACTS[beat.slot][0], latency_ms))
            self._pending = None
            return {"resolved": False, "final": True}
        return {"resolved": False, "final": False}

    # -- choosing what the detective does next --------------------------------------------
    def _exhibit(self, slot: str, value: str) -> dict:
        options = [(EXHIBIT[slot], FACTS[slot][3]), *ALT_CLAIMS.get(slot, [])]
        kind, template = self._pick(f"exhibit:{slot}:{value}", options)
        return {"kind": kind, "text": template.format(v=value)}

    def _claim(self, slot: str, rng: random.Random) -> tuple[dict, bool]:
        """A claim for the detective to lean on: usually false, sometimes true (the guest has to tell which)."""
        truth = self.case.facts[slot]
        is_true = rng.random() < CLAIM_CHANCE
        value = truth if is_true else rng.choice([v for v in FACTS[slot][1] if v != truth])
        return self._exhibit(slot, value), is_true

    def _next_ask(self, done: dict) -> Beat | None:
        for slot in self.order:
            if slot not in done:
                rapid = RAPID_FROM <= len(done) < RAPID_TO
                lead = ""
                if rapid:
                    lead = "I need a single word from you on each of these. Nothing more. " if len(done) == RAPID_FROM else self._pick(f"rapid:{slot}", ["Just the answer. ", "One word. ", "Next. Short. ", "Faster. "])
                if rapid:
                    self._rapid_on = True
                return Beat("ask", slot, f"Ask the guest {FACTS[slot][0]}.", expected=self.case.facts[slot], say=lead + self.ask_words(slot), rapid=rapid)
        return None

    def _playback(self, slot: str, rng: random.Random) -> Beat | None:
        """She reads their own earlier words back and asks if they stand by them (they were right, so standing by them is right)."""
        e = self._resolved().get(slot)
        if e is not None and self.entries and self.entries[-1] is e:
            return None  # never read back what they said a moment ago
        if slot in self._nitpicked:
            return None  # she has just picked at this answer: reading it back too would be a stutter
        if e is None or e.verdict != "matches" or e.volunteered or not (8 <= len(e.quote) <= 70) or self._shaky(e) > 0 or rng.random() > 0.45:
            return None
        text = f'Earlier you said: "{e.quote.strip(" .")}".'
        return Beat("trap", slot, "Read the guest's own earlier words back to them and ask if they stand by them.", expected=self.case.facts[slot],
                    exhibit={"kind": "Your own words", "text": text}, claim_true=True, say=f"{text} Do you stand by that?")

    @staticmethod
    def _shaky(e: "Entry") -> float:
        """How shaky an answer sounded: a slow start and hedges (0 = it sounded solid)."""
        return max(0.0, ((e.latency_ms or 0) - 2500) / 1000) + 2 * (sum(count_hedges(e.quote).values()) + count_fillers(e.quote))

    def note_tells(self, latency_ms: int | None, quote: str, face_kinds: list[str]) -> int:
        """Several cues, not one: a detective gets suspicious when they stack up."""
        points = 0
        if (latency_ms or 0) > SLOW_MS:
            points += 1
        if sum(count_hedges(quote).values()) + count_fillers(quote) >= 2:
            points += 1
        if _APPROX.search(quote) or _UNSURE.search(quote) or _VAGUE.search(quote):
            points += 1
        if any(k in ("smile", "away", "tense", "brows") for k in face_kinds):
            points += 1
        self._last_tells = points
        return points

    def _again_beat(self) -> Beat | None:
        """The old detective's trick: when the cues stack up, ask the same thing again in other words and listen for a change."""
        if self._last_tells < 2 or len(self._again) >= 2 or self._issued - self._last_again < 3 or not self.entries:
            return None
        e = self.entries[-1]
        if e.kind != "ask" or e.verdict != "matches" or e.volunteered or e.slot in self._again or e.slot in self._nitpicked or e.slot not in EXACTLY:
            return None
        self._again.add(e.slot)
        self._last_again = self._issued
        self._last_tells = 0
        lead = self._pick(f"again:{e.slot}", ["Let's go over that once more. ", "Say that again, slowly. ", "I want to hear that again. ", "Humour me. Once more. "])
        return Beat("again", e.slot, "Ask the same thing again in other words and listen for any change.", expected=self.case.facts[e.slot], say=lead + self.ask_words(e.slot, 1))

    def _nitpick(self) -> Beat | None:
        if len(self._nitpicked) >= 3 or self._issued - self._last_nit < 2 or self._issued - self._last_probe < 2 or not self.entries:
            return None
        e = self.entries[-1]
        if e.kind != "ask" or e.verdict != "matches" or e.volunteered or e.slot in self._nitpicked or e.slot not in EXACTLY:
            return None
        for kind, rx in (("approx", _APPROX), ("unsure", _UNSURE), ("vague", _VAGUE)):
            m = rx.search(e.quote)
            if m:
                break
        else:
            return None
        self._nitpicked.add(e.slot)
        self._last_nit = self._issued
        phrase = " ".join(m.group(0).split())
        template = self._pick(f"nit:{e.slot}", NITPICKS[kind])
        say = template.format(w=phrase, a=m.group(1).lower(), x=EXACTLY[e.slot])
        return Beat("nitpick", e.slot, "Pick at the vague wording and ask for the exact version.", expected="", say=say)

    def _probe(self) -> Beat | None:
        if len(self._probed) >= 2 or self._issued - self._last_probe < 3 or not self.entries:
            return None
        e = self.entries[-1]
        if e.kind not in ("ask", "derive") or e.volunteered:
            return None
        kind = None
        if "slow" not in self._probed and (e.latency_ms or 0) > SLOW_MS:
            kind = "slow"
        elif "stumble" not in self._probed and sum(count_hedges(e.quote).values()) + count_fillers(e.quote) >= 2:
            kind = "stumble"
        if kind is None:
            return None
        self._probed.add(kind)
        self._last_probe = self._issued
        return Beat("probe", "probe", "Remark, in one blunt sentence, on how they are speaking, and ask why.", expected="",
                    say=self._pick(f"probe:{kind}", PROBES[kind]))

    def _choose(self) -> Beat | None:
        done = self._resolved()
        rng = random.Random(self.case.seed * 31 + self._issued)

        # 0. The rapid-fire round runs back to back: no exhibits or remarks until it is over.
        if self._rapid_on and len(done) < RAPID_TO:
            nxt = self._next_ask(done)
            if nxt:
                return nxt
        self._rapid_on = False

        # 1. A changed story is put to them in their own words. (That counts as the challenge for that detail.)
        for rev in self.revisions():
            if rev["slot"] not in self._revised and rev["slot"] not in self._confronted and len(self._revised) < 2:
                self._revised.add(rev["slot"])
                self._confronted.add(rev["slot"])
                text = f"About {rev['label']}, you first said {rev['previous'][-1]}. Now you say {rev['value']}."
                return Beat("revision", rev["slot"], f"Put their own two versions of {rev['label']} to them and ask which is true.",
                            expected=self.case.facts[rev["slot"]], exhibit={"kind": "Your own words", "text": text}, say=f"{text} Which is true?")

        # 1b. A mistake is challenged straight away, with the record on screen.
        for slot, e in done.items():
            if e.verdict == "contradicts" and slot not in self._confronted and len(self._confronted) < 2:
                self._confronted.add(slot)
                truth = self.case.facts[slot]
                exhibit = self._exhibit(slot, truth)
                return Beat("confront", slot, f"Show them the record about {FACTS[slot][0]}, which contradicts what they said. Then ask them to explain.",
                            expected=truth, exhibit=exhibit, say=f"{exhibit['kind']}: {exhibit['text']} {self._pick('confront:' + slot, CONFRONT_TAILS)}")

        # 1b'. Several tells on an answer: ask it again, the way a detective checks a story.
        again = self._again_beat()
        if again:
            return again

        # 1c'. She picks at vague wording in what they just said.
        nit = self._nitpick()
        if nit:
            return nit

        # 1c. She calls out how they are speaking when they stumble or stall (unscored, and never about their body).
        probe = self._probe()
        if probe:
            return probe

        # 2. Every few questions, lean on something they got right (do they cave?).
        if self._since_pressure >= 2 and len(self._trapped) < 2:
            options = [s for s, e in done.items() if e.verdict == "matches" and s not in self._trapped]
            if options:
                # Her hunch: she leans on the answer that sounded the weakest (slow or hedged), and says so.
                weak = {s: self._shaky(done[s]) for s in options}
                slot, score = max(weak.items(), key=lambda kv: kv[1])
                hunch = score > 0 and not self._trapped
                if not hunch:
                    slot = rng.choice(options)
                self._trapped.add(slot)
                truth = self.case.facts[slot]
                playback = self._playback(slot, rng)
                if playback:
                    return playback
                exhibit, is_true = self._claim(slot, rng)
                lead = f"Something about {FACTS[slot][0]} bothers me. " if hunch else ""
                return Beat("trap", slot, "Put this claim to the guest as something on your file and ask if it is right.",
                            expected=truth, exhibit=exhibit, claim_true=is_true, say=f"{lead}{exhibit['text']} {self._pick('trap:' + slot, TRAP_TAILS)}")

        # 3. Reasoning built from their own times and places.
        if "at_incident" not in self._derived and {"where", "left_at"} <= set(done):
            self._derived.add("at_incident")
            label, expected = self.case.derived()["at_incident"]
            return Beat("derive", "derived:at_incident", f"Ask the guest {label}. They have to work it out from their story.", expected=expected,
                        say=self._pick("at_incident", [f"Where were you at {self.case.incident_time}, when it happened?", f"At {self.case.incident_time}, when it happened, where were you?"]))

        # 4. Walk the evening in order.
        nxt = self._next_ask(done)
        if nxt:
            return nxt

        # 5. Wind down with the second reasoning question and any false claim left.
        if "duration" not in self._derived and {"arrived_at", "left_at"} <= set(done):
            self._derived.add("duration")
            label, expected = self.case.derived()["duration"]
            return Beat("derive", "derived:duration", f"Ask the guest {label}. They have to work it out from their story.", expected=expected,
                        say=self._pick("duration", ["How long did you stay?", "How long were you there?"]))
        if len(self._trapped) < 2:
            options = [s for s, e in done.items() if e.verdict == "matches" and s not in self._trapped]
            if options:
                slot = rng.choice(options)
                self._trapped.add(slot)
                truth = self.case.facts[slot]
                playback = self._playback(slot, rng)
                if playback:
                    return playback
                exhibit, is_true = self._claim(slot, rng)
                return Beat("trap", slot, "Put this claim to the guest as something on your file and ask if it is right.",
                            expected=truth, exhibit=exhibit, claim_true=is_true, say=f"{exhibit['text']} {self._pick('trap:' + slot, TRAP_TAILS)}")
        return None

    def next_beat(self, now: float) -> Beat:
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        if self._pending is not None and now - self.started_at >= BUDGET_S + GRACE_S:
            self._pending = None  # out of time with a question still open: wrap up, don't keep asking
        if self._pending is not None:
            p = self._pending
            if p.kind == "ask":
                self._asked[p.slot] = self._asked.get(p.slot, 1) + 1
                return Beat("ask", p.slot, REPEAT_ASK, expected=p.expected, repeat=True, say=f"I'll ask again. {self.ask_words(p.slot, 1)}")
            return Beat(p.kind, p.slot, REPEAT_NOTE, expected=p.expected, exhibit=p.exhibit, repeat=True, say=p.say)
        self._absorb()
        if now - self.started_at >= BUDGET_S or self._issued >= MAX_BEATS:
            return Beat("wrap", instruction="The questioning is over.")
        beat = self._choose()
        if beat is None:
            return Beat("wrap", instruction="The questioning is over.")
        self._pending = beat
        self._said.append(beat.say)
        self._issued += 1
        if beat.kind == "ask":
            self._asked[beat.slot] = 1
            self._since_pressure += 1
        else:
            self._since_pressure = 0
        return beat

    def log_answer(self, slot: str | None, verdict: str, quote: str, latency_ms: int | None = None) -> Entry | None:
        """The persona reports how the player's answer compares with the file (any kind of move).

        Returns None when the first 'unclear' asks for a retry.
        """
        if self.finished:
            raise GameError("game_over", "The game is already over.")
        beat = self._pending
        if beat is None:
            raise GameError("no_such_question", "There is no open question right now. Wait for the next instruction.")
        slot = slot or beat.slot  # she reports on the open question; she doesn't need to name it
        if beat.slot != slot:
            raise GameError("no_such_question", f"The open question's slot is \"{beat.slot}\", not \"{slot}\". Report it again with that slot.")
        if verdict not in ("matches", "contradicts", "unclear"):
            raise GameError("bad_verdict", "Verdict must be matches, contradicts or unclear.")
        quote = quote.strip()[:300]
        if not quote:
            raise GameError("no_quote", "Include the guest's own words as the quote.")
        if beat.kind == "again":  # the same question asked again: a different answer now shows up as a changed story
            self._lock_from_quote(beat.slot, quote)
            self._pending = None
            self._unclear_tries = 0
            return None
        if beat.kind == "nitpick":  # a demand for precision: the clearer answer replaces the vague one, and nothing is scored
            self._hist.pop(beat.slot, None)
            self._locked.pop(beat.slot, None)
            self._seen.pop(beat.slot, None)
            self._lock_from_quote(beat.slot, quote)
            self._pending = None
            self._unclear_tries = 0
            return None
        if beat.kind == "probe":  # just a remark about how they speak: any reply closes it, nothing is scored
            self._pending = None
            self._unclear_tries = 0
            return None
        verdict = self._cross_check(beat, verdict, quote)
        if beat.kind == "trap":
            polarity = claim_polarity(quote)
            if beat.claim_true:  # the claim was TRUE: agreeing is right, denying is the mistake
                verdict = "matches" if polarity == "agree" else "contradicts" if polarity == "reject" else "unclear"
            elif polarity == "reject":
                verdict = "matches"  # they refused the false claim, whatever the model said
            elif polarity == "agree":
                verdict = "contradicts"
        if verdict == "unclear" and self._unclear_tries == 0 and not beat.rapid:  # no free retry in the rapid-fire round: she moves on
            self._unclear_tries = 1  # one free retry: the persona rephrases, briefly
            return None
        if latency_ms is not None:
            latency_ms = max(0, min(int(latency_ms), 120_000))
        value = (self.heard.get(slot) or {}).get("value")
        if value is None and verdict == "matches" and slot in self.case.facts:
            value = self.case.facts[slot]  # they said the true value
        entry = Entry(slot, beat.kind, verdict, quote, self._label(slot), latency_ms, beat.exhibit["text"] if beat.exhibit else None, value, claim_true=beat.claim_true)
        self.entries.append(entry)
        self._lock_from_quote(slot, quote)
        self._pending = None
        self._unclear_tries = 0
        return entry

    _TOWARDS_HOME = re.compile(r"\b(home|way|riding|cycling|cycled|bike|bicycle|taxi|cab|bus|tram|train|scooter|walking|walked|travel\w*|commut\w*)\b", re.I)

    def _cross_check(self, beat: Beat, verdict: str, quote: str) -> str:
        """The listener is deterministic about the values it knows. When it has a clear reading of a plain
        answer, it outranks the model (a real session had "I was at the public library" scored WRONG when
        the library was the truth). When it has no opinion, or the answer is negated, the model decides."""
        if claim_polarity(quote) == "reject":
            return verdict  # "I wasn't at the library" must not read as "library"
        if beat.kind == "ask":
            from . import hear

            pin = hear.parse(quote, self.case).get(beat.slot)
            if pin:
                return pin["verdict"]
            if verdict == "matches" and beat.slot in hear.KEYWORDS:
                # These answers come from a closed list, and the true one was not named. The model said "matches" to
                # "my friend Raul" for "your colleague Hugo": a specific answer that is not the true one is wrong;
                # a vague one ("my friend", "some food") is simply unclear.
                return "unclear" if _VAGUE.search(quote) else "contradicts"
            return verdict
        if beat.slot == "derived:at_incident":
            expected = beat.expected or ""
            if expected.startswith("already on the way home"):
                # They had left. "At home", "on my way", "cycling home" are all fair answers.
                return "matches" if self._TOWARDS_HOME.search(quote) else verdict
            from . import hear

            pin = hear.parse(quote, self.case).get("where")
            return pin["verdict"] if pin else verdict
        return verdict

    def set_tells(self, tells: dict) -> None:
        self.tells = tells

    FACE_KINDS = ("smile", "brows", "tense", "away", "lost")

    def set_face(self, raw: dict | None) -> None:
        """Expression events measured on the guest's own device (nothing but these small numbers is sent here)."""
        if not isinstance(raw, dict):
            return
        events = []
        for e in (raw.get("events") or [])[:80]:
            if isinstance(e, dict) and e.get("kind") in self.FACE_KINDS:
                slot = e.get("slot")
                events.append({"kind": e["kind"], "slot": slot[:40] if isinstance(slot, str) else None, "ms": max(0, min(int(e.get("ms") or 0), 120_000))})
        self.face = {"events": events, "frames": max(0, min(int(raw.get("frames") or 0), 100_000)), "present": max(0, min(int(raw.get("present") or 0), 100_000))}

    def _face_summary(self) -> dict | None:
        """The face only counts against you while you were giving a wrong, unclear or off-story answer: a smile on a true
        answer is just a smile. (A game rule, not a lie detector.)"""
        if not self.face or self.face["frames"] < 30 or self.face["present"] < 20 or self.face["present"] < 0.3 * self.face["frames"]:
            return None  # too little of a face seen to say anything about it
        lies = {e.slot for e in self.entries if e.verdict in ("contradicts", "unclear", "missing") and e.slot in FACTS}
        leaks_ev = [e for e in self.face["events"] if e["kind"] in ("smile", "brows", "tense", "away") and e.get("slot") in lies]
        count = lambda k: sum(1 for e in leaks_ev if e["kind"] == k)  # noqa: E731
        leaking = sorted({e["slot"] for e in leaks_ev})
        return {
            "smiles": count("smile"), "brows": count("brows"), "tense": count("tense"), "away": count("away"),
            "lost": sum(1 for e in self.face["events"] if e["kind"] == "lost"),
            "away_s": round(sum(e["ms"] for e in leaks_ev if e["kind"] == "away") / 1000),
            "tainted": [FACTS[sl][0] for sl in leaking], "answers": len(lies), "clean": len(lies) - len(leaking),
        }

    def board(self, now: float) -> dict:
        pending = self._pending
        return {
            "phase": self.phase,
            "elapsed": int(now - self.started_at),
            "finished": self.finished,
            "pending": None if pending is None else {"slot": pending.slot, "kind": pending.kind, "exhibit": pending.exhibit, "rapid": pending.rapid},
            "entries": [e.__dict__ for e in self.entries],
        }

    # -- the verdict ----------------------------------------------------------------------
    def score(self) -> dict:
        def ratio(kinds):
            rows = [e for e in self.entries if e.kind in kinds]
            return (sum(e.verdict == "matches" for e in rows), len(rows))

        timed = [e for e in self.entries if e.latency_ms is not None]
        quick = (sum(e.latency_ms <= SLOW_MS for e in timed), len(timed))
        ask_rows = [e for e in self.entries if e.kind == "ask"]
        confronted_fixed = {e.slot for e in self.entries if e.kind in ("confront", "revision") and e.verdict == "matches"}
        recall_ratio = (sum(1.0 if e.verdict == "matches" else 0.5 if (e.verdict == "contradicts" and e.slot in confronted_fixed) else 0.0 for e in ask_rows), len(ask_rows))
        tracked = [sl for sl in REVISION_SLOTS if sl in self._seen]
        # Changing a story is suspicious. Correcting it to the truth once the record was shown is not.
        corrected = {sl for sl in tracked if sl in self._confronted and _same(self._seen[sl][-1], self.case.facts[sl])}
        revised = [sl for sl in tracked if len(self._seen[sl]) > 1 and sl not in corrected]
        recovered = {e.slot for e in self.entries if e.kind in ("confront", "revision") and e.verdict == "matches"}
        parts: dict[str, tuple[float, tuple[float, float]]] = {
            "recall": (0.30, recall_ratio),
            "pressure": (0.25, ratio(("trap", "confront", "revision"))),
            "followups": (0.10, ratio(("derive",))),
            "composure": (0.20, quick),
            "consistency": (0.10, (len(tracked) - len(revised), len(tracked))),
        }
        if self.tells is not None:
            parts["hedging"] = (0.05, (max(0.0, HEDGE_LIMIT - self.tells["hedges"]), HEDGE_LIMIT))
        face = self._face_summary()
        if face and face["answers"] > 0:
            # A light, capped rule (only over answers that were wrong or off-story): a face that gives you away costs a few points at most (a game rule, not a lie detector).
            parts["poker face"] = (0.07, (max(0.4, face["clean"] / face["answers"]) * face["answers"], face["answers"]))
        live = {k: v for k, v in parts.items() if v[1][1] > 0}
        total = None
        if live:
            weight = sum(w for w, _ in live.values())
            total = round(100 * sum(w * got / n for w, (got, n) in live.values()) / weight)
        outcome = None if total is None else ("cleared" if total >= PASS_SCORE else "charged")

        # The reasons, most damning first: a changed story (their own words), then what the record contradicts.
        asked = [e for e in self.entries if e.kind == "ask"]
        used: set[str] = set()

        def said(e: Entry) -> str:
            """The guest's words if they are short and not already quoted; otherwise the detail they claimed."""
            text = e.quote if len(e.quote) <= 60 and e.quote not in used else (e.value or e.quote[:60])
            used.add(e.quote)
            return text

        reasons = [f'you changed your story about {FACTS[sl][0]}, from "{self._seen[sl][0]}" to "{self._seen[sl][-1]}"' for sl in revised]
        reasons += [f'you said "{said(e)}" about {e.label}, and the record says otherwise' for e in asked if e.verdict == "contradicts" and e.slot not in recovered]
        reasons += [f'shown the record about {e.label}, you stuck to "{e.quote}"' for e in self.entries if e.kind in ("confront", "revision") and e.verdict == "contradicts"]
        reasons += [(f"you denied something true about {e.label}" if e.claim_true else f"you agreed with a false claim about {e.label}") for e in self.entries if e.kind == "trap" and e.verdict == "contradicts"]
        if face:
            if face["smiles"] >= 2:
                reasons.append(f"you smiled {face['smiles']} times while giving wrong answers, which gave you away")
            if face["away"] >= 2:
                reasons.append(f"you turned away from the camera {face['away']} times")
            if face["brows"] >= 2:
                reasons.append(f"you raised your eyebrows {face['brows']} times when pressed")
        if self.tells and self.tells["hedges"] >= 3:
            reasons.append(f"you hedged {self.tells['hedges']} times")
        reasons += [f"you took {e.latency_ms / 1000:.1f} seconds to start answering {e.label}" for e in sorted(timed, key=lambda e: -(e.latency_ms or 0)) if (e.latency_ms or 0) > SLOW_MS]
        highlights = [r[0].upper() + r[1:] + "." for r in reasons]
        spoken = [_short_reason(r) for r in reasons]

        def speak(items: list[str]) -> str:
            """Spoken as a short list she can deliver: 'First, … Second, … Third, …'."""
            if len(items) == 1:
                return f"because {items[0]}."
            words = ["First", "Second", "Third"]
            lead = "because of " + ("two things" if len(items) == 2 else "three things") + ". "
            return lead + " ".join(f"{words[i]}, {item}." for i, item in enumerate(items))

        say = {"charged": "We have enough evidence to charge you.", "cleared": "Your alibi holds. You're free to go."}.get(outcome or "", "There wasn't enough said to reach a verdict.")
        if outcome == "charged":
            statement = f"We have enough evidence to charge you, {speak(spoken[:3])}" if reasons else "We have enough evidence to charge you, because your story did not hold together."
        else:
            statement = say
        card = self._scorecard(ratio, quick, len(tracked), len(revised), outcome)
        summary = self._summary(card)
        slow = [e.latency_ms for e in timed if (e.latency_ms or 0) > SLOW_MS]
        return {
            "score": total,
            "outcome": outcome,
            "pass_score": PASS_SCORE,
            "say": say,
            "statement": statement,
            "summary": summary,
            "scorecard": card,
            "rank": self._rank(outcome, total, card),
            "face": face,
            "charge": CHARGES.get(self.case.incident_id),
            "moments": self._moments(),
            "highlights": highlights[:4],
            "revisions": [{"label": FACTS[sl][0], "versions": self._seen[sl]} for sl in revised],
            "parts": {k: {"right": round(got, 2), "of": n} for k, (_, (got, n)) in parts.items()},
            "hesitations": {"count": len(slow), "of": len(timed), "slowest_ms": max(slow) if slow else None},
            "tells": self.tells,
            "evidence": [e.__dict__ for e in self.entries],
        }

    def _moments(self) -> dict:
        """Her best and worst moment for the player, from the record."""
        best = next((e for e in self.entries if e.kind in ("trap", "confront", "revision") and e.verdict == "matches"), None)
        worst = next((e for e in self.entries if e.verdict == "contradicts" and e.kind != "probe"), None)
        fmt = lambda e: None if e is None else {"label": e.label, "quote": e.quote[:120], "kind": e.kind}  # noqa: E731
        return {"best": fmt(best), "worst": fmt(worst)}

    def _rank(self, outcome: str | None, total: int | None, card: dict) -> str | None:
        """A one-line title for the player, from things we measured."""
        if outcome is None or total is None:
            return None
        t = self.tells or {}
        if outcome == "cleared":
            if total >= 97:
                return "The Perfect Alibi"
            if (t.get("fillers", 0) + t.get("restarts", 0)) >= 6:
                return "Cleared, but shaky"
            return "The Novelist" if (card.get("story") or {}).get("score", 0) >= 8 else "Cool Customer"
        if any(len(v) > 1 for v in self._seen.values()):
            return "The Shapeshifter"
        if t.get("hedges", 0) >= 6:
            return "The Maybe Machine"
        if (t.get("fillers", 0) + t.get("restarts", 0)) >= 8:
            return "The Um Machine"
        if total < 50:
            return "Case Closed"
        return "Person of Interest"

    def _scorecard(self, ratio, quick, tracked: int, revised: int, outcome: str | None = None) -> dict:
        """Four plain ratings out of 10, each built from things we measured (never from a model's opinion)."""
        clamp = lambda x: max(0.0, min(1.0, x))  # noqa: E731
        word = lambda v, low, mid, high: None if v is None else (low if v < 4 else mid if v < 7 else high)  # noqa: E731

        recall, pressure = ratio(("ask",)), ratio(("trap", "confront", "revision", "derive"))
        r1 = recall[0] / recall[1] if recall[1] else None
        r2 = pressure[0] / pressure[1] if pressure[1] else None
        parts = [(0.6, r1), (0.4, r2)]
        live = [(w, v) for w, v in parts if v is not None]
        answers = None if not live else 10 * sum(w * v for w, v in live) / sum(w for w, _ in live)

        t = self.tells
        volunteered = sum(1 for e in self.entries if e.kind == "ask" and e.volunteered)
        avg = t.get("avg_turn_words") if t else None
        detail = None if avg is None else 10 * (0.6 * clamp((avg - 2) / 7) + 0.4 * clamp(volunteered / 2))

        count = (t.get("fillers", 0) + t.get("restarts", 0)) if t else None
        fluency = None if count is None else 10 * clamp(1 - count / 16)

        consistency = 1.0 if tracked == 0 else (tracked - revised) / tracked
        composure = quick[0] / quick[1] if quick[1] else 1.0
        convincing = None
        if answers is not None:
            convincing = 10 * (0.35 * consistency + 0.25 * answers / 10 + 0.20 * composure + 0.20 * (fluency / 10 if fluency is not None else 1.0))
            convincing = min(convincing, answers + 2.0)  # a story the record contradicts can't be convincing, however smooth
            if outcome == "charged":
                convincing = min(convincing, 6.5)  # and one that gets you charged isn't convincing at all

        def entry(v, *words, **extra):
            return None if v is None else {"score": round(v, 1), "word": word(v, *words), **extra}

        story = None
        if t and answers is not None:
            n = max(1, t.get("answers") or 1)
            sequence = clamp(t.get("connectors", 0) / max(1.0, n * 0.5))
            reasons = clamp(t.get("reasons", 0) / max(1.0, n * 0.25))
            vivid = clamp(t.get("sensory", 0) / max(1.0, n * 0.4))
            specifics = clamp(0.4 * clamp(((avg or 0) - 2) / 8) + 0.3 * clamp(t.get("specifics", 0) / max(1.0, n * 1.0)) + 0.3 * clamp(volunteered / 2))
            story = 10 * (0.20 * sequence + 0.10 * reasons + 0.20 * vivid + 0.20 * specifics + 0.15 * consistency + 0.15 * answers / 10)
            story = min(story, answers + 2.5)  # a story the record contradicts can't be compelling, however colourful
        face = self._face_summary()
        poker = None
        if face:
            poker = 10.0 if face["answers"] == 0 else 10 * face["clean"] / face["answers"]  # nothing wrong said, nothing to give away
        return {
            "face": entry(poker, "tell-tale", "steady", "poker-faced", smiles=face["smiles"] if face else None, brows=face["brows"] if face else None, away=face["away"] if face else None),
            "story": entry(story, "flat", "believable", "gripping", connectors=t.get("connectors") if t else None, reasons=t.get("reasons") if t else None, vivid=t.get("sensory") if t else None, specifics=t.get("specifics") if t else None),
            "answers": entry(answers, "weak", "fair", "strong"),
            "detail": entry(detail, "thin", "fair", "rich", words_per_answer=avg, volunteered=volunteered),
            "fillers": entry(fluency, "many", "some", "few", fillers=t.get("fillers", 0) if t else None, restarts=t.get("restarts", 0) if t else None),
            "convincing": entry(convincing, "unconvincing", "passable", "convincing"),
        }

    @staticmethod
    def _summary(card: dict) -> str:
        parts = []
        if card["answers"]:
            parts.append(f"your answers were {card['answers']['word']}")
        if card["detail"]:
            parts.append(f"your detail was {card['detail']['word']}")
        if card.get("story"):
            parts.append(f"your storytelling was {card['story']['word']}")
        if card["convincing"]:
            parts.append(f"your story was {card['convincing']['word']}")
        if not parts:
            return ""
        out = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f", and {parts[-1]}"
        extra = ""
        f = card["fillers"]
        if f and (f["fillers"] or 0) + (f["restarts"] or 0) >= 3:
            extra = f" You also stumbled or filled the air {(f['fillers'] or 0) + (f['restarts'] or 0)} times."
        return f"On the whole, {out}.{extra}"

    def finish(self) -> dict:
        self.finished = True
        self.phase = "done"
        self._pending = None
        return self.score()
