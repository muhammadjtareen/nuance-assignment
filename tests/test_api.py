import json
import warnings

from fastapi.testclient import TestClient

from backend.game import FACTS, QUESTIONS
from backend.hear import KEYWORDS
from backend.main import app
from backend.sessions import MAX_GAMES, TTL_S, GameStore

warnings.filterwarnings("ignore")
client = TestClient(app)


def new_game():
    from backend import main

    main._hits.clear()  # many games in one test is fine; the limiter has its own test
    body = client.post("/api/game/new").json()
    return body["game_id"], body


def truth_value(card, slot):
    """The pool value whose card sentence is this game's truth for `slot`."""
    sentence = next(f["text"] for f in card["facts"] if f["id"] == slot)
    return next(v for v in FACTS[slot][1] if FACTS[slot][2].format(v=v) == sentence)


def say(slot, value):
    if slot == "arrived_at":
        return f" I got there at {value}."
    if slot == "left_at":
        return f" I left at {value}."
    return f" It was {KEYWORDS[slot][value][0]}."


def true_quote(gid, beat):
    """The plain words that name the true answer (closed-list answers are checked by the engine, not taken on trust)."""
    from backend import main
    from backend.hear import KEYWORDS

    game = main.store.get(gid)
    if beat["kind"] == "ask" and beat.get("slot") in KEYWORDS:
        return KEYWORDS[beat["slot"]][game.case.facts[beat["slot"]]][0]
    return "fair enough"


def report(gid, slot, verdict="matches", quote="fair enough", latency=800):
    return client.post(f"/api/game/{gid}/answer", json={"slot": slot, "verdict": verdict, "quote": quote, "latency_ms": latency})


def test_new_game_returns_card_prompts_and_her_first_question():
    _, body = new_game()
    assert len(body["card"]["facts"]) == 8 and "i think" in body["hedge_terms"]
    assert body["first"]["kind"] == "ask" and body["first"]["slot"] == "arrived_at"
    opening = body["prompts"]["opening"]
    assert "Detective Mira" in opening and body["card"]["title"] in opening
    assert "log_answer" in opening and any(q in opening for q in QUESTIONS["arrived_at"])  # she leads from the first breath, in exact words
    assert "I'm waiting" in body["prompts"]["prod"]
    for text in body["prompts"].values():
        assert len(text) < 1900  # the API's limit on an instruction is 2,000 characters


def test_no_payment_or_card_topics_anywhere_in_what_she_can_say():
    """The platform's safety check ended a real session after gift-card talk at the verdict."""
    gid, body = new_game()
    text = json.dumps(body).lower()
    for word in ("gift", "voucher", "credit card", "card details", "paid with", "till"):
        assert word not in text.replace("still", "").replace("until", ""), word


def test_a_report_returns_the_next_move_with_context_and_a_reaction():
    gid, body = new_game()
    out = report(gid, "arrived_at", "matches", "seven thirty five", 700).json()
    assert out["ok"] and out["beat"]["kind"] == "ask" and out["beat"]["slot"] != "arrived_at"
    nxt = out["next"]
    assert nxt["reply"].startswith('Say exactly: "') and "unimpressed" not in nxt["reply"]  # the voice reacts; the backend only supplies the question
    assert "Established so far" in nxt["memory"] and "seven thirty five" in nxt["memory"] and "never ask again" in nxt["memory"]
    assert out["beat"]["say"] in QUESTIONS[out["beat"]["slot"]] and nxt["open_question"]["say"] == out["beat"]["say"] and out["beat"]["say"] in nxt["reply"]


def test_her_memory_grows_with_every_answer():
    gid, _ = new_game()
    first = report(gid, "arrived_at", "matches", "seven thirty five").json()
    second = report(gid, first["beat"]["slot"], "matches", "the arcade").json()
    assert second["next"]["memory"].count("they said") == 2


def test_a_wrong_answer_leads_straight_to_a_confrontation():
    gid, _ = new_game()
    out = report(gid, "arrived_at", "contradicts", "eight fifteen").json()
    assert out["beat"]["kind"] == "confront" and out["beat"]["exhibit"]["text"] in out["next"]["reply"]
    assert "does NOT match the file" in out["next"]["memory"]


def test_slow_answers_are_remarked_on_in_the_next_move():
    gid, _ = new_game()
    out = report(gid, "arrived_at", "matches", "seven thirty five", latency=6500).json()
    assert "6.5 seconds" in out["next"]["reply"]


def test_a_first_unclear_gets_the_same_question_pressed_again():
    gid, _ = new_game()
    out = report(gid, "arrived_at", "unclear", "umm").json()
    assert out["beat"]["slot"] == "arrived_at" and out["beat"]["repeat"] and "I'll ask again" in out["next"]["reply"]


def test_a_made_up_slot_is_refused_with_the_right_one_named():
    gid, _ = new_game()
    r = report(gid, "arrival_time", "unclear", "eight fifteen")
    assert r.status_code == 422 and r.json()["code"] == "no_such_question" and '"arrived_at"' in r.json()["message"]


def test_turn_still_resolves_a_plain_answer_as_a_fallback():
    gid, body = new_game()
    out = client.post(f"/api/game/{gid}/turn", json={"text": say("arrived_at", truth_value(body["card"], "arrived_at")), "latency_ms": 640}).json()
    assert out["resolved"] and out["final"] and out["board"]["entries"][0]["latency_ms"] == 640


def test_caller_notes_are_included_and_bounded():
    gid, _ = new_game()
    res = client.post(f"/api/game/{gid}/beat", json={"notes": ["x" * 1000]}).json()
    assert "x" * 300 in res["prompt"] and "x" * 301 not in res["prompt"]


def test_a_full_game_run_entirely_through_her_reports_ends_in_a_verdict():
    gid, body = new_game()
    beat, said = body["first"], "I got there. It was fine."
    for _ in range(20):
        out = report(gid, beat["slot"], quote="yes, that is right" if beat.get("claim_true") else "no, that is not right" if beat["kind"] == "trap" else true_quote(gid, beat)).json()
        beat = out["beat"]
        if beat["kind"] == "wrap":
            assert out["next"] is None
            break
        assert out["next"] and out["next"]["open_question"]["say"] in out["next"]["reply"]
    client.post(f"/api/game/{gid}/tells", json={"transcript": said, "speech_ms": 30000, "pauses_ms": [], "talkovers": 0})
    fin = client.post(f"/api/game/{gid}/finish").json()
    assert fin["result"]["outcome"] == "cleared" and fin["result"]["say"] in fin["prompt"]


def test_unknown_game_is_404_with_plain_message():
    r = client.post("/api/game/nope/beat")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_game"


def test_hear_turn_and_tells_inputs_are_bounded():
    gid, _ = new_game()
    big = "x" * 9000
    assert client.post(f"/api/game/{gid}/hear", json={"text": big}).status_code == 422
    assert client.post(f"/api/game/{gid}/turn", json={"text": big}).status_code == 422
    assert client.post(f"/api/game/{gid}/tells", json={"transcript": big}).status_code == 422


def test_store_expires_and_caps():
    t = [0.0]
    store = GameStore(clock=lambda: t[0])
    gid, _ = store.create()
    assert store.get(gid) is not None
    t[0] = TTL_S + 1
    assert store.get(gid) is None
    for _ in range(MAX_GAMES + 20):
        store.create()
    assert len(store) <= MAX_GAMES


def test_trace_is_written_and_a_repeated_persona_line_is_flagged(tmp_path, monkeypatch):
    from backend import debuglog

    monkeypatch.setattr(debuglog, "LOG_DIR", tmp_path)
    gid, _ = new_game()
    said = "Where were you at eight o'clock, exactly?"
    r = client.post(f"/api/game/{gid}/log", json={"events": [
        {"t": 100, "k": "persona", "d": {"text": said, "reason": "completed"}},
        {"t": 5000, "k": "persona", "d": {"text": "Hm. Fine. Who were you with?", "reason": "completed"}},
        {"t": 9000, "k": "persona", "d": {"text": said.lower(), "reason": "completed"}},
    ]})
    assert r.json() == {"ok": True}
    lines = [json.loads(x) for x in next(tmp_path.glob("*.jsonl")).read_text().splitlines()]
    assert [x["kind"] for x in lines].count("persona") == 3 and any(x["kind"] == "REPEAT" for x in lines)


def test_trace_for_an_unknown_game_is_ignored_and_bounded():
    assert client.post("/api/game/nope/log", json={"events": []}).json() == {"ok": False}
    gid, _ = new_game()
    assert client.post(f"/api/game/{gid}/log", json={"events": [{"k": "x", "d": {}}] * 301}).status_code == 422


def test_she_does_not_need_to_name_the_question_and_the_result_is_exact_words():
    gid, _ = new_game()
    r = client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "seven thirty five", "latency_ms": 700}).json()
    nxt = r["next"]
    assert r["ok"] and r["board"]["entries"][0]["slot"] == "arrived_at"
    assert nxt["reply"].count('exactly: "') == 1 and "Nothing else." in nxt["reply"]
    assert nxt["open_question"]["judge_their_next_answer"] and nxt["open_question"]["true_answer"]


def test_every_kind_of_move_has_exact_words_to_say():
    gid, body = new_game()
    seen = {}
    beat = body["first"]
    for _ in range(14):
        out = report(gid, beat["slot"], "contradicts" if beat["kind"] == "ask" and not seen else "matches").json()
        beat = out["beat"]
        if beat["kind"] == "wrap":
            break
        assert beat["say"] and beat["say"] in out["next"]["reply"]
        seen[beat["kind"]] = beat["say"]
    assert {"ask", "confront", "trap"} <= set(seen) and all(seen.values())


def test_the_backend_models_rules_are_real_and_name_the_loop():
    from backend.persona import TOOLS, TOOL_INSTRUCTIONS

    assert len(TOOL_INSTRUCTIONS) > 800 and "log_answer" in TOOL_INSTRUCTIONS and "exactly" in TOOL_INSTRUCTIONS
    assert "never ask it again" in TOOL_INSTRUCTIONS.lower() or "never ask" in TOOL_INSTRUCTIONS.lower()
    assert set(TOOLS[0]["parameters"]["properties"]) == {"verdict", "quote"}  # no slot to get wrong


def test_she_is_invited_to_remark_on_the_face_at_dramatic_moments_and_only_about_behaviour():
    gid, _ = new_game()
    out = report(gid, "arrived_at", "contradicts", "eight fifteen").json()  # next move is a confrontation
    assert out["beat"]["kind"] == "confront" and "I notice" in out["next"]["observe"]
    text = out["next"]["observe"].lower()
    assert "never to their looks" in text and "add nothing" in text


def test_the_manner_reaches_her_through_the_opening_and_differs_between_games():
    manners = set()
    for _ in range(12):
        _, body = new_game()
        assert body["mood"] in body["prompts"]["opening"]
        manners.add(body["mood"])
    assert len(manners) >= 2


def test_the_backend_never_writes_reaction_words_or_a_second_question():
    gid, _ = new_game()
    out = report(gid, "arrived_at", "matches", "seven thirty five").json()["next"]
    assert out["reply"].count("?") == 1 and "reaction" not in out["reply"].lower() and "unimpressed" not in out["reply"]


def test_every_game_opens_by_introducing_her_and_naming_the_accusation():
    seen_closers = set()
    for _ in range(16):
        _, body = new_game()
        opening = body["prompts"]["opening"]
        assert "Hello. I am Detective Mira. I am investigating a case tonight, and you are my prime suspect." in opening
        assert body["card"]["title"] in opening and body["card"]["blurb"] in opening  # and what happened
        assert opening.index("prime suspect") < opening.index("The case is") < opening.index("Then ask, exactly")
        seen_closers.add(opening.split('prime suspect. ')[1].split('The case is')[0].strip() or opening.split("alibi")[0][-30:])
    assert len(body["prompts"]["opening"]) < 1900


def test_starting_over_and_over_is_rate_limited_with_plain_data():
    from backend import main

    main._hits.clear()
    codes = [client.post("/api/game/new").status_code for _ in range(main.RATE_MAX + 2)]
    assert codes[: main.RATE_MAX] == [200] * main.RATE_MAX and codes[-1] == 429
    r = client.post("/api/game/new")
    assert r.json()["error"] == "rate_limited" and r.json()["retry_after_seconds"] >= 1 and "retry-after" in r.headers
    main._hits.clear()


def test_the_tool_report_is_bounded():
    gid, body = new_game()
    too_long = client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "x" * 5000})
    bad_latency = client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "ok", "latency_ms": -5})
    bad_verdict = client.post(f"/api/game/{gid}/answer", json={"verdict": "banana", "quote": "ok"})
    assert too_long.status_code == 422 and bad_latency.status_code == 422 and bad_verdict.status_code == 422


def test_a_refused_token_reaches_the_page_with_the_upstream_code(monkeypatch):
    import httpx

    class Fake:
        def __init__(self, status, body):
            self.status_code, self._body, self.is_success, self.text = status, body, status < 300, str(body)

        def json(self):
            return self._body

    for status, body in ((429, {"code": "credits_spent", "renews_at": "tomorrow"}), (503, {"code": "capacity_unavailable", "retry_after_seconds": 5}), (403, {"code": "policy_curfew"})):
        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, *a, **k):
                return Fake(status, body)

        monkeypatch.setenv("NUANCE_API_KEY", "test")
        monkeypatch.setattr(httpx, "AsyncClient", lambda **k: Client())
        r = client.post("/api/nuance-token")
        assert r.status_code == status and r.json()["code"] == body["code"] and "NUANCE_API_KEY" not in r.text


def test_the_intro_and_the_first_question_are_separate_moves_with_a_full_fallback():
    _, body = new_game()
    p = body["prompts"]
    assert "Detective Mira" in p["intro"] and "prime suspect" in p["intro"] and "Do NOT ask a question" in p["intro"]
    assert body["first"]["say"] in p["question"] and "log_answer" in p["question"]
    assert "Detective Mira" in p["opening"] and body["first"]["say"] in p["opening"]  # the one-go fallback


def test_a_measured_tell_is_used_against_a_wrong_answer_but_not_a_true_one():
    gid, _ = new_game()
    wrong = client.post(f"/api/game/{gid}/answer", json={"verdict": "contradicts", "quote": "eight fifteen", "face": ["smile", "away"]}).json()
    assert "smile and look away" in wrong["next"]["reply"] and "lying" in wrong["next"]["reply"]
    gid2, _ = new_game()
    right = client.post(f"/api/game/{gid2}/answer", json={"verdict": "matches", "quote": "I arrived at the true time", "face": ["smile"]}).json()
    assert "lying" not in right["next"]["reply"]
    junk = client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "x", "face": ["a", "b", "c", "d", "e"]})
    assert junk.status_code == 422  # bounded


def test_a_retried_answer_after_a_dropped_connection_is_not_logged_twice():
    gid, _ = new_game()
    body = {"verdict": "matches", "quote": "I arrived at seven thirty", "seq": 0}
    first = client.post(f"/api/game/{gid}/answer", json=body).json()
    entries_after_first = len(first["board"]["entries"])
    again = client.post(f"/api/game/{gid}/answer", json=body).json()  # the page never saw the reply and sent it again
    assert again == first  # the very same reply
    state = client.post(f"/api/game/{gid}/finish").json()["result"]
    assert len(state["evidence"]) == entries_after_first  # still one entry for that answer
    # a different answer number is a different answer
    nxt = client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "x", "seq": 1})
    assert nxt.status_code in (200, 422)


def test_an_answer_without_a_number_still_works_as_before():
    gid, _ = new_game()
    assert client.post(f"/api/game/{gid}/answer", json={"verdict": "matches", "quote": "fine"}).status_code == 200


def test_answers_to_a_game_that_is_gone_say_so_in_plain_words():
    r = client.post("/api/game/doesnotexist/answer", json={"verdict": "matches", "quote": "x", "seq": 0})
    assert r.status_code == 404 and "expired" in r.json()["detail"]["message"].lower()
