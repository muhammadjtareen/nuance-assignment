"""Backend: mints Nuance session tokens (keeps the API key off the browser)
and serves the built React app."""

import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

NUANCE_API = os.getenv("NUANCE_API_URL", "https://api.nuancelabs.ai")
DIST = ROOT / "frontend" / "dist"
UID_COOKIE = "nl_uid"

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.init_db()
    yield
    await db.close_db()


app = FastAPI(title="Nuance assistant", lifespan=lifespan)


@app.get("/api/health")
async def health():
    # "ok" stays true even without a database, so Render keeps the service up.
    return {"ok": True, "db": db.db_ready()}


@app.get("/api/health/db")
async def health_db():
    # Separate from /api/health on purpose: Render's health check must not
    # fail (and restart the app) just because the database is down.
    result = await db.check_db()
    return JSONResponse(result, status_code=200 if result["ok"] else 503)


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
                json={"end_user_id": uid},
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
        response = JSONResponse({"token": upstream.json()["token"]})

    response.set_cookie(
        UID_COOKIE, uid, max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax"
    )
    return response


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
