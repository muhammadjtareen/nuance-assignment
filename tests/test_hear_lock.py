from backend.game import Game, generate_case
from backend.hear import find_times, format_clock, parse_for

T0 = 1000.0


def _q(g, b, prefix=""):
    """A truthful, plain quote for whatever she just asked (the engine now checks closed-list answers itself)."""
    from backend.hear import KEYWORDS

    if b.kind == "trap":
        return "yes, that is right" if b.claim_true else "no, that is not right"
    if b.kind == "ask" and b.slot in KEYWORDS:
        return f"{prefix}{KEYWORDS[b.slot][g.case.facts[b.slot]][0]}".strip()
    return f"{prefix}fine".strip()


def _game():
    return Game(generate_case(5), T0)


def test_mixed_stt_times_are_read():
    assert [format_clock(t) for _, t in find_times("i got there at seven 50 pm")] == ["7:50 PM"]
    assert [format_clock(t) for _, t in find_times("around 7 50")] == ["7:50 PM"]


def test_bare_time_answers_the_open_time_question():
    pin = parse_for("Uh I might have been seven twenty.", _game().case, "arrived_at")["arrived_at"]
    assert pin["value"] == "7:20 PM"


def test_the_clean_quote_beats_garbled_speech_to_text():
    g = _game()
    beat = g.next_beat(T0)
    assert beat.slot == "arrived_at"
    g.hear("I arrived at 17 PM")  # what STT really produced for "seven fifty"
    g.log_answer(None, "contradicts", "I arrived at seven fifty PM.")
    assert g.heard["arrived_at"]["value"] == "7:50 PM"
    g.hear("I arrived at 17 PM, uh I arrived at 10 PM")  # later garbled transcripts must not redraw it
    assert g.heard["arrived_at"]["value"] == "7:50 PM"
    assert g.heard["arrived_at"]["previous"] == []


def test_she_calls_out_stumbling_and_it_costs_nothing():
    from backend.game import PROBES

    g = Game(generate_case(5), T0)
    assert g.next_beat(T0).kind == "ask"
    g.log_answer(None, "matches", "um, uh, it was right then")
    b = g.next_beat(T0)
    assert b.kind == "probe" and b.say in PROBES["stumble"]
    before = len(g.entries)
    assert g.log_answer(None, "unclear", "I'm just tired") is None
    assert len(g.entries) == before and g._pending is None
    assert g.next_beat(T0).kind != "probe"


def test_rapid_fire_round_and_her_hunch_and_the_case_charge():
    from backend.game import CHARGES, INCIDENTS

    assert {i[0] for i in INCIDENTS} <= set(CHARGES)
    g = Game(generate_case(5), T0)
    beats = []
    for _ in range(12):
        b = g.next_beat(T0)
        if b.kind == "wrap":
            break
        beats.append(b)
        if b.kind == "trap":
            g.log_answer(None, "matches", "yes, that is right" if b.claim_true else "no, that is not right")
        elif b.kind == "ask":
            g.log_answer(None, "matches", _q(g, b, "um, uh, I guess so " if len(g.entries) == 1 else ""))
        else:
            g.log_answer(None, "matches", _q(g, b))
    rapid = [b for b in beats if b.kind == "ask" and b.rapid]
    assert 1 <= len(rapid) <= 3 and rapid[0].say.startswith("I need a single word")
    traps = [b for b in beats if b.kind == "trap"]
    assert traps and traps[0].say.startswith("Something about")  # the shaky answer is what she leans on


def test_rapid_fire_round_runs_back_to_back_even_after_a_mistake():
    g = Game(generate_case(5), T0)
    kinds = []
    for i in range(8):
        b = g.next_beat(T0)
        if b.kind == "wrap":
            break
        kinds.append((b.kind, b.rapid))
        if b.kind == "ask":
            # the third question is answered wrongly: a confrontation must wait for the end of the round
            g.log_answer(None, "contradicts" if len([k for k in kinds if k[0] == "ask"]) == 3 else "matches", _q(g, b))
        else:
            g.log_answer(None, "matches", "no, that is not right")
    rapid_idx = [i for i, k in enumerate(kinds) if k == ("ask", True)]
    assert len(rapid_idx) == 3 and rapid_idx[-1] - rapid_idx[0] == 2


def test_the_goodbye_follows_the_verdict_both_ways():
    from backend.persona import wrap_prompt

    assert "not a suspect anymore" in wrap_prompt({"statement": "Your alibi holds.", "summary": "", "outcome": "cleared"})
    assert "Goodbye" in wrap_prompt({"statement": "We have enough evidence to charge you.", "summary": "", "outcome": "charged"})


def test_she_can_read_their_own_words_back_and_standing_by_them_is_right():
    seen = False
    for seed in range(40):
        g = Game(generate_case(seed), T0)
        for _ in range(12):
            b = g.next_beat(T0)
            if b.kind == "wrap":
                break
            if b.kind == "trap" and b.exhibit["kind"] == "Your own words":
                seen = True
                g.log_answer(None, "matches", "yes I stand by that")
                assert g.entries[-1].verdict == "matches"
                break
            if b.kind == "trap":
                g.log_answer(None, "matches", "yes, that is right" if b.claim_true else "no, that is not right")
            else:
                g.log_answer(None, "matches", "I was there at the usual place")
    assert seen


def test_a_vague_answer_in_the_rapid_round_is_not_asked_twice():
    g = Game(generate_case(5), T0)
    for _ in range(10):
        b = g.next_beat(T0)
        if b.kind == "ask" and b.rapid:
            break
        g.log_answer(None, "matches", _q(g, b))
    assert b.rapid
    entry = g.log_answer(None, "unclear", "normal food")
    assert entry is not None and entry.verdict == "unclear"  # recorded; no "I'll ask again"
    assert g.next_beat(T0).slot != b.slot


def test_the_cutoff_line_matches_the_outcome_and_the_endpoint_serves_it():
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.persona import cutoff_prompt

    assert "still a suspect" in cutoff_prompt({"outcome": "charged"}) and "another meeting" in cutoff_prompt({"outcome": "charged"})
    assert "no longer a suspect" in cutoff_prompt({"outcome": "cleared"})
    c = TestClient(app)
    gid = c.post("/api/game/new").json()["game_id"]
    out = c.post(f"/api/game/{gid}/finish?cutoff=true").json()
    assert "another meeting" in out["prompt"]


def test_she_nitpicks_vague_wording_and_a_clearer_answer_replaces_it():
    g = Game(generate_case(5), T0)
    first = g.next_beat(T0)
    assert first.slot == "arrived_at"
    truth = g.case.facts["arrived_at"]
    digits = truth.replace(" PM", "")
    g.log_answer(None, "matches", f"I think I got there at {digits}")
    b = g.next_beat(T0)
    assert b.kind == "nitpick" and "Exactly when?" in b.say and "I think" in b.say
    before = len(g.entries)
    assert g.log_answer(None, "unclear", f"I got there at {digits} exactly") is None
    assert len(g.entries) == before and g.heard["arrived_at"]["value"] == truth and g.heard["arrived_at"]["previous"] == []


def test_the_memory_append_fits_nuances_limit_and_keeps_what_matters():
    from backend.persona import APPEND_LIMIT, compact_memory

    entries = [{"label": f"detail {i}", "quote": "a fairly long answer about this detail " * 3, "verdict": "matches" if i % 2 else "contradicts"} for i in range(12)]
    revs = [{"label": "when you arrived", "previous": ["7:20 PM"], "value": "8:00 PM"}]
    said = [f"A line she said number {i}, long enough to take some room in the block." * 2 for i in range(8)]
    m = compact_memory(entries, revs, said)
    assert len(m) <= APPEND_LIMIT == 1900
    assert "CHANGED STORY" in m and "7:20 PM" in m and "detail 11" in m and "You already said" in m


def test_the_spoken_verdict_is_shorter_than_the_written_one():
    from backend.game import _short_reason

    long = 'you said "I was at the place that I have always gone on a Friday evening with friends" about where you were at 8:00 PM, and the record says otherwise'
    short = _short_reason(long)
    assert len(short) < len(long) - 25 and "..." in short and short.endswith("but the record disagrees")
    assert _short_reason('you said "the library" about where, and the record says otherwise').startswith('you said "the library"')


def _played_game(face):
    g = Game(generate_case(5), T0)
    for _ in range(14):
        b = g.next_beat(T0)
        if b.kind == "wrap":
            break
        if b.kind in ("trap",):
            g.log_answer(None, "matches", "yes, that is right" if b.claim_true else "no, that is not right")
        else:
            g.log_answer(None, "matches", _q(g, b))
    g.set_tells({"hedges": 0, "hedge_terms": {}, "restarts": 0, "fillers": 0, "avg_turn_words": 9.0, "words": 90, "wpm": 140, "long_pauses": 0, "longest_pause_ms": None, "talkovers": 0, "connectors": 2, "reasons": 1, "sensory": 2, "specifics": 3, "answers": 6})
    if face is not None:
        asked = [e.slot for e in g.entries if e.kind == "ask"]
        g.set_face(face(asked))
    return g


def test_a_face_only_gives_you_away_when_the_answer_was_wrong():
    def play(face_on_true_answers):
        g = Game(generate_case(5), T0)
        for n in range(14):
            b = g.next_beat(T0)
            if b.kind == "wrap":
                break
            if b.kind == "trap":
                g.log_answer(None, "matches", "yes, that is right" if b.claim_true else "no, that is not right")
            else:
                g.log_answer(None, "contradicts" if (b.kind == "ask" and n in (0, 2)) else "matches", _q(g, b))
        g.set_tells({"hedges": 0, "hedge_terms": {}, "restarts": 0, "fillers": 0, "avg_turn_words": 9.0, "words": 90, "wpm": 140, "long_pauses": 0, "longest_pause_ms": None, "talkovers": 0, "connectors": 2, "reasons": 1, "sensory": 2, "specifics": 3, "answers": 6})
        wrong = {e.slot for e in g.entries if e.verdict == "contradicts"}
        right = {e.slot for e in g.entries if e.verdict == "matches" and e.slot in FACTS_SLOTS} - wrong
        ev = [{"kind": "smile", "slot": sl, "ms": 900} for sl in (right if face_on_true_answers else wrong)]
        g.set_face({"events": ev, "frames": 400, "present": 390})
        return g, wrong

    from backend.game import FACTS as FACTS_SLOTS

    smiling_on_truth, wrong = play(True)
    r1 = smiling_on_truth.finish()
    assert wrong and r1["face"]["smiles"] == 0 and r1["scorecard"]["face"]["word"] == "poker-faced"  # smiles on true answers are not held against you
    smiling_on_lies, wrong = play(False)
    r2 = smiling_on_lies.finish()
    assert r2["face"]["smiles"] == len(wrong) >= 1 and r2["scorecard"]["face"]["word"] == "tell-tale"
    assert r1["score"] - r2["score"] <= 6  # still light and capped


def test_no_face_data_means_no_face_score_at_all():
    r = _played_game(None).finish()
    assert r["face"] is None and r["scorecard"]["face"] is None and "poker face" not in r["parts"]
    short = _played_game(lambda asked: {"events": [{"kind": "smile", "slot": asked[0], "ms": 0}], "frames": 5, "present": 5}).finish()
    assert short["face"] is None  # too few frames to say anything


def test_stacked_tells_make_her_ask_again_and_a_different_second_answer_is_a_changed_story():
    g = Game(generate_case(5), T0)
    first = g.next_beat(T0)
    truth = g.case.facts["arrived_at"]
    digits = truth.replace(" PM", "")
    g.log_answer(None, "matches", f"um, uh, I got there at {digits}", 6000)
    g.note_tells(6000, f"um, uh, I got there at {digits}", ["smile"])
    b = g.next_beat(T0)
    assert b.kind == "again" and b.slot == "arrived_at" and b.say.endswith("?")
    before = len(g.entries)
    assert g.log_answer(None, "matches", "I got there at 8:30") is None  # a different time the second time
    assert len(g.entries) == before
    nxt = g.next_beat(T0)
    assert nxt.kind == "revision"  # her own two versions are put to them


def test_a_calm_answer_is_not_asked_again():
    g = Game(generate_case(5), T0)
    g.next_beat(T0)
    g.log_answer(None, "matches", "I got there at seven thirty five", 1200)
    assert g.note_tells(1200, "I got there at seven thirty five", []) == 0
    assert g.next_beat(T0).kind != "again"


def _reach(g, slot):
    """Play truthfully until she asks about `slot`."""
    for _ in range(14):
        b = g.next_beat(T0)
        assert b.kind != "wrap", f"never asked about {slot}"
        if b.kind == "ask" and b.slot == slot:
            return b
        g.log_answer(None, "matches", _q(g, b))
    raise AssertionError("did not reach the question")


def test_a_specific_answer_that_is_not_the_true_one_is_never_marked_right():
    g = Game(generate_case(5), T0)
    _reach(g, "where")
    e = g.log_answer(None, "matches", "I was at the swimming pool")  # the model got it wrong; the engine must not
    assert e.verdict == "contradicts"


def test_a_vague_answer_is_unclear_not_right_or_wrong():
    g = Game(generate_case(5), T0)
    _reach(g, "where")
    assert g.log_answer(None, "matches", "I was at the place") is None  # unclear: she asks once more


def test_the_true_answer_in_other_words_still_counts():
    from backend.hear import KEYWORDS

    g = Game(generate_case(5), T0)
    _reach(g, "where")
    word = KEYWORDS["where"][g.case.facts["where"]][0]
    assert g.log_answer(None, "contradicts", f"it was the {word}").verdict == "matches"  # even if the model slipped
