from backend.game import FACTS, Case, generate_case
from backend.hear import KEYWORDS, find_times, format_clock, parse


def case(**facts):
    base = generate_case(1)
    return Case(base.seed, base.incident_id, base.title, base.blurb, base.incident_time, {**base.facts, **facts})


def mins(h, m=0):
    return (h % 12 + 12) * 60 + m


def test_every_pool_value_has_keywords_so_new_values_cannot_be_forgotten():
    for slot, spec in FACTS.items():
        if slot in ("arrived_at", "left_at"):
            continue
        assert set(KEYWORDS[slot]) == set(spec[1]), slot


def test_places_people_food_and_so_on_are_heard_and_judged_against_the_file():
    c = case(where="the bowling alley", with_whom="your cousin Dale", food="a cheese pizza")
    h = parse("So we went bowling with Dale and I had a pizza.", c)
    assert h["where"]["verdict"] == "matches" and h["with_whom"]["verdict"] == "matches" and h["food"]["verdict"] == "matches"
    wrong = parse("I was at the library with Priya eating ramen.", c)
    assert wrong["where"]["value"] == "the public library" and wrong["where"]["verdict"] == "contradicts"
    assert wrong["with_whom"]["verdict"] == "contradicts" and wrong["food"]["verdict"] == "contradicts"


def test_last_mention_wins_when_the_player_corrects_themselves():
    c = case(where="the arcade")
    h = parse("I was at the library, no sorry, the arcade.", c)
    assert h["where"]["value"] == "the arcade" and h["where"]["verdict"] == "matches"


def test_nothing_heard_in_unrelated_speech():
    assert parse("Well, it was a pretty ordinary evening, you know.", case()) == {}


def test_times_as_digits():
    assert [t for _, t in find_times("I got there at 7:35 and left at 9.15 pm")] == [mins(7, 35), mins(9, 15)]


def test_times_as_words_and_relative_phrases():
    assert [t for _, t in find_times("seven thirty five")] == [mins(7, 35)]
    assert [t for _, t in find_times("nine fifteen")] == [mins(9, 15)]
    assert [t for _, t in find_times("around eight o'clock")] == [mins(8)]
    assert [t for _, t in find_times("half past nine")] == [mins(9, 30)]
    assert [t for _, t in find_times("quarter to eight")] == [mins(7, 45)]
    assert [t for _, t in find_times("quarter past nine")] == [mins(9, 15)]
    assert [t for _, t in find_times("ten forty")] == [mins(10, 40)]


def test_bare_numbers_that_are_not_times_are_ignored():
    assert find_times("I had two slices and met three people, about 20 minutes later") == []
    assert find_times("at one point we laughed") == []


def test_times_are_assigned_to_arrival_or_departure_by_the_words_before_them():
    c = case(arrived_at="7:35 PM", left_at="9:15 PM")
    h = parse("I arrived at seven thirty five and I left at nine fifteen.", c)
    assert h["arrived_at"]["value"] == "7:35 PM" and h["arrived_at"]["verdict"] == "matches"
    assert h["left_at"]["value"] == "9:15 PM" and h["left_at"]["verdict"] == "matches"


def test_wrong_times_are_flagged_and_close_ones_are_forgiven():
    c = case(arrived_at="7:35 PM", left_at="9:15 PM")
    h = parse("I got there around seven thirty and headed home at ten.", c)
    assert h["arrived_at"]["verdict"] == "matches"  # 7:30 is within five minutes of 7:35
    assert h["left_at"]["verdict"] == "contradicts" and h["left_at"]["value"] == "10:00 PM"


def test_an_unattached_time_is_not_guessed():
    assert "left_at" not in parse("It was nine fifteen when the food came.", case()) and "arrived_at" not in parse("It was nine fifteen when the food came.", case())


def test_until_counts_as_leaving():
    h = parse("I stayed there until nine fifteen.", case(left_at="9:15 PM"))
    assert h["left_at"]["verdict"] == "matches"


def test_format_clock():
    assert format_clock(mins(7, 5)) == "7:05 PM" and format_clock(mins(12, 0)) == "12:00 PM"


def test_quotes_come_from_the_players_own_words():
    h = parse("We went to the arcade and played for ages.", case())
    assert "arcade" in h["where"]["quote"]


def test_a_changed_story_keeps_the_earlier_version_as_previous():
    c = case(transport="a taxi")
    h = parse("I got home by taxi. Actually no, I rode my bike.", c)
    assert h["transport"]["value"] == "your bicycle" and h["transport"]["previous"] == ["a taxi"] and h["transport"]["verdict"] == "contradicts"


def test_saying_the_same_thing_twice_is_not_a_change():
    h = parse("I took a taxi. Yes, a cab, I took a taxi.", case(transport="a taxi"))
    assert h["transport"]["previous"] == []


def test_a_changed_time_is_a_change_but_a_rounding_is_not():
    c = case(left_at="9:15 PM")
    changed = parse("I left at nine fifteen. No wait, I left at ten.", c)
    assert changed["left_at"]["value"] == "10:00 PM" and changed["left_at"]["previous"] == ["9:15 PM"]
    rounded = parse("I left at nine fifteen. Well, I left around nine fifteen.", c)
    assert rounded["left_at"]["previous"] == []
    close = parse("I left at nine ten, I mean I left at nine fifteen.", c)
    assert close["left_at"]["previous"] == []  # within five minutes: the same answer


def test_a_quote_is_the_sentence_they_said_not_a_slice_of_it():
    text = "We got there early. I rode my bike home after the show, and it rained. Then I slept."
    quote = parse(text, case())["transport"]["quote"]
    assert quote == "I rode my bike home after the show, and it rained"


def test_a_long_sentence_is_trimmed_at_word_boundaries():
    long = "I think that after everything that happened that evening and the long walk across town I finally took a taxi home because it was late and cold"
    quote = parse(long, case())["transport"]["quote"]
    assert "taxi" in quote and len(quote) < 140 and not quote.strip("…").startswith(("ome", "ng"))
