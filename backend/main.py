"""Backend: mints Nuance session tokens (keeps the API key off the browser)
and serves the built React app."""

import logging
import os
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

from . import persona, tells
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
class Claim(BaseModel):
    slot: str
    verdict: str
    quote: str


class Statement(BaseModel):
    claims: list[Claim] = Field(default_factory=list, max_length=16)
    use_heard: bool = False  # fallback: score what the live listener caught


class Hear(BaseModel):
    text: str = Field(default="", max_length=8000)


class Answer(BaseModel):
    slot: str
    verdict: str
    quote: str
    latency_ms: int | None = None


class BeatRequest(BaseModel):
    notes: list[str] = Field(default_factory=list, max_length=3)


class TellsIn(BaseModel):
    transcript: str = Field(default="", max_length=8000)
    speech_ms: int = 0
    pauses_ms: list[int] = Field(default_factory=list, max_length=200)
    talkovers: int = 0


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
    log.info("game %s new incident=%s", game_id[:6], game.case.incident_id)
    return {
        "game_id": game_id,
        "card": card,
        "prompts": {"opening": persona.opening_prompt(card), "record": persona.record_prompt(game.case.case_file())},
        "hedge_terms": HEDGES,
    }


@app.post("/api/game/{game_id}/statement")
async def game_statement(game_id: str, body: Statement):
    game = _game(game_id)
    game.record_statement([c.model_dump() for c in body.claims], use_heard=body.use_heard)
    summary = {e.slot: e.verdict for e in game.entries if e.kind == "statement"}
    log.info("game %s statement %s", game_id[:6], summary)
    return {"ok": True, "board": game.board(time.time())}


@app.post("/api/game/{game_id}/hear")
async def game_hear(game_id: str, body: Hear):
    game = _game(game_id)
    return {"heard": game.hear(body.text)}


@app.post("/api/game/{game_id}/tells")
async def game_tells(game_id: str, body: TellsIn):
    game = _game(game_id)
    measured = tells.analyse(body.transcript, body.speech_ms, body.pauses_ms, body.talkovers)
    game.set_tells(measured)
    log.info("game %s tells hedges=%s pauses=%s restarts=%s", game_id[:6], measured["hedges"], measured["long_pauses"], measured["restarts"])
    flagged = bool(measured["hedges"] or measured["long_pauses"] or measured["restarts"])
    return {"tells": measured, "note": tells.describe(measured) if flagged else None}


@app.post("/api/game/{game_id}/beat")
async def game_beat(game_id: str, body: BeatRequest | None = None):
    game = _game(game_id)
    beat = game.next_beat(time.time()).to_dict()
    notes = [n[:300] for n in (body.notes if body else [])]
    prompt = persona.beat_prompt(beat, notes) if beat["kind"] != "wrap" else None
    log.info("game %s beat %s slot=%s repeat=%s", game_id[:6], beat["kind"], beat.get("slot"), beat.get("repeat", False))
    return {"beat": beat, "prompt": prompt, "board": game.board(time.time())}


@app.post("/api/game/{game_id}/answer")
async def game_answer(game_id: str, body: Answer):
    game = _game(game_id)
    entry = game.log_answer(body.slot, body.verdict, body.quote, body.latency_ms)
    log.info("game %s answer slot=%s verdict=%s latency=%s", game_id[:6], body.slot, body.verdict, body.latency_ms)
    result = {"ok": True, "board": game.board(time.time())}
    if entry is None:
        result["retry_prompt"] = persona.retry_prompt(body.slot)
    elif entry.latency_ms is not None and entry.latency_ms > SLOW_MS:
        result["hesitation_note"] = f"that the guest took {entry.latency_ms / 1000:.1f} seconds to start answering your last question, which a detective notices."
    return result


@app.post("/api/game/{game_id}/finish")
async def game_finish(game_id: str):
    game = _game(game_id)
    result = game.finish()
    log.info("game %s finished score=%s outcome=%s", game_id[:6], result["score"], result["outcome"])
    return {"result": result, "prompt": persona.wrap_prompt(result), "board": game.board(time.time())}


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
