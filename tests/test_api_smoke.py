"""The FastAPI surface imports and answers the health probe without external services."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api import app


def test_healthz():
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

