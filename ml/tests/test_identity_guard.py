import pytest

from codingict import identity_guard as ig


def test_production_needs_backend_token():
    with pytest.raises(ig.InsecureConfiguration):
        ig.check_startup({"CODINGICT_ENV": "production"})
    with pytest.raises(ig.InsecureConfiguration):
        ig.check_startup({"RENDER": "true"})
    ig.check_startup({"RENDER": "true", "BACKEND_TOKEN": "s"})


def test_production_refuses_auth_disabled():
    with pytest.raises(ig.InsecureConfiguration):
        ig.check_startup({"CODINGICT_ENV": "production", "BACKEND_TOKEN": "s", "AUTH_DISABLED": "1"})


def test_local_development_allows_shortcuts():
    ig.check_startup({})
    ig.check_startup({"AUTH_DISABLED": "1"})


def test_token_check_accepts_current_and_next_only():
    assert ig.token_ok("a", ["a", ""])
    assert ig.token_ok("b", ["a", "b"])
    assert not ig.token_ok("c", ["a", "b"])
    assert not ig.token_ok("", ["", ""])
    assert not ig.token_ok(None, ["a", ""])


def test_api_accepts_rotation_token(monkeypatch):
    from fastapi.testclient import TestClient
    from codingict import api
    monkeypatch.setattr(api, "BACKEND_TOKEN", "old")
    monkeypatch.setenv("BACKEND_TOKEN_NEXT", "new")
    c = TestClient(api.app)
    assert c.get("/tenant", headers={"x-backend-token": "wrong"}).status_code == 401
    for t in ("old", "new"):
        r = c.get("/tenant", headers={"x-backend-token": t})
        assert r.json().get("detail") != "missing or invalid backend token"
    assert c.get("/tenant").status_code == 401
