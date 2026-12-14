from backend.game import (
    BUDGET_S, FACTS, MAX_BEATS, PASS_SCORE, REPEAT_NOTE, SLOW_MS, Case, Game, GameError,
    generate_case, length_of_stay, minutes,
)

T0 = 1000.0


def verdict_for(beat, answers):
    if beat.kind == "probe":
        return "noted"
    return answers.get(beat.kind, "matches")


def play(game, answers, latency=None, now=T0):
    """Drive a game to the wrap. `answers` maps beat kind -> verdict (default matches)."""
    beats = []
    while True:
        beat = game.next_beat(now)
        if beat.kind == "wrap":
            return beats
        game.log_answer(beat.slot, verdict_for(beat, answers), "player words", latency)
        beats.append(beat)


def raises(code, fn):
    try:
        fn()
    except GameError as e:
        assert e.code == code, e.code
        return
    raise AssertionError(f"expected GameError({code})")


# --- case generation -------------------------------------------------------
def test_case_is_deterministic_per_seed():
    assert generate_case(7) == generate_case(7)


def test_different_seeds_give_different_games():
    assert len({repr(generate_case(s).facts) for s in range(30)}) > 25


def test_traps_are_always_false_and_on_distinct_slots():
    for seed in range(200):
        case = generate_case(seed)
        assert len({t.slot for t in case.traps}) == 2
        for trap in case.traps:
            assert trap.false_value != case.facts[trap.slot]
            assert trap.false_value in FACTS[trap.slot][1]


def test_card_has_eight_facts_and_never_leaks_traps():
    case = generate_case(3)
    card = case.card()
    assert len(card["facts"]) == 8 and card["incident_time"] in ("8:30 PM", "9:00 PM", "9:30 PM")
    for trap in case.traps:
        assert trap.claim not in repr(card)


def test_timeline_is_always_sensible():
    for seed in range(200):
        f = generate_case(seed).facts
        assert minutes(f["arrived_at"]) < minutes(f["left_at"])


# --- derived (reasoning) questions -----------------------------------------------
def make_case(**over):
    base = generate_case(1)
    facts = {**base.facts, **over.pop("facts", {})}
    return Case(base.seed, base.incident_id, base.title, base.blurb, over.pop("incident_time", base.incident_time), facts, base.traps, base.detail_topics)


def test_duration_is_computed_from_the_card():
    assert length_of_stay("7:35 PM", "9:00 PM") == "1 hour 25 minutes"
    assert length_of_stay("8:00 PM", "10:00 PM") == "2 hours"
    case = make_case(facts={"arrived_at": "7:50 PM", "left_at": "9:15 PM"})
    assert case.derived()["duration"][1] == "1 hour 25 minutes"


def test_where_at_incident_depends_on_when_you_left():
    still = make_case(incident_time="8:30 PM", facts={"left_at": "9:15 PM", "where": "the arcade"})
    assert still.derived()["at_incident"][1] == "the arcade"
    gone = make_case(incident_time="9:30 PM", facts={"left_at": "8:50 PM", "transport": "a taxi"})
    assert "on the way home" in gone.derived()["at_incident"][1] and "a taxi" in gone.derived()["at_incident"][1]


# --- the director: no circling -------------------------------------------------------
def test_first_beat_is_an_ask_and_repeat_does_not_repeat_the_question():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    again = game.next_beat(T0 + 1)
    assert first.kind == "ask" and again.repeat and again.slot == first.slot
    assert again.instruction == REPEAT_NOTE and "log_answer" in again.instruction


def test_a_clean_game_never_asks_about_the_same_topic_twice():
    for seed in range(60):
        game = Game.new(seed, T0)
        beats = play(game, {})
        # The only planned repeat is the recheck of an invented detail.
        slots = [b.slot for b in beats if b.kind != "recheck"]
        assert len(slots) == len(set(slots)), (seed, slots)
        assert len([b for b in beats if b.kind == "recheck"]) <= 1
        asked = {b.slot for b in beats if b.kind == "ask"}
        trapped = {b.slot for b in beats if b.kind == "trap"}
        assert not asked & trapped


def test_clean_run_has_variety_and_ends_with_wrap():
    game = Game.new(1, T0)
    kinds = {b.kind for b in play(game, {})}
    assert {"ask", "derive", "trap", "probe", "recheck"} <= kinds
    assert game.next_beat(T0).kind == "wrap"


def test_game_never_exceeds_the_beat_cap():
    for seed in range(40):
        assert len(play(Game.new(seed, T0), {"ask": "contradicts"})) <= MAX_BEATS


def test_wraps_when_time_budget_is_spent():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    game.log_answer(beat.slot, "matches", "words")
    assert game.next_beat(T0 + BUDGET_S).kind == "wrap"


def test_a_wrong_answer_brings_one_revisit_in_different_words():
    wrong = play(Game.new(5, T0), {"ask": "contradicts"})
    clean = play(Game.new(5, T0), {})
    assert "revisit" in {b.kind for b in wrong} and "revisit" not in {b.kind for b in clean}
    revisit = next(b for b in wrong if b.kind == "revisit")
    assert "different words" in revisit.instruction


def test_each_slot_is_pressed_at_most_once():
    revisits = [b for b in play(Game.new(5, T0), {"ask": "contradicts", "revisit": "contradicts"}) if b.kind == "revisit"]
    assert len({b.slot for b in revisits}) == len(revisits)


# --- validating what the persona sends ---------------------------------------
def test_log_without_a_question_is_refused():
    raises("no_such_question", lambda: Game.new(1, T0).log_answer("where", "matches", "x"))


def test_log_for_the_wrong_slot_is_refused():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    other = next(s for s in FACTS if s != beat.slot)
    raises("no_such_question", lambda: game.log_answer(other, "matches", "x"))


def test_verdict_rules():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    for bad in ("noted", "banana"):
        raises("bad_verdict", lambda bad=bad: game.log_answer(beat.slot, bad, "x"))


def test_empty_quote_is_refused():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    raises("no_quote", lambda: game.log_answer(beat.slot, "matches", "   "))


def test_first_unclear_gets_a_retry_second_is_recorded():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    assert game.log_answer(beat.slot, "unclear", "mumble") is None and not game.entries
    assert game.next_beat(T0).repeat
    entry = game.log_answer(beat.slot, "unclear", "still mumble")
    assert entry and entry.verdict == "unclear"


def test_probe_can_be_unclear_and_then_recheck_is_skipped():
    game = Game.new(2, T0)
    while (beat := game.next_beat(T0)).kind != "probe":
        game.log_answer(beat.slot, "matches", "w")
    game.log_answer(beat.slot, "unclear", "no idea")
    game.log_answer(beat.slot, "unclear", "really no idea")
    kinds = []
    while (b := game.next_beat(T0)).kind != "wrap":
        kinds.append(b.kind)
        game.log_answer(b.slot, "noted" if b.kind == "probe" else "matches", "w")
    assert "recheck" not in kinds


def test_nothing_works_after_finish():
    game = Game.new(1, T0)
    game.finish()
    raises("game_over", lambda: game.next_beat(T0))
    raises("game_over", lambda: game.log_answer("where", "matches", "x"))


# --- scoring and the pass mark ---------------------------------------------------------
def test_perfect_quick_run_is_cleared_with_100():
    game = Game.new(4, T0)
    play(game, {}, latency=900)
    r = game.finish()
    assert r["score"] == 100 and r["outcome"] == "cleared" and r["say"].startswith("Your alibi holds")


def test_everything_wrong_is_charged_with_the_exact_line():
    game = Game.new(4, T0)
    play(game, {"ask": "contradicts", "revisit": "contradicts", "derive": "contradicts", "trap": "contradicts", "recheck": "contradicts"}, latency=900)
    r = game.finish()
    assert r["outcome"] == "charged" and r["say"] == "We have enough evidence to charge you."


def test_pass_mark_is_85_and_below_is_charged():
    assert PASS_SCORE == 85

    def result(wrong_traps):
        game = Game.new(4, T0)
        play(game, {"trap": "contradicts"} if wrong_traps else {}, latency=900)
        return game.finish()

    assert result(False)["outcome"] == "cleared"
    charged = result(True)
    assert charged["score"] < PASS_SCORE and charged["outcome"] == "charged"


def test_long_pauses_alone_can_get_you_charged():
    game = Game.new(4, T0)
    play(game, {}, latency=SLOW_MS + 2500)  # every answer correct, every answer slow
    r = game.finish()
    assert r["hesitations"]["count"] == r["hesitations"]["of"] > 0
    assert r["score"] < PASS_SCORE and r["outcome"] == "charged"


def test_a_few_slow_answers_cost_points_but_not_the_case():
    fast = Game.new(4, T0)
    play(fast, {}, latency=900)
    mixed = Game.new(4, T0)
    for i in range(10):
        beat = mixed.next_beat(T0)
        if beat.kind == "wrap":
            break
        mixed.log_answer(beat.slot, verdict_for(beat, {}), "w", 6000 if i == 0 else 900)
    r = mixed.finish()
    assert r["score"] < fast.finish()["score"] and r["outcome"] == "cleared"


def test_highlights_quote_contradictions_and_name_slow_answers():
    game = Game.new(4, T0)
    first = game.next_beat(T0)
    game.log_answer(first.slot, "contradicts", "at the zoo", 7200)
    text = " ".join(game.finish()["highlights"])
    assert '"at the zoo"' in text and "7.2 seconds" in text


def test_falling_for_traps_costs_points():
    good = Game.new(4, T0)
    play(good, {}, latency=900)
    trapped = Game.new(4, T0)
    play(trapped, {"trap": "contradicts"}, latency=900)
    assert trapped.finish()["score"] < good.finish()["score"]
    assert trapped.score()["parts"]["traps"] == {"right": 0, "of": 2}


def test_changing_an_invented_detail_is_caught():
    game = Game.new(4, T0)
    play(game, {"recheck": "contradicts"}, latency=900)
    assert game.finish()["parts"]["details"] == {"right": 0, "of": 1}


def test_no_evidence_means_no_verdict_and_quotes_are_kept():
    assert Game.new(1, T0).finish()["outcome"] is None
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    game.log_answer(beat.slot, "matches", "at the bowling alley")
    assert game.score()["evidence"][0]["quote"] == "at the bowling alley"


def test_latency_is_clamped():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    assert game.log_answer(beat.slot, "matches", "w", latency_ms=10**9).latency_ms == 120_000


# --- volunteered details and the board -------------------------------------------------
def test_volunteered_detail_is_rechecked_later():
    game = Game.new(6, T0)
    beat = game.next_beat(T0)
    game.log_answer(beat.slot, "matches", "w")
    assert game.volunteer("and he was wearing a blue hat, I think").kind == "volunteer"
    seen = []
    while (b := game.next_beat(T0)).kind != "wrap":
        seen.append((b.kind, b.slot))
        game.log_answer(b.slot, "noted" if b.kind == "probe" else "matches", "w")
    assert ("recheck", "volunteer:1") in seen


def test_volunteer_ignores_noise_and_caps_at_two():
    game = Game.new(6, T0)
    assert game.volunteer("um") is None
    assert game.volunteer("a real extra detail one") is not None
    assert game.volunteer("a real extra detail two") is not None
    assert game.volunteer("a real extra detail three") is None


def test_board_shows_pending_question_and_entries():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    board = game.board(T0 + 12)
    assert board["pending"]["slot"] == beat.slot and board["elapsed"] == 12 and board["entries"] == []
    game.log_answer(beat.slot, "matches", "w")
    assert game.board(T0)["pending"] is None and len(game.board(T0)["entries"]) == 1
