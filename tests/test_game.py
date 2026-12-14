from backend.game import (
    BUDGET_S, FACTS, MAX_BEATS, PASS_SCORE, REPEAT_NOTE, SLOW_MS, Case, Game, GameError,
    generate_case, length_of_stay, minutes,
)

T0 = 1000.0
QUICK = {"hedges": 0, "hedge_terms": {}, "restarts": 0, "words": 120, "wpm": 140, "long_pauses": 0, "longest_pause_ms": None, "talkovers": 0}


def raises(code, fn):
    try:
        fn()
    except GameError as e:
        assert e.code == code, e.code
        return
    raise AssertionError(f"expected GameError({code})")


def claims(game, wrong=(), missing=()):
    return [
        {"slot": s, "verdict": "contradicts" if s in wrong else "matches", "quote": f"I said {s}"}
        for s in FACTS if s not in missing
    ]


def started(seed=1, wrong=(), missing=()):
    game = Game.new(seed, T0)
    game.record_statement(claims(game, wrong, missing))
    return game


def play(game, answers=None, latency=900, now=T0):
    """Run act 2 to the wrap. `answers` maps beat kind -> verdict (default matches)."""
    answers = answers or {}
    beats = []
    while (beat := game.next_beat(now)).kind != "wrap":
        game.log_answer(beat.slot, answers.get(beat.kind, "matches"), "player words", latency)
        beats.append(beat)
    return beats


# --- the case ------------------------------------------------------------------
def test_case_is_deterministic_and_varied():
    assert generate_case(7) == generate_case(7)
    assert len({repr(generate_case(s).facts) for s in range(30)}) > 25


def test_card_has_eight_facts_and_an_incident_time():
    card = generate_case(3).card()
    assert len(card["facts"]) == 8 and card["incident_time"] in ("8:30 PM", "9:00 PM", "9:30 PM")


def test_timeline_is_always_sensible():
    for seed in range(200):
        f = generate_case(seed).facts
        assert minutes(f["arrived_at"]) < minutes(f["left_at"])


def make_case(**over):
    base = generate_case(1)
    return Case(base.seed, base.incident_id, base.title, base.blurb, over.pop("incident_time", base.incident_time), {**base.facts, **over.pop("facts", {})})


def test_duration_is_computed_from_the_card():
    assert length_of_stay("7:35 PM", "9:00 PM") == "1 hour 25 minutes"
    assert length_of_stay("8:00 PM", "10:00 PM") == "2 hours"
    assert make_case(facts={"arrived_at": "7:50 PM", "left_at": "9:15 PM"}).derived()["duration"][1] == "1 hour 25 minutes"


def test_where_at_incident_depends_on_when_you_left():
    still = make_case(incident_time="8:30 PM", facts={"left_at": "9:15 PM", "where": "the arcade"})
    assert still.derived()["at_incident"][1] == "the arcade"
    gone = make_case(incident_time="9:30 PM", facts={"left_at": "8:50 PM", "transport": "a taxi"})
    assert "on the way home" in gone.derived()["at_incident"][1] and "a taxi" in gone.derived()["at_incident"][1]


# --- act 1: the statement ---------------------------------------------------------
def test_questions_cannot_start_before_the_statement():
    raises("statement_first", lambda: Game.new(1, T0).next_beat(T0))


def test_statement_records_one_entry_per_slot_with_missing_marked():
    game = Game.new(1, T0)
    entries = game.record_statement(claims(game, wrong={"where"}, missing={"food", "paid_with"}))
    assert len(entries) == 8
    by = {e.slot: e for e in entries}
    assert by["where"].verdict == "contradicts" and by["food"].verdict == "missing" and by["food"].quote == "(not mentioned)"
    assert game.phase == "confront"


def test_statement_validation():
    def rec(c):
        return lambda: Game.new(1, T0).record_statement(c)

    raises("bad_slot", rec([{"slot": "shoe_size", "verdict": "matches", "quote": "x"}]))
    raises("bad_verdict", rec([{"slot": "where", "verdict": "missing", "quote": "x"}]))
    raises("no_quote", rec([{"slot": "where", "verdict": "matches", "quote": " "}]))
    raises("duplicate_slot", rec([{"slot": "where", "verdict": "matches", "quote": "a"}, {"slot": "where", "verdict": "matches", "quote": "b"}]))
    game = started()
    raises("statement_done", lambda: game.record_statement([]))


def test_an_empty_statement_is_all_missing_and_still_playable():
    game = Game.new(1, T0)
    game.record_statement([])
    assert {e.verdict for e in game.entries} == {"missing"}
    assert game.next_beat(T0).kind == "ask"


# --- act 2: the plan is built from what they said ----------------------------------
def test_mistakes_become_confrontations_with_the_true_record_on_screen():
    game = started(wrong={"where", "food"})
    beats = play(game)
    confronts = [b for b in beats if b.kind == "confront"]
    assert {b.slot for b in confronts} == {"where", "food"}
    for b in confronts:
        assert game.case.facts[b.slot] in b.exhibit["text"]  # the exhibit states the truth
        assert b.expected == game.case.facts[b.slot]


def test_omissions_become_a_gap_question_first():
    game = started(missing={"transport"})
    first = game.next_beat(T0)
    assert first.kind == "ask" and first.slot == "transport"


def test_traps_target_things_the_player_got_right_and_are_false():
    for seed in range(40):
        game = started(seed=seed, wrong={"where"}, missing={"food"})
        for b in play(game):
            if b.kind == "trap":
                assert game.case.facts[b.slot] not in b.exhibit["text"]  # the claim is false
                assert b.slot not in ("where", "food")  # aimed at slots they got right


def test_traps_and_confrontations_look_the_same_on_screen():
    beats = play(started(wrong={"where"}))
    for b in beats:
        if b.kind in ("trap", "confront"):
            assert set(b.exhibit) == {"kind", "text"}


def test_no_topic_is_raised_twice_and_the_plan_is_capped():
    for seed in range(60):
        for wrong, missing in (((), ()), (("where", "food", "left_at"), ("clothing",)), ((), ("where", "food"))):
            slots = [b.slot for b in play(started(seed, wrong, missing))]
            assert len(slots) == len(set(slots)) and len(slots) <= MAX_BEATS, (seed, slots)


def test_a_flawless_statement_gets_no_confrontation_but_still_gets_pressure():
    kinds = [b.kind for b in play(started())]
    assert "confront" not in kinds and kinds.count("trap") == 2 and "derive" in kinds


def test_repeat_does_not_repeat_the_question():
    game = started()
    first = game.next_beat(T0)
    again = game.next_beat(T0 + 1)
    assert again.repeat and again.slot == first.slot and again.instruction == REPEAT_NOTE


def test_wraps_when_time_budget_is_spent():
    game = started()
    beat = game.next_beat(T0)
    game.log_answer(beat.slot, "matches", "w")
    assert game.next_beat(T0 + BUDGET_S).kind == "wrap"


# --- validating what the persona sends -----------------------------------------------
def test_log_without_or_for_the_wrong_question_is_refused():
    game = started()
    raises("no_such_question", lambda: game.log_answer("where", "matches", "x"))
    beat = game.next_beat(T0)
    other = next(s for s in FACTS if s != beat.slot)
    raises("no_such_question", lambda: game.log_answer(other, "matches", "x"))


def test_verdict_and_quote_rules():
    game = started()
    beat = game.next_beat(T0)
    raises("bad_verdict", lambda: game.log_answer(beat.slot, "banana", "x"))
    raises("bad_verdict", lambda: game.log_answer(beat.slot, "noted", "x"))
    raises("no_quote", lambda: game.log_answer(beat.slot, "matches", "  "))


def test_first_unclear_gets_a_retry_second_is_recorded():
    game = started()
    beat = game.next_beat(T0)
    n = len(game.entries)
    assert game.log_answer(beat.slot, "unclear", "mumble") is None and len(game.entries) == n
    assert game.next_beat(T0).repeat
    assert game.log_answer(beat.slot, "unclear", "still").verdict == "unclear"


def test_nothing_works_after_finish():
    game = started()
    game.finish()
    raises("game_over", lambda: game.next_beat(T0))
    raises("game_over", lambda: game.log_answer("where", "matches", "x"))


def test_latency_is_clamped_and_exhibit_text_is_kept_as_evidence():
    game = started(wrong={"where"})
    beat = game.next_beat(T0)
    entry = game.log_answer(beat.slot, "matches", "ok fair", latency_ms=10**9)
    assert entry.latency_ms == 120_000 and entry.shown == beat.exhibit["text"]


# --- act 3: scoring and the pass mark ---------------------------------------------------
def result(game, tells=QUICK):
    if tells is not None:
        game.set_tells(tells)
    return game.finish()


def test_flawless_quick_run_is_cleared_with_100():
    game = started()
    play(game)
    r = result(game)
    assert r["score"] == 100 and r["outcome"] == "cleared" and r["say"] == "Your alibi holds. You're free to go."


def test_a_bad_statement_and_caving_is_charged_with_the_exact_line():
    game = started(wrong={"where", "food", "left_at", "clothing"}, missing={"paid_with"})
    play(game, {"confront": "contradicts", "trap": "contradicts", "derive": "contradicts", "ask": "contradicts"})
    r = result(game)
    assert r["outcome"] == "charged" and r["say"] == "We have enough evidence to charge you."


def test_pass_mark_is_85_and_one_mistake_can_cross_it():
    assert PASS_SCORE == 85
    clean = started()
    play(clean)
    assert result(clean)["outcome"] == "cleared"
    slip = started(wrong={"where", "food"})
    play(slip, {"confront": "contradicts", "trap": "contradicts"})
    r = result(slip)
    assert r["score"] < PASS_SCORE and r["outcome"] == "charged"


def test_long_pauses_alone_can_get_you_charged():
    game = started()
    play(game, latency=SLOW_MS + 3000)
    r = result(game)
    assert r["hesitations"]["count"] == r["hesitations"]["of"] > 0
    assert r["outcome"] == "charged" and "seconds to start answering" in " ".join(r["highlights"])


def test_hedging_costs_points_and_is_called_out():
    clean = started()
    play(clean)
    hedgy = started()
    play(hedgy)
    r = result(hedgy, {**QUICK, "hedges": 7, "hedge_terms": {"i think": 7}})
    assert r["score"] < result(clean)["score"] and "hedged 7 times" in " ".join(r["highlights"])
    assert r["parts"]["hedging"]["right"] == 0


def test_without_tells_the_hedging_part_is_absent():
    game = started()
    play(game)
    assert "hedging" not in result(game, tells=None)["parts"]


def test_highlights_quote_mistakes_and_doubling_down():
    game = started(wrong={"where"})
    play(game, {"confront": "contradicts"})
    text = " ".join(result(game)["highlights"])
    assert "I said where" in text


def test_no_evidence_means_no_verdict():
    r = Game.new(1, T0).finish()
    assert r["outcome"] is None and r["say"].startswith("There wasn't enough")


def test_board_exposes_phase_pending_question_and_exhibit():
    game = started(wrong={"where"})
    beat = game.next_beat(T0)
    board = game.board(T0 + 12)
    assert board["phase"] == "confront" and board["elapsed"] == 12
    assert board["pending"]["slot"] == beat.slot and board["pending"]["exhibit"] == beat.exhibit
    assert len(board["entries"]) == 8


# --- live listening feeds the statement ----------------------------------------------
def test_hear_updates_while_talking_and_stops_after_the_statement():
    game = Game.new(1, T0)
    heard = game.hear(f"We got there at {game.case.facts['arrived_at'].split()[0]} and went to the arcade")
    assert {h["slot"] for h in heard} >= {"arrived_at"}
    game.record_statement([])
    assert game.hear("anything else") == list(game.heard.values())  # frozen once recorded


def test_statement_entries_carry_the_claimed_value_for_the_timeline():
    game = Game.new(1, T0)
    game.hear("I left at ten o'clock and had ramen")
    game.record_statement([{"slot": "left_at", "verdict": "contradicts", "quote": "ten o'clock"}, {"slot": "where", "verdict": "matches", "quote": "x"}])
    by = {e.slot: e for e in game.entries if e.kind == "statement"}
    assert by["left_at"].value == "10:00 PM"  # from the listener
    assert by["where"].value == game.case.facts["where"]  # matches => they said the true value
    assert by["clothing"].value is None  # not mentioned


def test_fallback_scores_what_the_listener_heard_when_the_persona_never_reports():
    game = Game.new(1, T0)
    truth = game.case.facts
    game.hear(f"I arrived at {truth['arrived_at'].split()[0]} and wore a purple hoodie")
    game.record_statement([], use_heard=True)
    by = {e.slot: e.verdict for e in game.entries if e.kind == "statement"}
    assert by["arrived_at"] == "matches" and by["clothing"] in ("matches", "contradicts") and by["food"] == "missing"
