"""A per-game trace on disk, so a misbehaving conversation can be diagnosed afterwards.

Each game writes one JSON-lines file under logs/ (git-ignored): everything the
persona said, everything the player said, every instruction we sent her, every
tool call, every error and every speaking event, in order, with timestamps.

It must never break the game: every failure here is swallowed.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
MAX_BYTES = 2_000_000  # per game
MAX_FILES = 60

_recent: dict[str, list[str]] = {}  # game_id -> last persona utterances, for repeat detection


def _path(game_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "", game_id)[:12] or "unknown"
    return LOG_DIR / f"{safe}.jsonl"


def _prune() -> None:
    files = sorted(LOG_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    for old in files[:-MAX_FILES]:
        old.unlink(missing_ok=True)


def write(game_id: str, src: str, kind: str, data: dict | None = None, t_ms: int | None = None) -> None:
    try:
        LOG_DIR.mkdir(exist_ok=True)
        path = _path(game_id)
        if path.exists() and path.stat().st_size > MAX_BYTES:
            return
        if not path.exists():
            _prune()
        line = {"at": time.strftime("%H:%M:%S"), "t": t_ms, "src": src, "kind": kind, **(data or {})}
        with path.open("a") as f:
            f.write(json.dumps(line, ensure_ascii=False)[:4000] + "\n")
        if src == "page" and kind == "persona" and data and data.get("text"):
            _check_repeat(game_id, str(data["text"]), t_ms)
    except Exception:  # noqa: BLE001 - tracing must never break the game
        pass


def normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def _check_repeat(game_id: str, text: str, t_ms: int | None) -> None:
    """Flag the persona saying (nearly) the same thing again within her last few utterances."""
    norm = normalise(text)
    if len(norm) < 15:
        return
    seen = _recent.setdefault(game_id, [])
    words = set(norm.split())
    for earlier in seen[-4:]:
        other = set(earlier.split())
        overlap = len(words & other) / max(1, min(len(words), len(other)))
        if overlap >= 0.8:
            write(game_id, "server", "REPEAT", {"text": text[:200]}, t_ms)
            break
    seen.append(norm)
    del seen[:-8]
    if len(_recent) > 200:
        _recent.pop(next(iter(_recent)))
