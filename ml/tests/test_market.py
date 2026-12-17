from fastapi.testclient import TestClient

from codingict import market


def test_default_is_all_and_env_can_preset(tmp_path, monkeypatch):
    monkeypatch.delenv("CODINGICT_MARKET", raising=False)
    m = market.get(tmp_path)
    assert m["market"] == "ALL" and m["screens"] is None
    monkeypatch.setenv("CODINGICT_MARKET", "in")
    m = market.get(tmp_path)
    assert m["market"] == "IN" and "/tpa" in m["screens"] and m["profile"]["diagnosis_codes"] == "WHO ICD-10"


def test_set_and_profiles(tmp_path):
    us = market.set_market(tmp_path, "us", "admin@x.test")
    assert us["market"] == "US" and "/tpa" not in us["screens"] and us["set_by"] == "admin@x.test"
    assert market.get(tmp_path)["market"] == "US"
    india = market.set_market(tmp_path, "IN", None)
    assert any(r["status"] == "not_built" for r in india["profile"]["readiness"])
    try:
        market.set_market(tmp_path, "UK", None)
        raise AssertionError("UK accepted")
    except ValueError:
        pass


def test_api_round_trip(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from codingict import api
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    c = TestClient(api.app)
    assert c.get("/market").status_code == 200
    r = c.post("/market", json={"market": "IN"})
    assert r.status_code == 200 and r.json()["market"] == "IN"
    assert c.get("/market").json()["market"] == "IN"
    assert c.post("/market", json={"market": "XX"}).status_code == 422
    c.post("/market", json={"market": "ALL"})
