"""Package 7 T4: five roles with permissions, and a deny test for every role."""

from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from codingict import api
from codingict.users import ROLES, ROLE_PERMISSIONS, UserStore

TOKEN = {"x-backend-token": "t"}
DOMAIN = "example.test"
FLOW = {"name": "Role flow", "description": "", "settings": {},
        "nodes": [{"id": "note", "type": "input.note", "position": {"x": 0, "y": 0}, "config": {}}],
        "edges": []}


def _email(local: str) -> str:
    return f"{local}@{DOMAIN}"


def hdr(local: str) -> dict:
    return {**TOKEN, "x-user-email": _email(local)}


@pytest.fixture()
def secured(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    api.users.cache_clear()
    boss = _email("boss")
    monkeypatch.setenv("ADMIN_EMAILS", boss)
    monkeypatch.setenv("ADMINS_CAN_CODE", "0")      # strict separation of duties for these tests
    monkeypatch.setenv("APPROVED_EMAILS", ",".join(_email(n) for n in
                                                    ("coder", "auditor", "supervisor", "tenant_admin")))
    monkeypatch.setenv("USER_ROLES", ",".join(_email(n) + ":" + role for n, role in
                                              (("coder", "coder"), ("auditor", "auditor"),
                                               ("supervisor", "supervisor"), ("tenant_admin", "tenant_admin"))))
    c = TestClient(api.app)
    for local in ("boss", "coder", "auditor", "supervisor", "tenant_admin"):
        r = c.post("/auth/users/login", json={"email": _email(local), "name": local, "provider": "google",
                                              "email_verified": True}, headers=TOKEN)
        assert r.status_code == 200
    return c


def test_role_matrix_is_complete_and_separated():
    assert set(ROLES) == {"coder", "auditor", "supervisor", "physician", "tenant_admin", "platform_admin"}
    # The physician (level 3 of the review ladder) reads and answers; it never codes, edits flows or administers.
    assert ROLE_PERMISSIONS["physician"] == {"read", "review:write"}
    assert all(set(perms) <= set().union(*ROLE_PERMISSIONS.values()) for perms in ROLE_PERMISSIONS.values())
    assert "read" in ROLE_PERMISSIONS["auditor"] and "encounters:write" not in ROLE_PERMISSIONS["auditor"]
    assert "review:write" in ROLE_PERMISSIONS["supervisor"] and "flows:edit" not in ROLE_PERMISSIONS["supervisor"]
    assert "admin:tenant" in ROLE_PERMISSIONS["tenant_admin"] and "admin:platform" not in ROLE_PERMISSIONS["tenant_admin"]
    assert "roles:write" in ROLE_PERMISSIONS["platform_admin"]
    assert not {"encounters:write", "review:write", "flows:edit"} & ROLE_PERMISSIONS["platform_admin"]


def test_coder_denies_admin_and_role_actions(secured):
    c = secured
    for method, url, body in [
        ("post", "/train", {"model_name": "x"}),
        ("post", "/datasets", {"name": "x", "format": "csv", "content": "text,codes\na,b"}),
        ("post", "/autolearn/run", None),
        ("delete", "/flows/anything", None),
        ("post", f"/auth/users/{_email('auditor')}/role", {"role": "coder"}),
        ("get", "/auth/users", None),
        ("post", "/platform/anything", None),
    ]:
        kwargs = {"headers": hdr("coder")}
        if body is not None:
            kwargs["json"] = body
        r = getattr(c, method)(url, **kwargs)
        assert r.status_code == 403, (method, url, r.status_code)
    assert c.get("/flows", headers=hdr("coder")).status_code == 200


def test_auditor_is_read_only(secured):
    c = secured
    for method, url, body in [
        ("post", "/encounters", {"text": "x" * 40}),
        ("post", "/encounters/missing/review", {"action": "approve"}),
        ("post", "/flows", FLOW),
        ("put", "/flows/some-flow", FLOW),
        ("delete", "/flows/some-flow", None),
        ("post", "/train", {"model_name": "x"}),
        ("post", "/datasets", {"name": "x", "format": "csv", "content": "text,codes\na,b"}),
        ("post", "/autolearn/run", None),
        ("post", f"/auth/users/{_email('coder')}/role", {"role": "supervisor"}),
    ]:
        kwargs = {"headers": hdr("auditor")}
        if body is not None:
            kwargs["json"] = body
        r = getattr(c, method)(url, **kwargs)
        assert r.status_code == 403, (method, url, r.status_code)
    assert c.get("/flows", headers=hdr("auditor")).status_code == 200
    assert c.get("/models", headers=hdr("auditor")).status_code == 200
    assert c.get("/encounters", headers=hdr("auditor")).status_code == 200


def test_supervisor_can_only_read_and_review(secured):
    c = secured
    for method, url, body in [
        ("post", "/encounters", {"text": "x" * 40}),
        ("post", "/flows", FLOW),
        ("put", "/flows/some-flow", FLOW),
        ("delete", "/flows/some-flow", None),
        ("post", "/train", {"model_name": "x"}),
        ("post", "/datasets", {"name": "x", "format": "csv", "content": "text,codes\na,b"}),
        ("post", "/autolearn/run", None),
        ("post", f"/auth/users/{_email('coder')}/role", {"role": "auditor"}),
    ]:
        kwargs = {"headers": hdr("supervisor")}
        if body is not None:
            kwargs["json"] = body
        r = getattr(c, method)(url, **kwargs)
        assert r.status_code == 403, (method, url, r.status_code)
    # Review permission passes the gate; the unknown encounter is a 404, not a 403.
    r = c.post("/encounters/missing/review", json={"action": "approve"}, headers=hdr("supervisor"))
    assert r.status_code == 404
    assert c.get("/flows", headers=hdr("supervisor")).status_code == 200


def test_tenant_admin_is_not_platform_admin(secured):
    c = secured
    for method, url, body in [
        ("post", f"/auth/users/{_email('coder')}/role", {"role": "supervisor"}),
        ("get", "/platform/tenants", None),
    ]:
        kwargs = {"headers": hdr("tenant_admin")}
        if body is not None:
            kwargs["json"] = body
        r = getattr(c, method)(url, **kwargs)
        assert r.status_code == 403, (method, url, r.status_code)
    assert c.delete("/flows/nonexistent", headers=hdr("tenant_admin")).status_code == 200
    assert c.get("/auth/users", headers=hdr("tenant_admin")).status_code == 200
    assert c.get("/auth/pending-count", headers=hdr("tenant_admin")).status_code == 200
    assert c.post("/flows", json=FLOW, headers=hdr("tenant_admin")).status_code == 200


def test_platform_admin_cannot_do_clinical_writes_or_edit_flows(secured):
    c = secured
    for method, url, body in [
        ("post", "/encounters", {"text": "x" * 40}),
        ("post", "/encounters/missing/review", {"action": "approve"}),
        ("post", "/flows", FLOW),
        ("put", "/flows/some-flow", FLOW),
    ]:
        kwargs = {"headers": hdr("boss")}
        if body is not None:
            kwargs["json"] = body
        r = getattr(c, method)(url, **kwargs)
        assert r.status_code == 403, (method, url, r.status_code)
    assert c.get("/auth/users", headers=hdr("boss")).status_code == 200
    r = c.post(f"/auth/users/{_email('auditor')}/role", json={"role": "supervisor"}, headers=hdr("boss"))
    assert r.status_code == 200 and r.json()["role"] == "supervisor"
    assert c.delete("/flows/nonexistent", headers=hdr("boss")).status_code == 200


def test_unapproved_and_unknown_users_are_denied(secured):
    c = secured
    pending = _email("pending")
    assert c.post("/auth/users/login", json={"email": pending}, headers=TOKEN).json()["status"] == "pending"
    assert c.get("/flows", headers=hdr("pending")).status_code == 403
    assert c.get("/flows", headers={**TOKEN, "x-user-email": _email("ghost")}).status_code == 403
    assert c.get("/flows", headers=TOKEN).status_code == 403


def test_user_store_migrates_old_roleless_table_and_guards_admin_role(tmp_path, monkeypatch):
    p = tmp_path / "users.sqlite"
    con = sqlite3.connect(p)
    con.execute("""create table users (email text primary key, name text, provider text, status text not null,
        created double precision, last_login double precision, decided_by text, decided_at double precision)""")
    con.execute("insert into users values (?,?,?,?,?,?,?,?)",
                (_email("legacy"), "Legacy", "google", "approved", 1.0, 1.0, None, None))
    con.commit()
    con.close()
    us = UserStore(p, db_url="")  # exercise the legacy SQLite migration even when DATABASE_URL is set
    assert us.get(_email("legacy"))["role"] == "coder"
    assert us.set_role(_email("legacy"), "auditor", _email("boss"))["role"] == "auditor"
    with pytest.raises(ValueError):
        us.set_role(_email("legacy"), "superuser", _email("boss"))
    with pytest.raises(KeyError):
        us.set_role(_email("nobody"), "auditor", _email("boss"))
    monkeypatch.setenv("ADMIN_EMAILS", _email("boss"))
    us.login(_email("boss"), "Boss", "google")
    assert us.get(_email("boss"))["role"] == "platform_admin"
    with pytest.raises(ValueError):
        us.set_role(_email("boss"), "coder", _email("boss"))
    assert "roles:write" not in ROLE_PERMISSIONS["tenant_admin"]
    assert time.time() >= us.get(_email("legacy"))["created"]


def test_by_default_the_owner_can_code_and_review(secured, monkeypatch):
    """ADMINS_CAN_CODE defaults on, so a small team's admin (the owner) is not locked out of the workbench."""
    monkeypatch.delenv("ADMINS_CAN_CODE")
    c = secured
    assert c.post("/encounters", json={"text": "x" * 40}, headers=hdr("boss")).status_code != 403
    assert c.post("/ingest/document?filename=n.txt", content=b"CHIEF COMPLAINT: follow-up", headers=hdr("boss")).status_code != 403
    assert c.post("/encounters/missing/review", json={"action": "approve"}, headers=hdr("boss")).status_code == 404
    assert c.post("/flows", json=FLOW, headers=hdr("boss")).status_code == 200
    # other roles are unchanged
    assert c.post("/encounters", json={"text": "x" * 40}, headers=hdr("auditor")).status_code == 403
