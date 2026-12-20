"""Patient details are taken out of what goes to a hosted AI model and put back into its answer (deid.py)."""
from __future__ import annotations

import json

import pytest

from codingict import deid, llm
from codingict.deid import Shield
from codingict.synth import generate

HEADER = """Patient: Ramesh Kumar Sharma  MRN: A1234567  DOB: 12/03/1958  Phone: +91 98765 43210
Address: 14 MG Road, Sector 18, Noida   PIN: 201301   Email: ramesh.s@example.com
ABHA: 91-1234-5678-9012  Aadhaar 1234 5678 9012  Policy No: HDF/2026/77812  SSN 123-45-6789
Date of service: 20 Dec 2026. Mr. Sharma is a 67-year-old male. Dr. Anita Rao reviewed. US cell (555) 123-4567.
Mother aged 94 years. HbA1c 8.2 on 2026-11-02. PAN ABCDE1234F. Portal https://portal.example.org/p/88. Lives at 22 Oak Street.
PATIENT NAME: SUNITA DEVI   Ph 0120-4567890"""
CLINICAL = """ASSESSMENT: Type 2 diabetes with CKD stage 3 (E11.22), hypertension (I10). BP 150/90, pain 7/10, temp 101.2 F.
Metformin 500 mg BID, 3 tabs x 5 days, 1200 hrs. Follow up 2027. Patient: denies chest pain. Provider: Cardiology.
Will address the above at the next visit. Policy gives cover for 30 days. Patient name: Unknown
Name: Not Recorded"""
SECRETS = ["Ramesh", "Sharma", "A1234567", "12/03/1958", "98765", "MG Road", "201301", "ramesh.s@example.com",
           "1234-5678-9012", "1234 5678 9012", "HDF/2026/77812", "123-45-6789", "20 Dec 2026", "Anita Rao",
           "555) 123-4567", "94 years", "2026-11-02", "ABCDE1234F", "portal.example.org", "22 Oak Street", "SUNITA",
           "4567890"]


def test_every_kind_of_detail_is_held_back_and_put_back_exactly():
    s = Shield()
    out = s.scrub(HEADER + "\n" + CLINICAL)
    for secret in SECRETS:
        assert secret not in out, secret
    assert s.restore(out) == HEADER + "\n" + CLINICAL
    assert set(s.summary()) >= {"NAME", "ID", "DATE", "PHONE", "EMAIL", "ADDRESS", "ZIP", "ABHA", "AADHAAR", "SSN", "PAN",
                                "URL", "AGE"}
    assert all(isinstance(n, int) for n in s.summary().values())          # counts only, never the values


def test_what_the_model_needs_to_judge_the_coding_is_left_alone():
    s = Shield()
    assert s.scrub(CLINICAL) == CLINICAL
    assert "67-year-old" in s.scrub(HEADER)                                 # ages up to 89 stay


def test_a_label_after_a_name_is_not_taken_into_the_name():
    out = Shield().scrub("Patient: Ravi Kumar MRN: 445566")
    assert out == "Patient: [NAME-1] MRN: [ID-1]"


def test_the_same_value_gets_the_same_placeholder_and_a_year_alone_is_kept():
    s = Shield()
    out = s.scrub("DOB: 01/02/1950. Seen 01/02/1950 again in 2026. MRN: X99881 and mrn x99881.")
    assert out.count("[DATE-1]") == 2 and "2026" in out and out.count("[ID-1]") == 2


def test_generated_clinical_notes_are_not_touched():
    """No patient details are in the generated notes, so anything held back would be a false alarm."""
    for e in generate(800, seed=5):
        s = Shield()
        assert s.scrub(e.text) == e.text, s.summary()


def test_a_json_answer_stays_valid_json_when_a_value_has_a_quote():
    s = Shield()
    out = s.scrub('Address: 5 "Green" Lane, Back\\Bay')
    answer = '{"rationale": "lives at ' + out.split(': ', 1)[1] + '"}'
    back = json.loads(s.restore(answer, json_text=True))
    assert back["rationale"] == 'lives at 5 "Green" Lane, Back\\Bay'


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY", raising=False)
    sent = {}

    def fake(url, payload, headers, timeout):
        sent["payload"] = payload
        user = payload["messages"][-1]["content"]
        return {"choices": [{"message": {"content": json.dumps({"rationale": "quoting: " + user[:120]})}}]}
    monkeypatch.setattr(llm, "_http_json", fake)
    return sent


def test_a_hosted_call_sends_no_detail_and_the_answer_reads_as_the_note(hosted):
    settings = llm.LLMSettings.from_env("openrouter")
    text = llm.chat([{"role": "system", "content": "You are a coder. Example: DOB 01/01/2000."},
                     {"role": "user", "content": HEADER}], settings)
    sent = json.dumps(hosted["payload"])
    for secret in SECRETS:
        assert secret not in sent, secret
    assert hosted["payload"]["messages"][0]["content"] == "You are a coder. Example: DOB 01/01/2000."  # our prompt untouched
    assert json.loads(text)["rationale"] == "quoting: " + HEADER[:len(json.loads(text)["rationale"]) - 9]


def test_the_setting_turns_it_off_and_a_local_model_is_not_scrubbed_by_default(hosted, monkeypatch):
    monkeypatch.setenv("CODINGICT_LLM_DEIDENTIFY", "off")
    llm.chat([{"role": "user", "content": HEADER}], llm.LLMSettings.from_env("openrouter"))
    assert "Ramesh" in json.dumps(hosted["payload"])
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY")
    assert deid.enabled("openrouter") and not deid.enabled("ollama")
    monkeypatch.setenv("CODINGICT_LLM_DEIDENTIFY", "on")
    assert deid.enabled("ollama")


def test_preflight_says_whether_details_are_held_back(monkeypatch):
    from codingict import preflight
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY", raising=False)

    def llm_line():
        return next(c for c in preflight.run(None)["checks"] if "LLM" in c["check"])
    line = llm_line()
    assert line["level"] == "green" and "held back" in line["detail"]
    monkeypatch.setenv("CODINGICT_LLM_DEIDENTIFY", "off")
    line = llm_line()
    assert line["level"] == "amber" and "NOT held back" in line["detail"]


def _model_or_skip():
    from codingict import deid
    if deid._model() is None:
        pytest.skip("the name finder (spaCy en_core_web_sm) is not installed here")


def test_unlabelled_names_are_found_by_the_model_and_put_back(monkeypatch):
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY_NAMES", raising=False)
    _model_or_skip()
    text = "Accompanied by son Rahul. Discussed with Anita Rao over the phone. Wife Sunita Devi called."
    s = Shield()
    out = s.scrub(text)
    for name in ("Rahul", "Anita Rao", "Sunita Devi"):
        assert name not in out, out
    assert s.restore(out) == text


def test_the_model_leaves_medicines_diseases_and_eponyms_alone(monkeypatch):
    monkeypatch.delenv("CODINGICT_LLM_DEIDENTIFY_NAMES", raising=False)
    _model_or_skip()
    text = ("History of Parkinson disease, Crohn's disease and Barrett esophagus. Hashimoto thyroiditis stable. "
            "Holter monitor placed. Started rosuvastatin and apixaban. Vitamin B12 low. Paroxysmal AFib. "
            "Diagnosis: Hashimoto Thyroiditis. History of Guillain Barre syndrome.")
    assert Shield().scrub(text) == text
    for e in generate(300, seed=13):                       # no names in generated notes: nothing may change
        assert Shield().scrub(e.text) == e.text


def test_names_by_patterns_only_when_asked(monkeypatch):
    from codingict import deid
    monkeypatch.setenv("CODINGICT_LLM_DEIDENTIFY_NAMES", "patterns")
    assert deid._model() is None and deid.names_found("Discussed with Anita Rao today.") == []
