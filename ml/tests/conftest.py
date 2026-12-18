"""When DATABASE_URL is set (e.g. CI against PostgreSQL), give every test its own schema."""

import os
import sys
import uuid

import pytest


@pytest.fixture(autouse=True)
def _isolated_db_schema(monkeypatch):
    if os.environ.get("DATABASE_URL"):
        monkeypatch.setenv("CODINGICT_DB_SCHEMA", f"t_{uuid.uuid4().hex[:12]}")
    yield


@pytest.fixture(autouse=True, scope="module")
def _close_db_pools_per_module():
    """Every test schema gets its own connection pools. Close them after each test module, so the suite does not run
    the server out of connections ("too many clients"), and drop cached workspaces that would point at closed pools.
    Per module rather than per test, because module-scoped fixtures keep using their pools across tests."""
    yield
    if os.environ.get("DATABASE_URL"):
        api = sys.modules.get("codingict.api")
        for name in ("ws", "users"):  # cached workspace and user store hold pools from this module's schemas
            clear = getattr(getattr(api, name, None), "cache_clear", None)
            if clear:
                clear()
        from codingict import db
        db.close_pools()
