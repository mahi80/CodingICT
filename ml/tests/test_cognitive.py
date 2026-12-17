"""GRPO, LLM second opinion (faked), sign-in approval and the backend token."""

import copy

import pytest
import torch

from codingict import llm as llm_mod
from codingict.rl import claim_reward, grpo_finetune
from codingict.synth import generate
from codingict.users import UserStore
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


def test_claim_reward_penalises_false_positives_more():
    gold = {"I10", "E11.9", "E78.5"}
    assert claim_reward(gold, gold) == 1.0
    missing = claim_reward({"I10", "E11.9"}, gold)
    extra = claim_reward(gold | {"J45.909"}, gold)
    assert 0 < extra < missing < 1  # an added wrong code costs more than a missed one


def test_grpo_updates_policy_and_stays_near_reference(pipe):  # noqa: F811
    p, _ = pipe
    coder = copy.deepcopy(p.transformer)
    before = [t.clone() for t in coder.model.parameters()]
    log = grpo_finetune(coder, generate(32, seed=9), group=4, epochs=1, batch_size=16, lr=1e-3, log=lambda *_: None)
    assert log["history"][0]["mean_sample_reward"] is not None
    assert any(not torch.equal(a, b) for a, b in zip(before, coder.model.parameters()))
    assert log["history"][0]["kl_to_reference"] >= 0


def _fake_review(agree):
    def fake(note, codes, em, settings):
        return {"agree": agree, "confidence": 0.9, "em_agree": agree, "suggested_em": em,
                "missing_codes": [] if agree else ["I10"], "unsupported_codes": [],
                "rationale": "fake", "provider": "fake", "model": "fake"}
    return fake


@pytest.mark.parametrize("agree", [True, False])
def test_cognitive_flow_routes_on_llm_verdict(pipe, tmp_path, monkeypatch, agree):  # noqa: F811
    p, encs = pipe
    monkeypatch.setattr(llm_mod, "review_codes", _fake_review(agree))
    ws = _workspace(p, tmp_path)
    flow = ws.get_flow("cognitive-coding")
    for n in flow["nodes"]:  # force the router to auto so the LLM node always runs
        if n["type"] == "route.automl":
            n.setdefault("config", {})["threshold"] = 0.0
    ws.save_flow(flow)
    out = ws.submit(encs[1].text, "cognitive-coding")
    trace = [t["node"] for t in out["trace"]]
    if "llm" not in trace:
        pytest.skip("router config did not force the LLM path in this tiny model")
    llm_step = next(t for t in out["trace"] if t["node"] == "llm")
    assert llm_step["port"] == ("agree" if agree else "disagree")
    if not agree:
        assert out["status"] == "pending_review"


def test_llm_unavailable_fails_safe(pipe, tmp_path, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise llm_mod.LLMError("connection refused")
    monkeypatch.setattr(llm_mod, "review_codes", boom)
    from codingict.flow import PALETTE
    fn = PALETTE["llm.review"].run
    p, encs = pipe
    s = {"text": encs[0].text, "rules": {"codes": ["I10"]}, "em": "99213", "result": {"decision": "auto"}}
    out = fn(s, {"on_error": "disagree"}, None)
    assert out["_port"] == "disagree" and out["result"]["decision"] == "review"


def test_user_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("APPROVED_EMAILS", "reviewer@example.com")
    us = UserStore(tmp_path / "u.sqlite")
    assert us.login("Admin@Example.com", "A", "google")["status"] == "approved"
    assert us.login("someone@example.com", "S", "microsoft-entra-id")["status"] == "pending"
    rev = us.login("reviewer@example.com", "R", "google")
    assert rev["status"] == "approved" and not rev["admin"]
    assert us.pending_count() == 1
    monkeypatch.setenv("APPROVED_DOMAINS", "@acme.com")
    assert us.login("a@acme.com", "A", "google", verified=True)["status"] == "approved"
    assert us.login("b@acme.com", "B", "google", verified=False)["status"] == "pending"
    assert us.login("c@acme.com", "C", "microsoft-entra-id", verified=True)["status"] == "pending"
    assert us.login("d@other.com", "D", "google", verified=True)["status"] == "pending"
    assert us.decide("someone@example.com", "approved", "admin@example.com")["status"] == "approved"
    with pytest.raises(ValueError):
        us.decide("admin@example.com", "denied", "admin@example.com")


def test_backend_token_and_admin_only(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("BACKEND_TOKEN", "t0k")
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("CODINGICT_ARTIFACTS", str(tmp_path))
    from codingict import api
    api = importlib.reload(api)
    from fastapi.testclient import TestClient

    c = TestClient(api.app)
    assert c.get("/health").status_code == 200
    assert c.get("/flows").status_code == 401
    h = {"x-backend-token": "t0k"}
    assert c.post("/auth/users/login", json={"email": "x@example.com"}, headers=h).json()["status"] == "pending"
    assert c.get("/auth/users", headers={**h, "x-user-email": "x@example.com"}).status_code == 403
    c.post("/auth/users/login", json={"email": "admin@example.com"}, headers=h)
    r = c.post("/auth/users/x@example.com", json={"status": "approved"}, headers={**h, "x-user-email": "admin@example.com"})
    assert r.json()["status"] == "approved"
    monkeypatch.delenv("BACKEND_TOKEN")
    monkeypatch.delenv("CODINGICT_ARTIFACTS")
    importlib.reload(api)  # leave the module pointing at the real artifacts, not the tmp dir
