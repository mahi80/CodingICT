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
    if os.environ.get("DATABASE_URL"):
        # Each test's schema gets its own connection pools; close them so the suite does not run the server out of
        # connections ("too many clients"), and drop cached workspaces that would still point at the closed pools.
        api = sys.modules.get("codingict.api")
        if api is not None:
            api.ws.cache_clear()
        from codingict import db
        db.close_pools()
