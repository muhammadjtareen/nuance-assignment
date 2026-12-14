# The Perfect Alibi

A five-minute interview with an AI detective on Nuance Live. You get 30 seconds to learn a made-up
evening, then Detective Mira questions you out loud. She leads, challenges what doesn't add up, and
scores how well you answered. Live link and design notes: see `DECISIONS.md`.

## Run it

Needs Python 3.10+ and Node 20+ (macOS: `brew install python@3.12`).

```
make install      # Python venv, dependencies, builds the React app, creates .env
# put your key in .env:  NUANCE_API_KEY=nk_...
make start        # http://localhost:8000
```

Use Chrome and allow the microphone (the camera is optional). `make test` runs the tests.
No Make? The same steps: create a venv and `pip install -r backend/requirements.txt`, then
`cd frontend && npm ci && npm run build`, then `uvicorn backend.main:app --port 8000`.
Docker works too: `docker build -t alibi . && docker run -p 8000:10000 --env-file .env alibi`.

## How it fits together

- `backend/` is FastAPI. It mints Nuance session tokens (your key never reaches the browser) and owns the game.
  - `game.py` is the engine: case generator, the detective's next move, scoring. Pure logic, no web or Nuance imports.
  - `hear.py` reads what you say (times, places, people) and drives the live board; `tells.py` counts hedges and fillers.
  - `persona.py` holds the two prompts Nuance reviews, and the per-move payloads that change every turn.
  - `debuglog.py` writes a trace of every conversation to `logs/` (git-ignored) for diagnosing a session.
- `frontend/` is React + Vite. `useGame.ts` conducts the conversation; the board is a hand-drawn whiteboard (tldraw)
  with a hand-drawn SVG fallback.
- `tests/` covers the engine, the listener, the API and the scoring's fairness.

## Notes

- The game's state lives in memory, so a server restart ends games in progress (the page says so).
- Environment: `NUANCE_API_KEY` (required), `PERSONA_ID` (optional). `GET /api/health` is the health check.

## Deploy and roll back

The live service is defined in `render.yaml` (one Docker web service, `NUANCE_API_KEY` as a host secret). Every push to `main` deploys, and the page footer shows the short commit hash it is running.
To roll back a bad release: Render dashboard, the service, Events, then Rollback on the previous deploy (about a minute). To roll back in git as well: `git revert <hash> && git push`.
