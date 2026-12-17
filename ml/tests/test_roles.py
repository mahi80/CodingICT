"""Only admins can train, upload datasets, run autolearn or delete flows. Coders can still code and review."""
import pytest
from fastapi.testclient import TestClient

from codingict import api

TOKEN = {"x-backend-token": "t"}
FLOW = {"name": "Roles test", "description": "", "settings": {}, "nodes": [{"id": "note", "type": "input.note", "position": {"x": 0, "y": 0}, "config": {}}], "edges": []}


@pytest.fixture()
def secured(monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com")
    monkeypatch.setenv("APPROVED_EMAILS", "coder@example.com")
    c = TestClient(api.app)
    for e in ("boss@example.com", "coder@example.com"):
        c.post("/auth/users/login", json={"email": e, "name": e, "provider": "google", "verified": True}, headers=TOKEN)
    return c


def hdr(email):
    return {**TOKEN, "x-user-email": email}


def test_coder_is_refused_admin_actions(secured):
    c = secured
    for method, url, body in [("post", "/datasets", {"name": "x", "format": "csv", "content": "text,codes\na,b"}),
                              ("post", "/train", {"model_name": "x", "epochs": 1}),
                              ("post", "/autolearn/run", None),
                              ("delete", "/flows/anything", None)]:
        r = getattr(c, method)(url, headers=hdr("coder@example.com"), **({"json": body} if body else {}))
        assert r.status_code == 403, url
        r = getattr(c, method)(url, headers=TOKEN, **({"json": body} if body else {}))     # no identity at all
        assert r.status_code == 403, url


def test_admin_passes_the_gate_and_coder_can_still_edit(secured):
    c = secured
    fid = c.post("/flows", json=FLOW, headers=hdr("coder@example.com")).json()["flow"]["id"]
    assert c.put(f"/flows/{fid}", json=FLOW, headers=hdr("coder@example.com")).status_code == 200
    assert c.delete(f"/flows/{fid}", headers=hdr("coder@example.com")).status_code == 403
    assert c.delete(f"/flows/{fid}", headers=hdr("boss@example.com")).status_code == 200


def test_open_in_local_development(monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    c = TestClient(api.app)
    fid = c.post("/flows", json=FLOW).json()["flow"]["id"]
    assert c.delete(f"/flows/{fid}").status_code == 200
