"""The assistant answers from live data and never performs a write itself."""
import pytest
from fastapi.testclient import TestClient

from codingict import assistant
from codingict.api import app, ws

NOTE = ("Chief complaint: cough and fever for three days. Exam: lungs clear, temperature 38.4 C. "
        "Assessment: acute bronchitis. Plan: rest, fluids, follow up in one week.")


@pytest.fixture(scope="module")
def c():
    return TestClient(app)


def chat(c, msg, eid=None):
    r = c.post("/assistant/chat", json={"message": msg, "encounter_id": eid})
    assert r.status_code == 200
    return r.json()


def test_help_and_empty(c):
    assert "review queue" in chat(c, "help")["text"].lower()
    assert chat(c, "   ")["chips"]


def test_pasted_note_is_a_proposal_not_a_run(c):
    before = ws().stats()
    out = chat(c, "run this note: " + NOTE)
    assert out["intent"] == "run_note"
    a = out["actions"][0]
    assert a["kind"] == "run_note" and a["write"] is True and a["text"].startswith("Chief complaint")
    assert ws().stats() == before          # nothing ran


def test_queue_stats_flows(c):
    assert chat(c, "what is waiting for review?")["intent"] == "queue"
    assert chat(c, "give me a summary")["intent"] == "stats"
    out = chat(c, "list my flows")
    assert out["intent"] == "flows" and "flow" in out["text"].lower()


def test_explain_real_encounter_and_unknown_id(c):
    eid = c.post("/encounters", json={"text": NOTE}).json()["encounter_id"]
    out = chat(c, f"why was {eid} coded this way?")
    assert out["intent"] == "explain" and eid in out["text"]
    assert chat(c, "explain this", eid)["intent"] == "explain"       # page context
    assert "can't find" in chat(c, "explain enc-does-not-exist")["text"]


def test_navigation_and_intake_help(c):
    out = chat(c, "open the review queue")
    assert out["actions"][0]["path"] == "/queue" and out["actions"][0]["auto"]
    assert "12 MB" in chat(c, "how do I upload a scan?")["text"]


def test_no_review_action_is_ever_offered(c):
    for m in ("approve enc-1", "reject the coder queue item", "queue", "stats"):
        for a in chat(c, m)["actions"]:
            assert a["kind"] in ("go", "run_note")


def test_unknown_without_llm_offers_options(c, monkeypatch):
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "none")
    out = chat(c, "tell me a joke")
    assert out["intent"] == "unknown" and out["chips"]


def test_llm_general_answer_is_used_when_configured(c, monkeypatch):
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(assistant, "chat", lambda *a, **k: '{"intent":"general","eid":null,"page":null,"answer":"Modifier 25 marks a separate E/M on the same day."}')
    out = chat(c, "what does modifier 25 mean")
    assert out["llm"] and "separate" in out["text"]


def test_llm_garbage_falls_back(c, monkeypatch):
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(assistant, "chat", lambda *a, **k: "not json")
    assert chat(c, "tell me a joke")["intent"] == "unknown"


def test_code_lookup(c, tmp_path, monkeypatch):
    from codingict import refdata
    d = tmp_path / "icd10cm" / "2027"
    d.mkdir(parents=True)
    (d / "icd10cm_order_2027.txt").write_text(
        "00001 E1122   1 Type 2 diabetes mellitus with diabetic chronic kidney disease                  Type 2 diabetes mellitus with diabetic chronic kidney disease\n"
        "00002 Z9999   1 Dependence on other enabling machines and devices                                Dependence on other enabling machines and devices\n")
    monkeypatch.setattr(refdata, "ROOT", tmp_path)
    refdata.icd10cm.cache_clear()
    out = chat(c, "what is E11.22?")
    assert out["intent"] == "code_lookup" and "kidney" in out["text"] and "the model can assign it" in out["text"]
    out = chat(c, "icd codes for enabling machines")
    assert "Z99.99" in out["text"] and "cannot assign" in out["text"]
    assert "No ICD-10-CM code matches" in chat(c, "find codes for zzzz nothing")["text"]
    refdata.icd10cm.cache_clear()


def test_code_lookup_when_not_loaded(c, tmp_path, monkeypatch):
    from codingict import refdata
    monkeypatch.setattr(refdata, "ROOT", tmp_path)
    refdata.icd10cm.cache_clear()
    assert "not loaded" in chat(c, "what is E11.22?")["text"]
    refdata.icd10cm.cache_clear()
