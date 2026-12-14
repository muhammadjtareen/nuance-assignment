from backend.game import (
    BUDGET_S, CORE_ORDER, GRACE_S, FACTS, MAX_BEATS, PASS_SCORE, REPEAT_ASK, REPEAT_NOTE, SLOW_MS, Case, Game, GameError,
    INCIDENT_TIMES, generate_case, length_of_stay, minutes, claim_polarity, TRAP_TAILS,
)
from backend.hear import KEYWORDS

T0 = 1000.0
QUICK = {"hedges": 0, "hedge_terms": {}, "restarts": 0, "fillers": 0, "avg_turn_words": 9.0, "words": 120, "wpm": 140, "long_pauses": 0, "longest_pause_ms": None, "talkovers": 0}


def raises(code, fn):
    try:
        fn()
    except GameError as e:
        assert e.code == code, e.code
        return
    raise AssertionError(f"expected GameError({code})")


def phrase(slot, value):
    """Words a player might say that the listener reads as `value` for `slot`."""
    if slot == "arrived_at":
        return f"I got there at {value.replace(' PM', '')} PM."
    if slot == "left_at":
        return f"I left at {value.replace(' PM', '')} PM."
    return f"It was {KEYWORDS[slot][value][0]}."


def wrong_value(case, slot):
    return next(v for v in FACTS[slot][1] if v != case.facts[slot])


class Player:
    """Plays the game by speaking text the listener can read."""

    def __init__(self, game, wrong=(), latency=900):
        self.game, self.wrong, self.latency, self.text = game, set(wrong), latency, ""

    def say(self, slot, value=None):
        value = value or self.game.case.facts[slot]
        self.text += " " + phrase(slot, value)

    def play(self, answers=None, now=T0):
        answers = answers or {}
        beats = []
        while (beat := self.game.next_beat(now)).kind != "wrap":
            beats.append(beat)
            if beat.kind == "ask":
                slot = beat.slot
                self.say(slot, wrong_value(self.game.case, slot) if slot in self.wrong else None)
                self.game.turn(self.text, self.latency)
            else:
                want = answers.get(beat.kind, "matches")
                quote = "player words"
                if beat.kind == "trap":  # a true claim is answered with yes, a false one with no
                    agree = beat.claim_true == (want == "matches")
                    quote = "yes, that is right" if agree else "no, that is not right"
                self.game.log_answer(beat.slot, want, quote, self.latency)
        return beats


def result(game, tells=QUICK):
    if tells is not None:
        game.set_tells(tells)
    return game.finish()


# --- the case ------------------------------------------------------------------
def test_case_is_deterministic_and_varied():
    assert generate_case(7) == generate_case(7)
    assert len({repr(generate_case(s).facts) for s in range(30)}) > 25


def test_card_has_eight_facts_and_an_incident_time():
    card = generate_case(3).card()
    assert len(card["facts"]) == 8 and card["incident_time"] in INCIDENT_TIMES


def test_timeline_is_always_sensible():
    for seed in range(200):
        f = generate_case(seed).facts
        assert minutes(f["arrived_at"]) < minutes(f["left_at"])


def make_case(**over):
    base = generate_case(1)
    return Case(base.seed, base.incident_id, base.title, base.blurb, over.pop("incident_time", base.incident_time), {**base.facts, **over.pop("facts", {})})


def test_duration_and_where_at_incident_are_computed_from_the_card():
    assert length_of_stay("7:35 PM", "9:00 PM") == "1 hour 25 minutes"
    assert length_of_stay("8:00 PM", "10:00 PM") == "2 hours"
    still = make_case(incident_time="8:30 PM", facts={"left_at": "9:15 PM", "where": "the arcade"})
    assert still.derived()["at_incident"][1] == "the arcade"
    gone = make_case(incident_time="9:30 PM", facts={"left_at": "8:50 PM", "transport": "a taxi"})
    assert "on the way home" in gone.derived()["at_incident"][1] and "a taxi" in gone.derived()["at_incident"][1]


# --- the detective leads ------------------------------------------------------------
def test_she_leads_with_the_first_question_in_story_order():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    assert first.kind == "ask" and first.slot == CORE_ORDER[0]


def test_a_plain_answer_is_read_by_the_listener_with_no_tool_call():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    out = game.turn(phrase(beat.slot, game.case.facts[beat.slot]), 700)
    assert out == {"resolved": True, "final": True}
    e = game.entries[0]
    assert e.kind == "ask" and e.verdict == "matches" and e.latency_ms == 700 and game.next_beat(T0).slot != beat.slot


def test_a_dodge_is_pressed_once_then_recorded_as_left_out():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    assert game.turn("well, you know how it is", 500) == {"resolved": False, "final": False}
    again = game.next_beat(T0)
    assert again.repeat and again.slot == beat.slot and again.instruction == REPEAT_ASK
    assert game.turn("honestly I can't say", 500) == {"resolved": False, "final": True}
    assert game.entries[0].verdict == "missing"
    assert game.next_beat(T0).slot != beat.slot


def test_a_mistake_is_challenged_straight_away_with_the_true_record():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    player = Player(game, wrong={first.slot})
    player.say(first.slot, wrong_value(game.case, first.slot))
    game.turn(player.text, 800)
    nxt = game.next_beat(T0)
    assert nxt.kind == "confront" and nxt.slot == first.slot
    assert game.case.facts[first.slot] in nxt.exhibit["text"] and nxt.expected == game.case.facts[first.slot]


def test_at_most_two_confrontations():
    kinds = [b.kind for b in Player(Game.new(2, T0), wrong=set(CORE_ORDER)).play()]
    assert kinds.count("confront") == 2


def test_things_volunteered_early_are_not_asked_again():
    game = Game.new(1, T0)
    player = Player(game)
    for slot in ("where", "with_whom", "food"):
        player.say(slot)
    game.hear(player.text)
    asked = []
    while (b := game.next_beat(T0)).kind != "wrap":
        asked.append((b.kind, b.slot))
        if b.kind == "ask":
            game.turn(player.text + " " + phrase(b.slot, game.case.facts[b.slot]), 800)
            player.say(b.slot)
        else:
            game.log_answer(b.slot, "matches", "w", 800)
    ask_slots = [s for k, s in asked if k == "ask"]
    assert not {"where", "with_whom", "food"} & set(ask_slots)
    assert {e.slot for e in game.entries if e.kind == "ask"} >= {"where", "with_whom", "food"}


def test_claims_target_things_the_player_got_right_and_are_true_or_false_as_flagged():
    for seed in range(40):
        game = Game.new(seed, T0)
        for b in Player(game, wrong={"where"}).play():
            if b.kind == "trap":
                if b.exhibit["kind"] == "Your own words":  # her read-back of their own earlier answer: true by construction
                    assert b.claim_true and b.say.endswith("Do you stand by that?")
                    continue
                assert (game.case.facts[b.slot] in b.exhibit["text"]) == b.claim_true
                assert any(e.slot == b.slot and e.verdict == "matches" for e in game.entries if e.kind == "ask")


def test_trap_and_confrontation_exhibits_look_the_same():
    for b in Player(Game.new(3, T0), wrong={"where"}).play():
        if b.kind in ("trap", "confront"):
            assert set(b.exhibit) == {"kind", "text"}


def test_reasoning_questions_come_once_their_ingredients_are_known():
    game = Game.new(1, T0)
    beats = Player(game).play()
    kinds = [b.slot for b in beats if b.kind == "derive"]
    assert kinds == ["derived:at_incident", "derived:duration"]
    order = [b.slot for b in beats]
    assert order.index("derived:at_incident") > order.index("left_at")


def test_no_question_is_asked_twice_and_the_game_is_capped():
    """Leaning on something you answered (a false claim) is pressure, not circling:
    but no plain question, confrontation or false claim may repeat."""
    for seed in range(60):
        for wrong in ((), ("where", "food", "left_at")):
            beats = Player(Game.new(seed, T0), wrong=wrong).play()
            for kind in ("ask", "confront", "trap", "derive"):
                slots = [b.slot for b in beats if b.kind == kind]
                assert len(slots) == len(set(slots)), (seed, kind, slots)
            assert len(beats) <= MAX_BEATS


def test_a_full_clean_game_covers_the_evening_with_pressure_in_between():
    kinds = [b.kind for b in Player(Game.new(1, T0)).play()]
    assert kinds.count("ask") == 6 and kinds.count("trap") == 2 and kinds.count("derive") == 2
    assert kinds[:2] == ["ask", "ask"] and "trap" in kinds[2:4]  # pressure starts early, not at the end


def test_wraps_when_time_budget_is_spent():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    game.turn(phrase(first.slot, game.case.facts[first.slot]), 500)
    assert game.next_beat(T0 + BUDGET_S).kind == "wrap"


def test_an_open_question_gets_a_short_grace_then_the_game_wraps():
    game = Game.new(1, T0)
    game.next_beat(T0)
    assert game.next_beat(T0 + BUDGET_S + 1).repeat  # still waiting for the answer
    assert game.next_beat(T0 + BUDGET_S + GRACE_S).kind == "wrap"


def test_repeat_of_a_hard_move_does_not_repeat_the_wording():
    game = Game.new(1, T0)
    Player(game, wrong={"arrived_at"}).say("arrived_at", wrong_value(game.case, "arrived_at"))
    game.next_beat(T0)
    game.turn(phrase("arrived_at", wrong_value(game.case, "arrived_at")), 500)
    confront = game.next_beat(T0)
    again = game.next_beat(T0 + 1)
    assert again.repeat and again.slot == confront.slot and again.instruction == REPEAT_NOTE


# --- validating what the persona sends (hard moves only) --------------------------------
def at_a_confrontation():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    game.turn(phrase(first.slot, wrong_value(game.case, first.slot)), 800)
    return game, game.next_beat(T0)


def test_log_validation():
    game, beat = at_a_confrontation()
    raises("no_such_question", lambda: game.log_answer("where" if beat.slot != "where" else "food", "matches", "x"))
    raises("bad_verdict", lambda: game.log_answer(beat.slot, "banana", "x"))
    raises("bad_verdict", lambda: game.log_answer(beat.slot, "noted", "x"))
    raises("no_quote", lambda: game.log_answer(beat.slot, "matches", "  "))


def test_first_unclear_gets_a_retry_second_is_recorded():
    game, beat = at_a_confrontation()
    n = len(game.entries)
    assert game.log_answer(beat.slot, "unclear", "mumble") is None and len(game.entries) == n
    assert game.next_beat(T0).repeat
    assert game.log_answer(beat.slot, "unclear", "still").verdict == "unclear"


def test_exhibit_text_and_clamped_latency_are_kept_as_evidence():
    game, beat = at_a_confrontation()
    entry = game.log_answer(beat.slot, "matches", "ok fair", latency_ms=10**9)
    assert entry.latency_ms == 120_000 and entry.shown == beat.exhibit["text"]


def test_nothing_works_after_finish():
    game = Game.new(1, T0)
    game.finish()
    raises("game_over", lambda: game.next_beat(T0))
    raises("game_over", lambda: game.turn("x", 1))
    raises("game_over", lambda: game.log_answer("where", "matches", "x"))


# --- the verdict -------------------------------------------------------------------------
def test_flawless_quick_game_is_cleared_with_100():
    game = Game.new(4, T0)
    Player(game).play()
    r = result(game)
    assert r["score"] == 100 and r["outcome"] == "cleared" and r["say"] == "Your alibi holds. You're free to go."


def test_a_bad_story_and_caving_is_charged_with_the_exact_line():
    game = Game.new(4, T0)
    Player(game, wrong=set(CORE_ORDER)).play({"confront": "contradicts", "trap": "contradicts", "derive": "contradicts"})
    r = result(game)
    assert r["outcome"] == "charged" and r["say"] == "We have enough evidence to charge you."


def test_pass_mark_is_85_and_slips_can_cross_it():
    assert PASS_SCORE == 85
    clean = Game.new(4, T0)
    Player(clean).play()
    assert result(clean)["outcome"] == "cleared"
    slip = Game.new(4, T0)
    Player(slip, wrong={"where", "food"}).play({"confront": "contradicts", "trap": "contradicts"})
    r = result(slip)
    assert r["score"] < PASS_SCORE and r["outcome"] == "charged"


def test_long_pauses_alone_can_get_you_charged():
    game = Game.new(4, T0)
    Player(game, latency=SLOW_MS + 3000).play()
    r = result(game)
    assert r["hesitations"]["count"] == r["hesitations"]["of"] > 0
    assert r["outcome"] == "charged" and "seconds to start answering" in " ".join(r["highlights"])


def test_hedging_costs_points_and_is_called_out():
    clean = Game.new(4, T0)
    Player(clean).play()
    hedgy = Game.new(4, T0)
    Player(hedgy).play()
    r = result(hedgy, {**QUICK, "hedges": 7, "hedge_terms": {"i think": 7}})
    assert r["score"] < result(clean)["score"] and "hedged 7 times" in " ".join(r["highlights"]) and r["parts"]["hedging"]["right"] == 0


def test_without_tells_the_hedging_part_is_absent():
    game = Game.new(4, T0)
    Player(game).play()
    assert "hedging" not in result(game, tells=None)["parts"]


def test_highlights_quote_the_players_own_words():
    game = Game.new(4, T0)
    Player(game, wrong={"arrived_at"}).play({"confront": "contradicts"})
    assert 'about when you arrived, and the record says otherwise' in " ".join(result(game)["highlights"])


def test_no_evidence_means_no_verdict():
    r = Game.new(1, T0).finish()
    assert r["outcome"] is None and r["say"].startswith("There wasn't enough")


def test_board_exposes_pending_question_and_exhibit():
    game, beat = at_a_confrontation()
    board = game.board(T0 + 12)
    assert board["elapsed"] == 12 and board["pending"]["slot"] == beat.slot and board["pending"]["exhibit"] == beat.exhibit
    assert len(board["entries"]) == 1


# --- her reports on plain questions (the persona-led loop) --------------------------------
def test_a_report_on_a_plain_question_records_it_with_the_claimed_value():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    game.hear("I arrived at 8:15 PM")
    entry = game.log_answer(beat.slot, "contradicts", "eight fifteen", 900)
    assert entry.kind == "ask" and entry.value == "8:15 PM" and entry.latency_ms == 900
    assert game.next_beat(T0).kind == "confront"  # the mistake is challenged on the same slot

    fresh = Game.new(1, T0)
    slot = fresh.next_beat(T0).slot
    assert fresh.log_answer(slot, "matches", "yes that").value == fresh.case.facts[slot]  # said the true value


def test_the_error_names_the_slot_she_should_have_used():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    try:
        game.log_answer("arrival_time", "unclear", "x")
    except GameError as e:
        assert e.code == "no_such_question" and f'"{beat.slot}"' in e.message
    else:
        raise AssertionError("expected an error")
    raises("no_such_question", lambda: Game.new(1, T0).log_answer("where", "matches", "x"))


# --- changed stories ---------------------------------------------------------------------
def test_the_weights_sum_to_one_and_pauses_count_for_a_fifth():
    import re
    src = open("backend/game.py").read()
    weights = [float(w) for w in re.findall(r'"(?:recall|pressure|followups|composure|consistency)": \(([0-9.]+),', src)]
    weights += [float(w) for w in re.findall(r'parts\["hedging"\] = \(([0-9.]+),', src)]
    assert abs(sum(weights) - 1.0) < 1e-9 and 0.20 in weights


def hear_both(game, first, second):
    game.hear(first)
    game.hear(first + " " + second)


def test_a_changed_story_is_remembered_and_the_old_version_is_kept():
    game = Game.new(1, T0)
    hear_both(game, "I got home by taxi.", "No wait, I rode my bike.")
    rev = game.revisions()
    assert len(rev) == 1 and rev[0]["slot"] == "transport" and rev[0]["previous"] == ["a taxi"] and rev[0]["value"] == "your bicycle"


def test_a_slip_of_the_listener_cannot_erase_what_was_said_earlier():
    game = Game.new(1, T0)
    game.hear("I got home by taxi, then I rode my bike")
    game.hear("I rode my bike")  # a later, shorter parse must not forget the taxi
    assert game.revisions()[0]["previous"] == ["a taxi"]


def test_a_changed_and_wrong_detail_is_challenged_once_not_twice():
    game = Game.new(1, T0)
    game.hear("I got home by taxi. Actually no, I rode my bike.")
    kinds = []
    beat = game.next_beat(T0)
    while beat.kind != "wrap" and len(kinds) < 14:
        kinds.append((beat.kind, beat.slot))
        game.log_answer(beat.slot, "matches", "w")
        beat = game.next_beat(T0)
    challenges = [k for k in kinds if k[1] == "transport" and k[0] in ("revision", "confront")]
    assert challenges == [("revision", "transport")]


def test_a_changed_story_is_confronted_with_their_own_words_and_only_twice():
    game = Game.new(1, T0)
    game.hear("I arrived at 7:20 PM. I got there at 8:00 PM. I got home by taxi, no, by bike. I left at 9:00 PM, no, 10:00 PM")
    beat = game.next_beat(T0)
    kinds = [beat.kind]
    while beat.kind != "wrap" and len(kinds) < 14:
        game.log_answer(beat.slot, "matches", "w")
        beat = game.next_beat(T0)
        kinds.append(beat.kind)
    assert kinds.count("revision") == 2


def test_the_revision_exhibit_quotes_both_versions():
    game = Game.new(1, T0)
    game.hear("I got home by taxi. Actually no, I rode my bike.")
    beat = game.next_beat(T0)
    assert beat.kind == "revision" and "a taxi" in beat.exhibit["text"] and "your bicycle" in beat.exhibit["text"]
    assert beat.exhibit["kind"] == "Your own words"


def test_changing_your_story_costs_consistency_and_is_a_stated_reason():
    steady = Game.new(4, T0)
    Player(steady).play()
    shifty = Game.new(4, T0)
    shifty.hear("I got home by taxi. Actually no, I rode my bike.")
    Player(shifty).play()
    r = result(shifty)
    assert r["score"] < result(steady)["score"] and r["revisions"][0]["versions"] == ["a taxi", "your bicycle"]
    assert 'you changed your story about how you got home, from "a taxi" to "your bicycle"' in " ".join(r["highlights"]).replace("You changed", "you changed")


# --- the closing statement ---------------------------------------------------------------
def test_the_charge_statement_gives_the_reasons_in_one_sentence():
    game = Game.new(4, T0)
    Player(game, wrong={"arrived_at", "where", "food"}).play({"confront": "contradicts", "trap": "contradicts"})
    r = result(game)
    assert r["statement"].startswith("We have enough evidence to charge you, because")
    assert "about when you arrived" in r["statement"] and r["statement"].endswith(".")
    assert r["say"] == "We have enough evidence to charge you."


def test_a_cleared_statement_is_just_the_release_line():
    game = Game.new(4, T0)
    Player(game).play()
    assert result(game)["statement"] == "Your alibi holds. You're free to go."


def test_the_statement_names_at_most_three_reasons():
    game = Game.new(4, T0)
    Player(game, wrong=set(CORE_ORDER), latency=SLOW_MS + 2000).play({"confront": "contradicts", "trap": "contradicts", "derive": "contradicts"})
    r = result(game, {**QUICK, "hedges": 9, "hedge_terms": {"i think": 9}})
    assert r["statement"].count("because") == 1 and "because of three things." in r["statement"]
    assert all(w in r["statement"] for w in ("First,", "Second,", "Third,")) and "Fourth" not in r["statement"]


def test_a_changed_story_is_the_first_reason_given():
    game = Game.new(4, T0)
    game.hear("I got home by taxi. Actually no, I rode my bike.")
    Player(game, wrong={"arrived_at", "where", "food"}).play({"confront": "contradicts", "revision": "contradicts", "trap": "contradicts"})
    statement = result(game)["statement"]
    assert statement.index("changed your story") < statement.index("the record says otherwise")
    assert "First, you changed your story" in statement


def test_every_move_carries_the_exact_words_she_should_say():
    game = Game.new(1, T0)
    seen = set()
    beat = game.next_beat(T0)
    for _ in range(14):
        assert beat.say, beat
        seen.add(beat.kind)
        game.log_answer(None, "contradicts" if beat.kind == "ask" and len(seen) == 1 else "matches", "w")  # no slot needed
        beat = game.next_beat(T0)
        if beat.kind == "wrap":
            break
    assert {"ask", "confront", "trap", "derive"} <= seen


def test_a_repeat_says_so_instead_of_pretending_it_is_new():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    assert game.log_answer(None, "unclear", "umm") is None
    again = game.next_beat(T0)
    assert again.repeat and again.say.startswith("I'll ask again.") and again.say != first.say


# --- variety: different games sound and flow differently, the same game is repeatable -----------
def test_the_same_seed_always_phrases_things_the_same_way():
    a, b = Game.new(9, T0), Game.new(9, T0)
    assert a.next_beat(T0).say == b.next_beat(T0).say and a.mood == b.mood and a.order == b.order


def test_different_games_use_different_words_moods_and_story_order():
    games = [Game.new(s, T0) for s in range(40)]
    assert len({g.next_beat(T0).say for g in games}) >= 2          # more than one way to ask the first question
    assert len({g.mood for g in games}) >= 3                        # and more than one manner
    assert len({tuple(g.order) for g in games}) >= 3                # and more than one order for the middle of the evening


def test_the_story_order_is_always_believable():
    for seed in range(60):
        order = Game.new(seed, T0).order
        assert order[:2] == ["arrived_at", "where"]
        assert set(order) <= set(CORE_ORDER) and len(order) == len(set(order)) and len(order) >= 5  # a varied subset, nothing added
        assert "transport" not in order or order.index("left_at") < order.index("transport")


def test_every_phrasing_of_every_question_is_a_real_question():
    from backend.game import QUESTIONS

    for slot, options in QUESTIONS.items():
        assert len(options) >= 3 and all(o.strip() and (o.endswith("?") or o.endswith(".")) for o in options), slot


def test_pressing_a_dodge_uses_different_words_from_the_first_ask():
    for seed in range(20):
        game = Game.new(seed, T0)
        first = game.next_beat(T0)
        game.log_answer(None, "unclear", "umm")
        again = game.next_beat(T0)
        assert again.say != first.say and again.say.startswith("I'll ask again.")


# --- the scorecard ---------------------------------------------------------------------------
def test_the_weights_put_answering_first():
    import re
    src = open("backend/game.py").read()
    w = {k: float(v) for k, v in re.findall(r'"(recall|pressure|followups|composure|consistency)": \(([0-9.]+),', src)}
    w["hedging"] = float(re.search(r'parts\["hedging"\] = \(([0-9.]+),', src).group(1))
    assert abs(sum(w.values()) - 1.0) < 1e-9 and w["recall"] + w["pressure"] + w["followups"] >= 0.6 and w["composure"] == 0.20


def test_a_flawless_game_scores_high_on_every_rating():
    game = Game.new(4, T0)
    Player(game).play()
    card = result(game, {**QUICK, "avg_turn_words": 12.0})["scorecard"]
    assert card["answers"]["score"] == 10 and card["answers"]["word"] == "strong"
    assert card["fillers"]["score"] == 10 and card["fillers"]["word"] == "few"
    assert card["convincing"]["score"] >= 8 and card["convincing"]["word"] == "convincing"


def test_answering_badly_is_the_biggest_hit_to_the_card():
    game = Game.new(4, T0)
    Player(game, wrong=set(CORE_ORDER)).play({"confront": "contradicts", "trap": "contradicts", "derive": "contradicts"})
    card = result(game)["scorecard"]
    assert card["answers"]["score"] < 2 and card["answers"]["word"] == "weak" and card["convincing"]["word"] == "unconvincing"


def test_fillers_and_restarts_lower_only_the_fluency_rating():
    clean = Game.new(4, T0)
    Player(clean).play()
    messy = Game.new(4, T0)
    Player(messy).play()
    a = result(clean)["scorecard"]
    b = result(messy, {**QUICK, "fillers": 7, "restarts": 3})["scorecard"]
    assert b["fillers"]["score"] < 4 and b["fillers"]["fillers"] == 7 and b["fillers"]["restarts"] == 3 and b["fillers"]["word"] == "many"
    assert a["answers"] == b["answers"] and a["detail"] == b["detail"]


def test_detail_rewards_longer_answers_and_things_said_before_being_asked():
    terse = Game.new(4, T0)
    Player(terse).play()
    short = result(terse, {**QUICK, "avg_turn_words": 3.0})["scorecard"]["detail"]
    rich = Game.new(4, T0)
    rich.hear("I arrived at 7:20 PM. We went to the arcade with Dale and I ate ramen.")
    Player(rich).play()
    full = result(rich, {**QUICK, "avg_turn_words": 14.0})["scorecard"]["detail"]
    assert short["score"] < 2 and short["word"] == "thin" and full["score"] > 6 and full["volunteered"] >= 3


def test_the_summary_is_one_speakable_sentence_built_from_the_ratings():
    game = Game.new(4, T0)
    Player(game).play()
    summary = result(game)["summary"]
    assert summary.startswith("On the whole, your answers were strong") and "your story was convincing" in summary and summary.count(".") == 1
    messy = Game.new(4, T0)
    Player(messy).play()
    assert "stumbled or filled the air 9 times" in result(messy, {**QUICK, "fillers": 6, "restarts": 3})["summary"]


def test_with_no_tells_only_the_answer_rating_is_judged():
    game = Game.new(4, T0)
    Player(game).play()
    card = result(game, tells=None)["scorecard"]
    assert card["answers"] and card["detail"] is None and card["fillers"] is None


def test_a_charged_player_is_never_called_convincing():
    for seed in range(30):
        game = Game.new(seed, T0)
        Player(game, wrong={"arrived_at", "where", "food"}).play({"confront": "contradicts", "trap": "contradicts"})
        r = result(game)
        if r["outcome"] == "charged":
            assert r["scorecard"]["convincing"]["score"] <= 6.5 and r["scorecard"]["convincing"]["word"] != "convincing", seed


def test_one_long_sentence_is_not_quoted_twice_in_the_reasons():
    game = Game.new(4, T0)
    game.hear("Um, we went to the library with Priya and it was fun.")
    Player(game).play()
    reasons = " ".join(result(game)["highlights"])
    assert reasons.count("we went to the library with Priya") <= 1


# --- the false-claim polarity guard (inverted in a real session) --------------------------------
def test_phrases_from_a_real_session_are_read_correctly():
    assert claim_polarity("No, it does not sound right to me") == "reject"   # was scored as agreeing
    assert claim_polarity("I didn't get a hot chocolate") == "reject"        # was scored as agreeing
    assert claim_polarity("Yeah I deny that. I didn't get a hot chocolate") == "reject"
    assert claim_polarity("Yes, that's right") == "agree"
    assert claim_polarity("Yeah, I was there") == "agree"
    assert claim_polarity("Nope.") == "reject"
    assert claim_polarity("No, that's not right") == "reject"
    assert claim_polarity("I was at the garden cafe") is None               # gives another answer: left to the model
    assert claim_polarity("hmm let me think") is None


def test_a_rejection_is_scored_as_matching_even_if_the_model_said_otherwise():
    game = Game.new(4, T0)
    while (beat := game.next_beat(T0)).kind != "trap":
        game.log_answer(None, "matches", "w", 800)
    entry = game.log_answer(None, "contradicts", "No, it does not sound right to me", 800)  # the model got it backwards
    assert entry.verdict == "matches"


def test_agreeing_with_a_false_claim_is_scored_as_falling_for_it_even_if_the_model_said_otherwise():
    game = Game.new(4, T0)
    while (beat := game.next_beat(T0)).kind != "trap":
        game.log_answer(None, "matches", "w", 800)
    assert game.log_answer(None, "matches", "Yes, that's right", 800).verdict == "contradicts"


def test_no_false_claim_is_worded_so_that_no_means_yes():
    assert all("deny" not in t.lower() for t in TRAP_TAILS)
    for seed in range(60):
        game = Game.new(seed, T0)
        for b in Player(game, wrong={"where"}).play():
            if b.kind == "trap":
                assert not b.say.lower().endswith("deny that?")


def test_the_guard_does_not_touch_other_kinds_of_move():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    assert game.log_answer(None, "contradicts", "No, I arrived at eight fifteen", 800).verdict == "contradicts"


# --- fairness, from a real session ------------------------------------------------------------
def real_game():
    """The case file and the exact answers from a real session that was charged unfairly."""
    facts = {"where": "the public library", "with_whom": "your neighbour Priya", "food": "a veggie burger", "arrived_at": "7:50 PM",
             "left_at": "8:50 PM", "transport": "your bicycle", "clothing": "a purple hoodie", "drank": "a black coffee"}
    base = generate_case(1)
    return Game(Case(base.seed, base.incident_id, base.title, base.blurb, "9:00 PM", facts), T0)


def play_real_game(game):
    steps = [
        ("contradicts", "I showed up at eight PM"),                        # wrong (true: 7:50)
        ("matches", "I meant seven fifty. I did get there at seven fifty."),  # fixed when shown the record
        ("contradicts", "I was at the public library"),                    # the MODEL got this wrong: the library is true
        ("matches", "I ate a veggie burger"),
        ("matches", "I drank a coffee"),
        ("matches", "Uh, nope, that's not right"),
        ("matches", "One of my friends, she's my neighbor Priya"),
        ("matches", "I left around eight fifty PM, I think."),
        ("matches", "no, that does not sound right. I left at like eight fifty"),
        ("contradicts", "I was at home"),                                  # left at 8:50, so on the way home: fair
    ]
    kinds, said = [], ""
    for verdict, quote in steps:
        beat = game.next_beat(T0)
        if beat.kind == "wrap":
            break
        kinds.append((beat.kind, beat.slot))
        said += " " + quote  # as the page does: the listener hears the guest's words before she reports
        game.hear(said)
        game.log_answer(None, verdict, quote, 900)
    return kinds


def test_the_model_marking_the_true_answer_wrong_is_overruled_by_the_listener():
    game = real_game()
    play_real_game(game)
    by_slot = {e.slot: e for e in game.entries if e.kind == "ask"}
    assert by_slot["where"].verdict == "matches"  # "I was at the public library" IS the truth


def test_correcting_yourself_when_shown_the_record_is_not_a_changed_story():
    game = real_game()
    kinds = play_real_game(game)
    assert ("revision", "arrived_at") not in kinds
    assert not any(k == "confront" and s == "where" for k, s in kinds)
    r = result(game)
    assert r["revisions"] == [] and "changed your story" not in r["statement"]


def test_the_real_game_that_was_called_aggressive_now_clears():
    game = real_game()
    play_real_game(game)
    r = result(game, {**QUICK, "hedges": 7, "hedge_terms": {"uh": 6}, "fillers": 6, "restarts": 1, "avg_turn_words": 7.3})
    assert r["outcome"] == "cleared" and r["score"] >= 85, r["score"]
    assert r["scorecard"]["answers"]["word"] == "strong" and r["scorecard"]["detail"]["score"] >= 4


def test_one_mistake_is_not_charged_four_times():
    game = real_game()
    play_real_game(game)
    reasons = " ".join(result(game)["highlights"])
    assert reasons.count("when you arrived") == 0  # it was put right on the spot


def test_at_home_is_a_fair_answer_for_someone_who_had_already_left():
    game = real_game()
    play_real_game(game)
    entry = next(e for e in game.entries if e.kind == "derive")
    assert entry.verdict == "matches"


def test_a_wrong_answer_is_still_wrong_when_the_model_says_it_is_fine():
    game = Game.new(1, T0)
    beat = game.next_beat(T0)
    wrong = wrong_value(game.case, beat.slot)
    entry = game.log_answer(None, "matches", phrase(beat.slot, wrong))
    assert entry.verdict == "contradicts"


def test_a_negated_answer_is_left_to_the_model():
    game = Game.new(1, T0)
    first = game.next_beat(T0)
    game.log_answer(None, "matches", phrase(first.slot, game.case.facts[first.slot]))
    beat = game.next_beat(T0)
    entry = game.log_answer(None, "contradicts", "I wasn't at the library, I was at home")  # a model's judgement stands
    assert entry.verdict == "contradicts"


def test_the_ratings_are_fair_to_ordinary_speech():
    game = Game.new(4, T0)
    Player(game).play()
    card = result(game, {**QUICK, "avg_turn_words": 7.3, "fillers": 6, "restarts": 1})["scorecard"]
    assert card["detail"]["word"] != "thin"          # 7 words an answer is normal for short questions
    assert card["fillers"]["word"] != "many"         # six ums in a few minutes is ordinary
