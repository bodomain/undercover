"""Fixtures for the backend's and the agent's tests."""

import pytest
from fastapi.testclient import TestClient

from backend.database import dispose, seed
from backend.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test its own freshly seeded database, whose sign-offs reach no
    agent's service: nothing listens on the port, so a sign-off stands alone."""
    path = tmp_path / "undercover.db"
    monkeypatch.setenv("UNDERCOVER_DB", str(path))
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
    seed(path)
    yield path
    dispose()


@pytest.fixture
def client():
    return TestClient(app)
