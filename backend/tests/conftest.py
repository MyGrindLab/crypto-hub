"""Tests run against a real PostgreSQL: `make test-backend` starts it, sets TEST_DATABASE_URL."""

import os

import pytest
import sqlalchemy as sa

from app import db, security

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.fixture(scope="session", autouse=True)
def test_database():
    """Create the test database once (next to the app's own) and bind the app to it."""
    if not TEST_URL:
        pytest.exit("TEST_DATABASE_URL is not set: run the tests with `make test-backend`", 2)
    base, name = TEST_URL.rsplit("/", 1)
    admin = sa.create_engine(f"{base}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(sa.text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
            conn.execute(sa.text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    db.configure(TEST_URL)
    yield
    db.engine.dispose()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Empty tables and a new encryption key for every test."""
    monkeypatch.setattr(db, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(security, "_fernet", None)
    monkeypatch.setattr(security, "SCRYPT_N", 2**10)  # production cost is ~0.3 s per hash
    monkeypatch.delenv("APP_SECRET", raising=False)
    monkeypatch.setenv("SYNC_INTERVAL_MINUTES", "0")
    tables = ", ".join(f'"{t.name}"' for t in db.Base.metadata.sorted_tables)
    with db.engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield
