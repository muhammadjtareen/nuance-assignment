"""Postgres access. The database is optional: if DATABASE_URL is unset or the
server is unreachable, the voice assistant still works and DB features report
"unavailable" instead of crashing the app."""

import logging
import os

from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("uvicorn.error")

pool: AsyncConnectionPool | None = None

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
"""
# Tables are added here once we know what the app stores.


async def init_db() -> bool:
    """Open the pool and make sure the schema exists. Returns True if usable."""
    global pool
    url = os.getenv("DATABASE_URL")
    if not url:
        log.warning("DATABASE_URL not set; running without a database")
        return False
    try:
        candidate = AsyncConnectionPool(
            url, min_size=1, max_size=5, open=False, timeout=10
        )
        await candidate.open(wait=True, timeout=10)
        async with candidate.connection() as conn:
            await conn.execute(SCHEMA)
        pool = candidate
        log.info("Database ready")
        return True
    except Exception as exc:  # noqa: BLE001 - startup must never crash the app
        log.error("Database unavailable: %r", exc)
        return False


async def close_db() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None


def db_ready() -> bool:
    return pool is not None


async def check_db() -> dict:
    """Run a real round-trip query. Never raises; reports what it found."""
    if pool is None:
        return {"ok": False, "error": "not_connected"}
    try:
        async with pool.connection(timeout=5) as conn:
            cur = await conn.execute(
                "SELECT current_database(), version(), "
                "(SELECT extversion FROM pg_extension WHERE extname = 'vector')"
            )
            name, version, vector = await cur.fetchone()
        return {
            "ok": True,
            "database": name,
            "postgres": version.split(",")[0],
            "pgvector": vector,
        }
    except Exception as exc:  # noqa: BLE001
        log.error("DB check failed: %r", exc)
        return {"ok": False, "error": "query_failed"}
