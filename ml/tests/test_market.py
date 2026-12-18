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


def test_every_page_in_the_menu_is_shown_in_a_market_unless_it_belongs_to_the_other_one():
    """A market's list of screens filters the side menu. A page added to the menu and forgotten here would vanish for
    every tenant that has chosen a market (the Intelligence page did)."""
    import re
    from pathlib import Path
    nav = (Path(__file__).resolve().parents[2] / "web" / "components" / "Nav.tsx").read_text()
    menu = set(re.findall(r'\{ href: "(/[^"]*)", label:', nav.split("export default function Nav")[0]))
    assert {"/flows", "/intelligence", "/rcm", "/tpa"} <= menu
    only = {"US": {"/rcm"}, "IN": {"/tpa", "/billing"}}
    for m, profile in market.PROFILES.items():
        other = set().union(*(pages for k, pages in only.items() if k != m))
        assert set(profile["screens"]) == menu - other, m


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
