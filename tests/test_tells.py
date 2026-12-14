from backend.tells import HEDGE_LIMIT, LONG_PAUSE_MS, analyse, count_fillers, count_hedges, count_restarts, describe


def test_counts_hedges_case_insensitively_with_word_boundaries():
    text = "Well, I think we went. Maybe at eight? I THINK so. Umbrella was red, um, probably."
    found = count_hedges(text)
    assert found == {"i think": 2, "maybe": 1, "probably": 1, "um": 1}  # "Umbrella" is not "um"


def test_no_hedges_in_a_plain_statement():
    assert count_hedges("We went bowling at eight and left at nine fifteen.") == {}


def test_restarts_count_repeated_words_but_not_normal_english():
    assert count_restarts("I I was at the the library") == 2
    assert count_restarts("He said that that was fine and it had had a crack") == 0


def test_analyse_computes_pace_and_pauses():
    t = analyse("I think we went to the bowling alley maybe at eight", 6_000, [500, 2600, 4000], 1)
    assert t["hedges"] == 2 and t["words"] == 11
    assert t["wpm"] is None  # too little speech to call a pace
    assert t["long_pauses"] == 2 and t["longest_pause_ms"] == 4000 and t["talkovers"] == 1
    long = analyse("word " * 100, 60_000, [], 0)
    assert long["wpm"] == 100


def test_analyse_clamps_hostile_input():
    t = analyse("x " * 10000, 10**12, [10**12] * 1000, 10**6)
    assert t["words"] <= 3000 and t["talkovers"] == 50 and t["longest_pause_ms"] == 120_000


def test_fillers_are_counted_but_not_lookalike_words():
    assert count_fillers("Um, I was, uh, there. Ummm. Erm, hurt by an umbrella, very sure.") == 4
    assert count_fillers("We went bowling at eight.") == 0


def test_cutoffs_and_repeats_count_as_restarts():
    assert count_restarts("I was with-- I forgot who I was with") == 1
    assert count_restarts("I I was at the the library") == 2


def test_the_measures_are_exactly_these_and_the_turn_length_is_averaged():
    t = analyse("Uh, I was with-- the the arcade", 20_000, [], 0, [6, 10, 0, 8])
    assert set(t) == {"words", "hedges", "hedge_terms", "restarts", "fillers", "avg_turn_words", "wpm", "long_pauses", "longest_pause_ms", "talkovers", "connectors", "reasons", "sensory", "specifics", "answers"}
    assert t["fillers"] == 1 and t["restarts"] == 2 and t["avg_turn_words"] == 8.0
    assert analyse("x", 1000, [], 0)["avg_turn_words"] is None


def test_describe_uses_only_measured_numbers():
    t = analyse("I think maybe I was there", 20_000, [3000], 0)
    sentence = describe(t)
    assert "hedged 2 times" in sentence and "silent" in sentence
    assert describe(analyse("We went bowling at eight.", 20_000, [], 0)).startswith("gave a steady")
    assert HEDGE_LIMIT > 0 and LONG_PAUSE_MS == 2500


def test_story_craft_is_counted_from_the_words():
    rich = analyse("I got there, and then Priya met me by the door because it was crowded and loud. After that we sat by the window.", 20_000, [], 0, [20])
    flat = analyse("I was there. Yes. Fine.", 20_000, [], 0, [3])
    assert rich["connectors"] >= 2 and rich["reasons"] == 1 and rich["sensory"] >= 3 and rich["specifics"] >= 1
    assert flat["connectors"] == 0 and flat["sensory"] == 0
