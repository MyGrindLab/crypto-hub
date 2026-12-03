"""Smoke tests: the real app starts, serves its schema and answers health checks.

They catch dependency upgrades (FastAPI, Pydantic, Starlette...) that break the app as a whole.
"""

from fastapi.testclient import TestClient

from app import main


def test_openapi_schema_builds():
    schema = TestClient(main.app).get(main.app.openapi_url).json()
    assert schema["paths"]


def test_health():
    assert TestClient(main.app).get("/api/health").status_code == 200
