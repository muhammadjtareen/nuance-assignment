"""Load data/*.md into Postgres as embedded chunks.

    python -m backend.ingest                 # target = DATABASE_URL (local Docker)
    python -m backend.ingest --embed-only    # just (re)build data/embeddings.jsonl
    DATABASE_URL="$RENDER_DATABASE_URL_EXTERNAL" python -m backend.ingest   # production

Safe to re-run: rows are keyed by a hash of their text (upsert), vectors are
cached in data/embeddings.jsonl so the model only runs for new text, and rows
whose text no longer exists in data/ are removed.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "embeddings.jsonl"

MODEL = "BAAI/bge-small-en-v1.5"
DIM = 384
MAX_CHARS = 800

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    id        text PRIMARY KEY,
    source    text NOT NULL,
    content   text NOT NULL,
    embedding vector({DIM}) NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);
"""


def chunk_text(text: str) -> list[str]:
    """Pack whole paragraphs into chunks of at most MAX_CHARS characters."""
    chunks: list[str] = []
    current = ""
    for para in (p.strip() for p in text.split("\n\n")):
        if not para:
            continue
        if current and len(current) + len(para) + 2 > MAX_CHARS:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


def chunk_id(source: str, text: str) -> str:
    return hashlib.sha256(f"{MODEL}\0{source}\0{text}".encode()).hexdigest()[:24]


def load_chunks() -> list[dict]:
    rows = []
    for path in sorted(DATA.glob("*.md")):
        for text in chunk_text(path.read_text()):
            rows.append({"id": chunk_id(path.name, text), "source": path.name, "content": text})
    return rows


def read_cache() -> dict[str, list[float]]:
    if not CACHE.exists():
        return {}
    with CACHE.open() as f:
        return {r["id"]: r["embedding"] for r in map(json.loads, f) if r.get("model") == MODEL}


def embed_missing(rows: list[dict]) -> None:
    """Fill row['embedding'] from the cache; run the model only for new text."""
    cache = read_cache()
    missing = [r for r in rows if r["id"] not in cache]
    if missing:
        print(f"Embedding {len(missing)} new chunk(s) with {MODEL} ...")
        from fastembed import TextEmbedding  # heavy import, only when needed

        model = TextEmbedding(MODEL)
        vectors = list(model.embed([r["content"] for r in missing]))
        with CACHE.open("a") as f:
            for r, v in zip(missing, vectors):
                cache[r["id"]] = [round(float(x), 6) for x in v]
                f.write(json.dumps({"id": r["id"], "model": MODEL, "embedding": cache[r["id"]]}) + "\n")
    else:
        print("All embeddings cached; model not needed.")
    for r in rows:
        r["embedding"] = cache[r["id"]]


def load_into_db(rows: list[dict], url: str, assume_yes: bool) -> None:
    host = urlparse(url).hostname or "?"
    print(f"Target database host: {host}")
    if host not in ("localhost", "127.0.0.1") and not assume_yes:
        if input("This is NOT local. Type 'yes' to write to it: ").strip() != "yes":
            sys.exit("Aborted.")

    with psycopg.connect(url, connect_timeout=10) as conn:
        conn.execute(SCHEMA)
        for r in rows:
            vec = "[" + ",".join(map(str, r["embedding"])) + "]"
            conn.execute(
                "INSERT INTO chunks (id, source, content, embedding) VALUES (%s, %s, %s, %s::vector) "
                "ON CONFLICT (id) DO UPDATE SET source = EXCLUDED.source, content = EXCLUDED.content, "
                "embedding = EXCLUDED.embedding",
                (r["id"], r["source"], r["content"], vec),
            )
        deleted = conn.execute(
            "DELETE FROM chunks WHERE id <> ALL(%s)", ([r["id"] for r in rows],)
        ).rowcount
        total = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    print(f"Upserted {len(rows)} chunk(s), removed {deleted} stale, table now has {total}.")


def main() -> None:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--embed-only", action="store_true", help="only build the embeddings cache")
    ap.add_argument("--yes", action="store_true", help="skip the non-local confirmation")
    args = ap.parse_args()

    rows = load_chunks()
    print(f"{len(rows)} chunk(s) from {len(list(DATA.glob('*.md')))} file(s)")
    embed_missing(rows)
    if args.embed_only:
        return
    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set")
    load_into_db(rows, url, args.yes)


if __name__ == "__main__":
    main()
