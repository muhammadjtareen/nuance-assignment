"""Backend: mints Nuance session tokens (keeps the API key off the browser)
and serves the built React app."""

import logging
import os
import random
import secrets
import subprocess
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import debuglog, persona, tells
from .game import SLOW_MS, Game, GameError
from .persona import DELEGATION, SYSTEM_PROMPT
from .sessions import GameStore
from .tells import HEDGES

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=True)  # .env wins over stale shell exports

NUANCE_API = os.getenv("NUANCE_API_URL", "https://api.nuancelabs.ai")
DIST = ROOT / "frontend" / "dist"
UID_COOKIE = "nl_uid"
PERSONA_ID = os.getenv("PERSONA_ID", "mira")  # sam | sonia | mira

log = logging.getLogger("uvicorn.error")


app = FastAPI(title="The Perfect Alibi")
store = GameStore()

# A simple per-visitor limit on the two routes that start things (a game, a Nuance session token), so one
# visitor mashing Start cannot burn the shared key. In memory: with several instances each would count alone.
RATE_LIMITED = {("POST", "/api/nuance-token"), ("POST", "/api/game/new")}
RATE_MAX, RATE_WINDOW_S = 12, 60
_hits: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return (forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown"))[:64]


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if (request.method, request.url.path) in RATE_LIMITED:
        now = time.monotonic()
        key = f"{_client_ip(request)}:{request.url.path}"
        recent = [t for t in _hits.get(key, []) if now - t < RATE_WINDOW_S]
        if len(recent) >= RATE_MAX:
            wait = max(1, int(RATE_WINDOW_S - (now - recent[0])))
            _hits[key] = recent
            return JSONResponse({"error": "rate_limited", "retry_after_seconds": wait}, status_code=429, headers={"Retry-After": str(wait)})
        recent.append(now)
        _hits[key] = recent
        if len(_hits) > 5000:  # bounded memory
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > RATE_WINDOW_S][:2500]:
                _hits.pop(k, None)
    return await call_next(request)


def _commit() -> str:
    """Short hash of the code that is running (Render sets RENDER_GIT_COMMIT)."""
    env = os.getenv("RENDER_GIT_COMMIT") or os.getenv("GIT_COMMIT")
    if env:
        return env[:7]
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or "dev"
    except Exception:  # noqa: BLE001 - a missing git must never break the app
        return "dev"


COMMIT = _commit()


@app.get("/api/version")
async def version():
    return {"commit": COMMIT}


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.post("/api/nuance-token")
async def nuance_token(request: Request):
    api_key = os.getenv("NUANCE_API_KEY")
    if not api_key:
        log.error("NUANCE_API_KEY is not set")
        return JSONResponse({"error": "server_misconfigured"}, status_code=500)

    # Anonymous per-browser id, so a policy pause hits one visitor, not the
    # whole account. Letters/digits only, within Nuance's 128-char limit.
    uid = request.cookies.get(UID_COOKIE) or secrets.token_hex(16)

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            upstream = await client.post(
                f"{NUANCE_API}/session-tokens",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "end_user_id": uid,
                    # Which character the persona looks and sounds like.
                    "personality": {
                        "persona_id": PERSONA_ID,
                        "system_prompt": SYSTEM_PROMPT,
                    },
                    "interface_setup": {
                        "delegation": DELEGATION,
                        "runtime_tools": {"stay_quiet": True},
                    },
                },
            )
    except httpx.HTTPError as exc:
        log.error("Nuance unreachable: %r", exc)
        return JSONResponse({"error": "nuance_unreachable"}, status_code=502)

    if not upstream.is_success:  # Nuance answers 201 Created on success
        log.error("Nuance answered %s: %s", upstream.status_code, upstream.text)
        try:
            body = upstream.json()
        except ValueError:
            body = {"error": "upstream_error"}
        # Pass 4xx/5xx through so the page can react (e.g. 429 credits, 503 busy).
        response = JSONResponse(body, status_code=upstream.status_code)
    else:
        data = upstream.json()
        if data.get("warnings"):
            log.warning("Nuance token warnings: %s", data["warnings"])
        response = JSONResponse({"token": data["token"]})

    response.set_cookie(
        UID_COOKIE, uid, max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax"
    )
    return response


# --- the game -----------------------------------------------------------------
class Hear(BaseModel):
    text: str = Field(default="", max_length=8000)


class TraceEvent(BaseModel):
    t: int | None = None
    k: str = Field(max_length=40)
    d: dict = Field(default_factory=dict)


class Trace(BaseModel):
    events: list[TraceEvent] = Field(default_factory=list, max_length=300)


class Turn(BaseModel):
    text: str = Field(default="", max_length=8000)
    latency_ms: int | None = None


class Answer(BaseModel):
    """What the persona's tool reports. The persona's backend model writes these, so every field is bounded."""

    slot: str | None = Field(default=None, max_length=40)
    verdict: str = Field(max_length=20)
    quote: str = Field(max_length=600)
    latency_ms: int | None = Field(default=None, ge=0, le=600_000)
    seq: int | None = Field(default=None, ge=0, le=1000)  # which answer this is, so a retry after a dropped connection is recognised
    face: list[str] = Field(default_factory=list, max_length=4)  # expression events measured in the browser while they answered


FACE_WORDS = {"smile": "smile", "brows": "raise their eyebrows", "tense": "tighten their face", "away": "look away"}


class BeatRequest(BaseModel):
    notes: list[str] = Field(default_factory=list, max_length=3)


class TellsIn(BaseModel):
    transcript: str = Field(default="", max_length=8000)
    speech_ms: int = 0
    pauses_ms: list[int] = Field(default_factory=list, max_length=200)
    talkovers: int = 0
    turn_words: list[int] = Field(default_factory=list, max_length=200)
    face: dict | None = None  # expression events measured in the browser


def _game(game_id: str) -> Game:
    game = store.get(game_id)
    if game is None:
        raise HTTPException(404, detail={"code": "no_game", "message": "This game has expired. Start a new one."})
    return game


@app.exception_handler(GameError)
async def game_error(_: Request, exc: GameError):
    log.warning("game tool refused: %s (%s)", exc.code, exc.message)
    return JSONResponse({"code": exc.code, "message": exc.message}, status_code=422)


@app.post("/api/game/new")
async def game_new():
    game_id, game = store.create()
    card = game.case.card()
    first = game.next_beat(time.time())  # she leads: the opening already carries her first question
    log.info("game %s new incident=%s", game_id[:6], game.case.incident_id)
    debuglog.write(game_id, "server", "new", {"incident": game.case.incident_id, "facts": game.case.facts, "incident_time": game.case.incident_time})
    return {
        "game_id": game_id,
        "card": card,
        "prompts": {
            "opening": persona.opening_prompt(card, first.to_dict(), game.mood, game.case.seed),  # intro and first question in one go (the fallback)
            "intro": persona.intro_prompt(card, game.mood, game.case.seed),
            "question": persona.question_prompt(first.to_dict()),
            "prod": persona.prod_prompt(),
        },
        "first": first.to_dict(),
        "mood": game.mood,
        "hedge_terms": HEDGES,
    }


@app.post("/api/game/{game_id}/hear")
async def game_hear(game_id: str, body: Hear):
    game = _game(game_id)
    return {"heard": game.hear(body.text)}


@app.post("/api/game/{game_id}/turn")
async def game_turn(game_id: str, body: Turn):
    """The player finished speaking: resolve a plain question from what the listener caught."""
    game = _game(game_id)
    result = game.turn(body.text, body.latency_ms)
    log.info("game %s turn resolved=%s final=%s latency=%s", game_id[:6], result["resolved"], result["final"], body.latency_ms)
    debuglog.write(game_id, "server", "turn", {**result, "latency_ms": body.latency_ms, "text": body.text[-300:], "heard": {p["slot"]: p["value"] for p in game.heard.values()}})
    return {**result, "heard": list(game.heard.values()), "board": game.board(time.time())}


@app.post("/api/game/{game_id}/log")
async def game_log(game_id: str, body: Trace):
    """The page's trace of the conversation (what she said, what was said to her, what we sent)."""
    if store.get(game_id) is None:
        return {"ok": False}
    for e in body.events:
        debuglog.write(game_id, "page", e.k, e.d, e.t)
    return {"ok": True}


@app.post("/api/game/{game_id}/tells")
async def game_tells(game_id: str, body: TellsIn):
    game = _game(game_id)
    measured = tells.analyse(body.transcript, body.speech_ms, body.pauses_ms, body.talkovers, body.turn_words)
    game.set_tells(measured)
    game.set_face(body.face)
    log.info("game %s tells hedges=%s pauses=%s restarts=%s", game_id[:6], measured["hedges"], measured["long_pauses"], measured["restarts"])
    flagged = bool(measured["hedges"] or measured["long_pauses"] or measured["restarts"])
    return {"tells": measured, "note": tells.describe(measured) if flagged else None}


@app.post("/api/game/{game_id}/beat")
async def game_beat(game_id: str, body: BeatRequest | None = None):
    game = _game(game_id)
    beat_obj = game.next_beat(time.time())
    beat = beat_obj.to_dict()
    notes = [n[:300] for n in (body.notes if body else [])]
    if not beat_obj.repeat and game.entries:
        last = game.entries[-1]
        reaction = persona.reaction_note("trap_true" if last.claim_true else last.kind, last.verdict)
        if reaction:
            notes.insert(0, reaction)
        if last.latency_ms is not None and last.latency_ms > SLOW_MS:
            notes.append(f"remark dryly that they took {last.latency_ms / 1000:.1f} seconds to start answering")
    prompt = persona.beat_prompt(beat, notes, [e.__dict__ for e in game.entries], game.revisions()) if beat["kind"] != "wrap" else None
    log.info("game %s beat %s slot=%s repeat=%s", game_id[:6], beat["kind"], beat.get("slot"), beat.get("repeat", False))
    debuglog.write(game_id, "server", "beat", {"beat": beat, "prompt": prompt})
    return {"beat": beat, "prompt": prompt, "board": game.board(time.time())}


@app.post("/api/game/{game_id}/answer")
async def game_answer(game_id: str, body: Answer):
    """She reports an answer; the reply is her next move, as exact words, with her memory."""
    game = _game(game_id)
    if body.seq is not None and body.seq in game._replies:
        return game._replies[body.seq]  # the same answer arriving again (a retry): give back the reply it already got
    entry = game.log_answer(body.slot, body.verdict, body.quote, body.latency_ms)
    log.info("game %s answer slot=%s verdict=%s latency=%s", game_id[:6], body.slot or "(open)", body.verdict, body.latency_ms)
    now = time.time()
    notes: list[str] = []
    if entry is not None:
        reaction = persona.reaction_note("trap_true" if entry.claim_true else entry.kind, entry.verdict)
        if reaction:
            notes.append(reaction)
        if entry.latency_ms is not None and entry.latency_ms > SLOW_MS:
            notes.append(f"remark dryly that they took {entry.latency_ms / 1000:.1f} seconds to start answering")
        # A detective uses a tell against a liar, not against someone who is telling the truth.
        seen = [FACE_WORDS[k] for k in dict.fromkeys(body.face) if k in FACE_WORDS]
        if seen and entry.verdict != "matches":
            notes.insert(0, f"tell them you saw them {' and '.join(seen[:2])} just as they answered, and that it tells you they are lying")
    if entry is not None:
        game.note_tells(entry.latency_ms, entry.quote, body.face)
    beat = game.next_beat(now).to_dict()  # after an unclear answer this is the same question, pressed once more
    entries = [e.__dict__ for e in game.entries]
    # She may remark on the guest's face at the dramatic moments, and now and then otherwise (never two in a row).
    # She mentions what she sees on the guest's face when it fits a lie or a challenge, the way a detective would,
    # not as a running commentary: on confrontations, traps, changed stories and after a wrong or unclear answer.
    last = entries[-1] if entries else None
    observe = beat["kind"] in ("confront", "trap", "revision") or bool(last and last["verdict"] in ("contradicts", "unclear"))
    if beat.get("rapid") or (beat.get("exhibit") or {}).get("kind") == "Your own words":
        observe = False  # no extra remarks in the rapid round, or around her reading their own words back
    nxt = None if beat["kind"] == "wrap" else persona.turn_result(beat, notes, entries, game.revisions(), game.mood, observe, game.said())
    debuglog.write(game_id, "server", "answer", {**body.model_dump(), "next": beat, "result": nxt})
    reply = {"ok": True, "board": game.board(now), "beat": beat, "next": nxt, "heard": list(game.heard.values())}
    if body.seq is not None:
        game._replies[body.seq] = reply
    return reply


@app.post("/api/game/{game_id}/finish")
async def game_finish(game_id: str, cutoff: bool = False):
    game = _game(game_id)
    result = game.finish()
    log.info("game %s finished score=%s outcome=%s", game_id[:6], result["score"], result["outcome"])
    debuglog.write(game_id, "server", "finish", {k: result[k] for k in ("score", "outcome", "statement", "summary", "scorecard", "highlights", "revisions", "parts", "tells")})
    return {"result": result, "prompt": persona.cutoff_prompt(result) if cutoff else persona.wrap_prompt(result), "board": game.board(time.time())}


# --- Serve the built React app (present in production / after `npm run build`)
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"error": "not_found"}, status_code=404)
        candidate = (DIST / path).resolve()
        if path and candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(DIST / "index.html")
