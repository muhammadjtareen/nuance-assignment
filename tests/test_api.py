import warnings

from fastapi.testclient import TestClient

from backend.main import app
from backend.sessions import MAX_GAMES, TTL_S, GameStore

warnings.filterwarnings("ignore")
client = TestClient(app)


def new_game():
    body = client.post("/api/game/new").json()
    return body["game_id"], body


def test_new_game_returns_card_without_traps():
    _, body = new_game()
    assert len(body["card"]["facts"]) == 8
    assert "claim" not in str(body["card"]).lower()


def test_full_flow_over_http():
    gid, _ = new_game()
    beat = client.post(f"/api/game/{gid}/beat").json()["beat"]
    assert beat["kind"] == "ask" and beat["delivery"] and "case" in beat
    r = client.post(f"/api/game/{gid}/answer", json={"slot": beat["slot"], "verdict": "matches", "quote": "the library", "latency_ms": 900})
    assert r.status_code == 200 and r.json()["board"]["entries"][0]["latency_ms"] == 900
    fin = client.post(f"/api/game/{gid}/finish").json()
    assert fin["result"]["score"] == 100 and fin["result"]["outcome"] == "cleared" and fin["board"]["finished"]


def test_repeated_beat_has_no_case_intro_and_is_marked_repeat():
    gid, _ = new_game()
    client.post(f"/api/game/{gid}/beat")
    again = client.post(f"/api/game/{gid}/beat").json()["beat"]
    assert again["repeat"] and "case" not in again


def test_bad_tool_arguments_become_speakable_422():
    gid, _ = new_game()
    r = client.post(f"/api/game/{gid}/answer", json={"slot": "where", "verdict": "matches", "quote": "x"})
    assert r.status_code == 422 and r.json()["code"] == "no_such_question" and r.json()["message"]


def test_unknown_game_is_404_with_plain_message():
    r = client.post("/api/game/nope/beat")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "no_game"


def test_unclear_first_time_asks_for_retry():
    gid, _ = new_game()
    beat = client.post(f"/api/game/{gid}/beat").json()["beat"]
    r = client.post(f"/api/game/{gid}/answer", json={"slot": beat["slot"], "verdict": "unclear", "quote": "umm"}).json()
    assert "retry" in r and r["board"]["entries"] == []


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
