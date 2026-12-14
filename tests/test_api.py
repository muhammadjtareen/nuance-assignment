import warnings

from fastapi.testclient import TestClient

from backend.game import FACTS
from backend.main import app
from backend.sessions import MAX_GAMES, TTL_S, GameStore

warnings.filterwarnings("ignore")
client = TestClient(app)


def new_game():
    body = client.post("/api/game/new").json()
    return body["game_id"], body


def claims(wrong=(), missing=()):
    return [{"slot": s, "verdict": "contradicts" if s in wrong else "matches", "quote": f"about {s}"} for s in FACTS if s not in missing]


def test_new_game_returns_card_prompts_and_hedge_terms_but_no_traps():
    _, body = new_game()
    assert len(body["card"]["facts"]) == 8 and "i think" in body["hedge_terms"]
    assert "Detective Mira" in body["prompts"]["opening"] and "record_statement" in body["prompts"]["record"]
    assert body["card"]["title"] in body["prompts"]["opening"]


def test_beats_are_refused_until_the_statement_is_recorded():
    gid, _ = new_game()
    r = client.post(f"/api/game/{gid}/beat")
    assert r.status_code == 422 and r.json()["code"] == "statement_first"


def test_full_three_act_game_over_http():
    gid, _ = new_game()
    assert client.post(f"/api/game/{gid}/statement", json={"claims": claims(wrong={"where"})}).status_code == 200
    t = client.post(f"/api/game/{gid}/tells", json={"transcript": "I think we went bowling maybe", "speech_ms": 30000, "pauses_ms": [3000], "talkovers": 0}).json()
    assert t["tells"]["hedges"] == 2 and "hedged 2 times" in t["note"]

    kinds = []
    while True:
        res = client.post(f"/api/game/{gid}/beat", json={"notes": ["that they were slow."]}).json()
        beat = res["beat"]
        if beat["kind"] == "wrap":
            assert res["prompt"] is None
            break
        kinds.append(beat["kind"])
        assert beat["slot"] in res["prompt"] and "log_answer" in res["prompt"] and "that they were slow." in res["prompt"]
        if beat["kind"] in ("trap", "confront"):
            assert beat["exhibit"]["text"] in res["prompt"]
        r = client.post(f"/api/game/{gid}/answer", json={"slot": beat["slot"], "verdict": "matches", "quote": "fair enough", "latency_ms": 700})
        assert r.status_code == 200
    assert "confront" in kinds and "trap" in kinds

    fin = client.post(f"/api/game/{gid}/finish").json()
    assert fin["result"]["outcome"] in ("cleared", "charged") and fin["result"]["say"] in fin["prompt"]


def test_unclear_answer_returns_a_retry_prompt_and_slow_answer_a_note():
    gid, _ = new_game()
    client.post(f"/api/game/{gid}/statement", json={"claims": claims(missing={"food"})})
    beat = client.post(f"/api/game/{gid}/beat").json()["beat"]
    r = client.post(f"/api/game/{gid}/answer", json={"slot": beat["slot"], "verdict": "unclear", "quote": "umm"}).json()
    assert "retry_prompt" in r and beat["slot"] in r["retry_prompt"]
    r = client.post(f"/api/game/{gid}/answer", json={"slot": beat["slot"], "verdict": "matches", "quote": "pizza", "latency_ms": 6500}).json()
    assert "6.5 seconds" in r["hesitation_note"]


def test_bad_tool_arguments_become_speakable_422():
    gid, _ = new_game()
    client.post(f"/api/game/{gid}/statement", json={"claims": claims()})
    r = client.post(f"/api/game/{gid}/answer", json={"slot": "where", "verdict": "matches", "quote": "x"})
    assert r.status_code == 422 and r.json()["code"] == "no_such_question" and r.json()["message"]
    r = client.post(f"/api/game/{gid}/statement", json={"claims": []})
    assert r.status_code == 422 and r.json()["code"] == "statement_done"


def test_statement_with_an_unknown_slot_is_refused():
    gid, _ = new_game()
    r = client.post(f"/api/game/{gid}/statement", json={"claims": [{"slot": "shoe_size", "verdict": "matches", "quote": "x"}]})
    assert r.status_code == 422 and r.json()["code"] == "bad_slot"


def test_unknown_game_is_404_with_plain_message():
    r = client.post("/api/game/nope/beat")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_game"


def test_tells_input_is_bounded():
    gid, _ = new_game()
    r = client.post(f"/api/game/{gid}/tells", json={"transcript": "x" * 9000})
    assert r.status_code == 422  # over the size limit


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


def test_hear_route_returns_pins_and_the_fallback_statement_uses_them():
    gid, body = new_game()
    facts = {f["id"]: f["text"] for f in body["card"]["facts"]}
    arrived = facts["arrived_at"].replace("You arrived at ", "").rstrip(".").split()[0]
    pins = client.post(f"/api/game/{gid}/hear", json={"text": f"I arrived at {arrived} and left at ten o'clock"}).json()["heard"]
    assert {p["slot"] for p in pins} == {"arrived_at", "left_at"} and all(p["quote"] for p in pins)
    assert client.post(f"/api/game/{gid}/statement", json={"claims": [], "use_heard": True}).status_code == 200
    first = client.post(f"/api/game/{gid}/beat").json()["beat"]
    assert first["kind"] in ("ask", "confront", "trap")


def test_hear_input_is_bounded():
    gid, _ = new_game()
    assert client.post(f"/api/game/{gid}/hear", json={"text": "x" * 9000}).status_code == 422
