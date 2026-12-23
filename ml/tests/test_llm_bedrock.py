"""Amazon Bedrock as the AI provider: settings, the Converse request, the shield, and failures."""

import pytest

from codingict import deid, llm
from codingict.llm import LLMError, LLMSettings


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def converse(self, **req):
        self.calls.append(req)
        if self.error:
            raise self.error
        return self.reply


def _reply(text):
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}}


@pytest.fixture
def bedrock_env(monkeypatch):
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "example.model-v1")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY", raising=False)


def test_settings_need_model_and_region(monkeypatch, bedrock_env):
    s = LLMSettings.from_env()
    assert (s.provider, s.model, s.base_url, s.ready) == ("bedrock", "example.model-v1", "ap-south-1", True)
    monkeypatch.delenv("BEDROCK_MODEL_ID")
    assert not LLMSettings.from_env().ready
    monkeypatch.setenv("BEDROCK_MODEL_ID", "example.model-v1")
    monkeypatch.delenv("AWS_REGION")
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    assert not LLMSettings.from_env().ready


def test_public_view_keeps_details_back_and_is_not_off_site(bedrock_env):
    d = LLMSettings.from_env().public()
    assert d["configured"] and d["patient_details_held_back"] and not d["sends_phi_off_site"]


def test_converse_request_shape(bedrock_env):
    c = FakeClient(_reply('{"agree": true}'))
    out = llm._bedrock([{"role": "system", "content": "rules"}, {"role": "user", "content": "note"}],
                       LLMSettings.from_env(), client=c)
    assert out == '{"agree": true}'
    req = c.calls[0]
    assert req["modelId"] == "example.model-v1"
    assert req["system"] == [{"text": "rules"}]
    assert req["messages"] == [{"role": "user", "content": [{"text": "note"}]}]
    assert req["inferenceConfig"] == {"temperature": 0.0}


def test_errors_become_llm_errors(bedrock_env):
    with pytest.raises(LLMError, match="AccessDenied"):
        class AccessDenied(Exception):
            pass
        llm._bedrock([{"role": "user", "content": "x"}], LLMSettings.from_env(), client=FakeClient(error=AccessDenied("no")))
    with pytest.raises(LLMError, match="unexpected Bedrock response"):
        llm._bedrock([{"role": "user", "content": "x"}], LLMSettings.from_env(), client=FakeClient({"output": {}}))


def test_not_ready_refuses_before_any_call(monkeypatch, bedrock_env):
    monkeypatch.delenv("BEDROCK_MODEL_ID")
    c = FakeClient(_reply("{}"))
    with pytest.raises(LLMError, match="BEDROCK_MODEL_ID"):
        llm._bedrock([{"role": "user", "content": "x"}], LLMSettings.from_env(), client=c)
    assert c.calls == []


def test_shield_is_on_for_bedrock_and_ids_never_reach_it(monkeypatch, bedrock_env):
    assert deid.enabled("bedrock")
    sent = []

    def fake(messages, settings):
        sent.append(messages)
        return "ok"

    monkeypatch.setattr(llm, "_bedrock", fake)
    # Names need the optional name model (the [names] extra); IDs and dates are held back by the patterns alone.
    llm.chat([{"role": "user", "content": "MRN 12345678, DOB 03/04/1961. Cough."}],
             LLMSettings.from_env(), json_mode=False)
    text = sent[0][0]["content"]
    assert "12345678" not in text and "03/04/1961" not in text
    assert "Cough" in text


def test_shield_can_be_turned_off(monkeypatch, bedrock_env):
    monkeypatch.setenv("CODINGICT_LLM_DEIDENTIFY", "off")
    assert not deid.enabled("bedrock")


def test_provider_listed_in_settings_and_connections(bedrock_env):
    from fastapi.testclient import TestClient
    from codingict.api import app
    from codingict import connections
    r = TestClient(app).get("/settings/llm").json()
    assert r["bedrock"]["configured"] and r["default"]["provider"] == "bedrock"
    line = connections._ai()
    assert line["state"] == "ready" and "Bedrock" in line["standard"]


def test_request_passes_botocore_validation(monkeypatch, bedrock_env):
    """The real client's schema checks the request (no network: the Stubber answers)."""
    pytest.importorskip("boto3")
    from botocore.stub import Stubber
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    client = llm._bedrock_client("ap-south-1", 5)
    with Stubber(client) as stub:
        stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": "{}"}]}},
                                       "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                                       "metrics": {"latencyMs": 1}})
        assert llm._bedrock([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
                            LLMSettings.from_env(), client=client) == "{}"
