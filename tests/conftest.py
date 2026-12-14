import pytest

from backend import debuglog


@pytest.fixture(autouse=True)
def _isolated_trace_dir(tmp_path, monkeypatch):
    """Tests must never write into the real logs/ folder (it holds real sessions)."""
    monkeypatch.setattr(debuglog, "LOG_DIR", tmp_path / "logs")
    debuglog._recent.clear()


import pytest


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    from backend import main

    main._hits.clear()
    yield
    main._hits.clear()
