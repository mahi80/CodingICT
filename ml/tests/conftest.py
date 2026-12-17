"""When DATABASE_URL is set (e.g. CI against PostgreSQL), give every test its own schema."""

import os
import uuid

import pytest


@pytest.fixture(autouse=True)
def _isolated_db_schema(monkeypatch):
    if os.environ.get("DATABASE_URL"):
        monkeypatch.setenv("CODINGICT_DB_SCHEMA", f"t_{uuid.uuid4().hex[:12]}")
    yield
