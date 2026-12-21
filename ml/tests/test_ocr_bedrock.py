"""Bedrock as the vision reader (handwriting): settings, the request with the image, and the answer."""
import base64
import io

import pytest
from PIL import Image

from codingict.ingest import llm_ocr
from codingict.llm import LLMError


def _png():
    b = io.BytesIO(); Image.new("L", (20, 10), 255).save(b, "PNG"); return base64.b64encode(b.getvalue()).decode()


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("CODINGICT_OCR_LLM", "bedrock")
    monkeypatch.setenv("OCR_LLM_MODEL", "example.vision-v1")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")


def test_config(env, monkeypatch):
    c = llm_ocr.config()
    assert c["ready"] and c["provider"] == "bedrock" and not c["sends_images_off_site"]
    monkeypatch.delenv("OCR_LLM_MODEL")
    assert llm_ocr.config()["why_not"] == "OCR_LLM_MODEL is not set"


def test_request_carries_the_image_and_the_answer_is_parsed(env):
    seen = []

    class Fake:
        def converse(self, **req):
            seen.append(req)
            return {"output": {"message": {"content": [{"text": '{"lines": ["Tab Augmentin [?] 625 1-0-1"], "fields": []}'}]}}}

    text = llm_ocr._bedrock_vision(_png(), llm_ocr.config(), 10, client=Fake())
    assert "[?]" in text
    parts = seen[0]["messages"][0]["content"]
    assert parts[0]["text"] == llm_ocr.PROMPT and parts[1]["image"]["format"] == "png"
    assert parts[1]["image"]["source"]["bytes"].startswith(b"\x89PNG")


def test_botocore_schema_accepts_the_request(env, monkeypatch):
    pytest.importorskip("boto3")
    from botocore.stub import Stubber
    from codingict.llm import _bedrock_client
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing"); monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    client = _bedrock_client("ap-south-1", 5)
    with Stubber(client) as stub:
        stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": '{"lines": []}'}]}},
                                       "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                                       "metrics": {"latencyMs": 1}})
        assert llm_ocr._bedrock_vision(_png(), llm_ocr.config(), 5, client=client) == '{"lines": []}'


def test_failure_is_an_llm_error(env):
    class Boom:
        def converse(self, **req):
            raise RuntimeError("AccessDeniedException")
    with pytest.raises(LLMError, match="AccessDenied"):
        llm_ocr._bedrock_vision(_png(), llm_ocr.config(), 5, client=Boom())
