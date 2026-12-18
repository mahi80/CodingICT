"""Milestone 2: allow-listed tools with typed contracts, permission and market checks, retries and a trace."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from codingict import api
from codingict.intelligence import tools
from codingict.intelligence.schemas import SideEffect, ToolError, ToolSpec
from codingict.intelligence.trace import Trace

ALL = {"read", "encounters:write"}


def test_registry_lists_typed_tools():
    names = {t["name"] for t in tools.describe()}
    assert {"code_validity", "evidence_check", "coding_guideline_rules", "claim_edit_validator",
            "appeal_draft_generator"} <= names
    for t in tools.describe():
        assert t["input"]["type"] == "object" and t["output"]["type"] == "object"
        assert t["side_effect"] in ("read", "draft", "commit")


def test_unknown_tool_permission_market_and_bad_input_are_refused_and_traced():
    tr = Trace("t", "a@x")
    with pytest.raises(ToolError) as e:
        tools.run("rm_rf", {}, permissions=ALL, market="US", trace=tr)
    assert e.value.kind == "not_permitted"
    with pytest.raises(ToolError) as e:
        tools.run("appeal_draft_generator", {"claim_id": "x"}, permissions={"read"}, market="US", trace=tr)
    assert e.value.kind == "not_permitted"
    with pytest.raises(ToolError) as e:
        tools.run("code_validity", {"code": "E11.9", "date_of_service": "2026-12-01"}, permissions=ALL, market="IN", trace=tr)
    assert e.value.kind == "precondition_failed"
    with pytest.raises(ToolError) as e:
        tools.run("code_validity", {"code": "not a code", "date_of_service": "2026-12-01"}, permissions=ALL,
                  market="US", trace=tr)
    assert e.value.kind == "invalid_input"
    assert [s["error"]["kind"] for s in tr.steps] == ["not_permitted", "not_permitted", "precondition_failed",
                                                      "invalid_input"]


def test_read_tool_runs_and_is_traced():
    tr = Trace("t", "a@x")
    out = tools.run("coding_guideline_rules", {"concepts": []}, permissions=ALL, market="US", trace=tr)
    assert out.codes == [] and tr.steps[-1]["output"]["codes"] == [] and tr.steps[-1]["error"] is None


class _In(BaseModel):
    n: int


class _Out(BaseModel):
    n: int


def test_timeouts_retry_read_tools_only_and_commit_rules():
    calls = []

    def slow(a):
        calls.append(1)
        time.sleep(0.3)
        return {"n": a.n}

    tools.register(ToolSpec(name="test_slow_read", description="t", input_model=_In, output_model=_Out, timeout_s=0.05,
                            retries=2, fn=slow))
    try:
        tr = Trace("t", "a@x")
        with pytest.raises(ToolError) as e:
            tools.run("test_slow_read", {"n": 1}, permissions=ALL, market="US", trace=tr)
        assert e.value.kind == "timeout" and len(tr.steps) == 3          # 1 try + 2 retries
        with pytest.raises(ValueError):
            tools.register(ToolSpec(name="test_bad_commit", description="t", input_model=_In, output_model=_Out,
                                    side_effect=SideEffect.COMMIT, retries=1, fn=slow))
        tools.register(ToolSpec(name="test_commit", description="t", input_model=_In, output_model=_Out,
                                side_effect=SideEffect.COMMIT, idempotent=False, fn=lambda a: {"n": a.n}))
        with pytest.raises(ToolError):
            tools.run("test_commit", {"n": 1}, permissions=ALL, market="US", trace=Trace("t", "a@x"))
        with pytest.raises(ToolError):  # the requester cannot approve their own commit
            tools.run("test_commit", {"n": 1}, permissions=ALL, market="US", trace=Trace("t", "a@x"),
                      idempotency_key="k", approved_by="a@x")
        assert tools.run("test_commit", {"n": 2}, permissions=ALL, market="US", trace=Trace("t", "a@x"),
                         idempotency_key="k", approved_by="b@x").n == 2
    finally:
        for n in ("test_slow_read", "test_commit"):
            tools.REGISTRY.pop(n, None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    yield TestClient(api.app)
    api.ws.cache_clear()


def test_api_runs_a_tool_and_keeps_the_trace(client):
    assert any(t["name"] == "code_validity" for t in client.get("/intelligence/tools").json())
    r = client.post("/intelligence/tools/coding_guideline_rules?market=US", json={"concepts": []})
    assert r.status_code == 200 and r.json()["trace"]["steps"][0]["tool"] == "coding_guideline_rules"
    bad = client.post("/intelligence/tools/coding_guideline_rules?market=IN", json={"concepts": []})
    assert bad.status_code == 409
    assert [t["task"] for t in client.get("/intelligence/traces").json()] == ["tool:coding_guideline_rules"] * 2
