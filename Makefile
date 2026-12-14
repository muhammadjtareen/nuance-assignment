# The Perfect Alibi: install with `make install`, run with `make start`.
# Needs Python 3.10+ and Node 20+. Reads NUANCE_API_KEY from .env.

PY := $(shell for p in python3.13 python3.12 python3.11 python3.10 python3; do \
  if command -v $$p >/dev/null 2>&1 && $$p -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then echo $$p; break; fi; done)

.PHONY: check install start test

check:
	@test -n "$(PY)" || { echo "Python 3.10 or newer is required (macOS: brew install python@3.12)."; exit 1; }
	@command -v node >/dev/null 2>&1 || { echo "Node 20 or newer is required."; exit 1; }
	@node -e 'process.exit(parseInt(process.versions.node) >= 20 ? 0 : 1)' || { echo "Node 20 or newer is required (you have $$(node -v))."; exit 1; }

install: check
	$(PY) -m venv .venv
	.venv/bin/pip install -q --disable-pip-version-check -r backend/requirements.txt -r backend/requirements-dev.txt
	cd frontend && npm ci --no-audit --no-fund && npm run build
	@test -f .env || { cp .env.example .env; echo ""; echo "Created .env. Put your key in it (NUANCE_API_KEY=nk_...), then run: make start"; }

start:
	@grep -q '^NUANCE_API_KEY=nk_' .env 2>/dev/null || { echo "Put your key in .env as NUANCE_API_KEY=nk_... then run make start again."; exit 1; }
	@echo "Open http://localhost:$${PORT:-8000}  (Chrome; allow the microphone)"
	.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port $${PORT:-8000}

test:
	.venv/bin/python -m pytest tests -q
	cd frontend && npm test
