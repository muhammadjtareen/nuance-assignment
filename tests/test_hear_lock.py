from backend.game import Game, generate_case
from backend.hear import find_times, format_clock, parse_for

T0 = 1000.0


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
    g.log_answer(None, "matches", "um, uh, I guess it was around then")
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
            g.log_answer(None, "matches", "um, uh, I guess so" if len(g.entries) == 1 else "fine")
        else:
            g.log_answer(None, "matches", "fine")
    rapid = [b for b in beats if b.kind == "ask" and b.rapid]
    assert 1 <= len(rapid) <= 3 and rapid[0].say.startswith("Rapid fire.")
    traps = [b for b in beats if b.kind == "trap"]
    assert traps and traps[0].say.startswith("Something about")  # the shaky answer is what she leans on
