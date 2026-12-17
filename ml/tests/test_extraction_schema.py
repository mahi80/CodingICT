import pytest

from codingict.validate import (
    FINDING_SCHEMA,
    FINDING_STATUSES,
    check_finding,
    check_findings,
    evidence_check as ev,
    finding_from_span,
    normalize_finding,
    score_spans,
    validate_finding,
)


NOTE = ("ASSESSMENT: Type 2 diabetes with chronic kidney disease.\n"
        "Denies chest pain.\n"
        "Possible sleep apnea.\n"
        "FAMILY HISTORY: Mother with colon cancer.")


def _finding(code, phrase, status="confirmed", poa=True, page=1, bbox=(10, 20, 110, 34), text=None, **extra):
    start = NOTE.index(phrase)
    end = start + len(phrase)
    return {
        "code": code, "status": status, "present_on_admission": poa,
        "span": {"start": start, "end": end, "text": NOTE[start:end] if text is None else text},
        "page_box": {"page": page, "bbox": list(bbox)}, **extra,
    }


def test_schema_lists_four_statuses_and_required_fields():
    assert FINDING_STATUSES == ("confirmed", "negated", "hypothetical", "family_history")
    assert set(FINDING_SCHEMA["required"]) == {"code", "status", "present_on_admission", "span", "page_box"}
    assert FINDING_SCHEMA["properties"]["status"]["enum"] == list(FINDING_STATUSES)
    assert FINDING_SCHEMA["properties"]["page_box"]["properties"]["bbox"]["minItems"] == 4


@pytest.mark.parametrize("status,phrase,code", [
    ("confirmed", "Type 2 diabetes with chronic kidney disease", "E11.22"),
    ("negated", "chest pain", "R07.9"),
    ("hypothetical", "sleep apnea", "G47.33"),
    ("family_history", "colon cancer", "Z80.0"),
])
def test_valid_findings_for_each_status(status, phrase, code):
    f = _finding(code, phrase, status=status, poa=status == "confirmed")
    res = validate_finding(f, NOTE)
    assert res["valid"] and res["errors"] == []
    assert res["finding"]["status"] == status
    assert res["finding"]["span"]["text"] == phrase
    assert res["finding"]["page_box"] == {"page": 1, "bbox": [10, 20, 110, 34]}


def test_status_controls_support():
    assert check_finding(NOTE, _finding("E11.22", "Type 2 diabetes with chronic kidney disease"))["verdict"] == "supported"
    assert check_finding(NOTE, _finding("R07.9", "chest pain", status="negated", poa=False))["verdict"] == "unsupported"
    assert check_finding(NOTE, _finding("G47.33", "sleep apnea", status="hypothetical", poa=False))["verdict"] == "unsupported"
    assert check_finding(NOTE, _finding("Z80.0", "colon cancer", status="family_history", poa=False))["verdict"] == "supported"
    assert check_finding(NOTE, _finding("C18.9", "colon cancer", status="family_history", poa=False))["verdict"] == "unsupported"


def test_declared_status_must_match_note_context():
    wrong = _finding("R07.9", "chest pain", status="confirmed")
    out = check_finding(NOTE, wrong)
    assert out["verdict"] == "unsupported" and out["context_status"] == "negated"
    assert "does not match note context" in out["reasons"][0]


@pytest.mark.parametrize("mutate,message", [
    (lambda f: f.update(status="historical"), "status must be one of"),
    (lambda f: f.update(status="affirmed"), "status must be one of"),
    (lambda f: f.pop("present_on_admission"), "present_on_admission flag is required"),
    (lambda f: f.update(present_on_admission="Y"), "present_on_admission must be true or false"),
    (lambda f: f.pop("page_box"), "page_box.bbox must be"),
    (lambda f: f["page_box"].update(page=0), "page_box.page must be"),
    (lambda f: f["page_box"].update(bbox=[10, 20, 5, 34]), "page_box.bbox must be"),
    (lambda f: f["page_box"].update(bbox=[10, 20, 30]), "page_box.bbox must be"),
    (lambda f: f["span"].update(text="not in note"), "does not match"),
    (lambda f: f["span"].update(end=99999), "out of bounds"),
    (lambda f: f["span"].update(start=f["span"]["end"]), "0 <= start < end"),
])
def test_invalid_findings_are_rejected(mutate, message):
    f = _finding("E11.22", "Type 2 diabetes with chronic kidney disease")
    mutate(f)
    res = validate_finding(f, NOTE)
    assert not res["valid"]
    assert any(message in e for e in res["errors"])
    assert check_finding(NOTE, f)["verdict"] == "invalid"
    if message in ("does not match", "out of bounds"):
        return  # these need the note text; normalize_finding has no note
    with pytest.raises(ValueError, match=message):
        normalize_finding(f)


def test_flat_span_and_poa_alias_are_normalized():
    start = NOTE.index("Type 2 diabetes with chronic kidney disease")
    end = start + len("Type 2 diabetes with chronic kidney disease")
    flat = {"code": "e11.22", "status": "family history", "poa": False,
            "start": start, "end": end, "text": NOTE[start:end], "page": 2, "bbox": [1, 2, 3, 4]}
    norm = normalize_finding(flat)
    assert norm["code"] == "E11.22" and norm["status"] == "family_history" and norm["present_on_admission"] is False
    assert norm["page_box"] == {"page": 2, "bbox": [1, 2, 3, 4]}


def test_page_offsets_must_contain_the_span_on_the_stated_page():
    f = _finding("E11.22", "Type 2 diabetes with chronic kidney disease", page=2)
    offsets = [{"page": 1, "start": 0, "end": len(NOTE)}, {"page": 2, "start": 0, "end": 10}]
    res = validate_finding(f, NOTE, offsets)
    assert not res["valid"] and any("outside the stated page" in e for e in res["errors"])
    bad_page = _finding("E11.22", "Type 2 diabetes with chronic kidney disease", page=3)
    assert any("not in the source page offsets" in e for e in validate_finding(bad_page, NOTE, offsets)["errors"])
    good = _finding("E11.22", "Type 2 diabetes with chronic kidney disease", page=1)
    assert validate_finding(good, NOTE, offsets)["valid"]


def test_check_findings_aggregates_rates():
    findings = [
        _finding("E11.22", "Type 2 diabetes with chronic kidney disease"),
        _finding("G47.33", "sleep apnea", status="hypothetical", poa=False),
        _finding("E11.22", "Type 2 diabetes with chronic kidney disease", status="historical"),
    ]
    out = check_findings(NOTE, findings)
    assert out["n"] == 3 and out["schema"] == "extraction-finding-v1"
    assert out["supported_rate"] == pytest.approx(1 / 3)
    assert out["unsupported_rate"] == pytest.approx(1 / 3)
    assert out["invalid_rate"] == pytest.approx(1 / 3)


def test_legacy_spans_still_work_and_schema_spans_are_checked_in_score_spans():
    start = NOTE.index("Type 2 diabetes with chronic kidney disease")
    end = start + len("Type 2 diabetes with chronic kidney disease")
    legacy = {"start": start, "end": end, "text": NOTE[start:end], "weight": 0.9}
    assert score_spans(NOTE, [{"code": "E11.22", "evidence": [legacy]}])["supported_rate"] == 1.0

    enhanced = _finding("E11.22", "Type 2 diabetes with chronic kidney disease")
    res = score_spans(NOTE, [{"code": "E11.22", "evidence": [{**enhanced["span"], **enhanced}]}])
    assert res["supported_rate"] == 1.0

    bad = {**_finding("E11.22", "Type 2 diabetes with chronic kidney disease"), "present_on_admission": "maybe",
           "span": {"start": start, "end": end, "text": NOTE[start:end]}, "page_box": {"page": 1, "bbox": [0, 0, 10, 10]}}
    span = {"start": start, "end": end, "text": NOTE[start:end], "status": "confirmed",
            "present_on_admission": "maybe", "page_box": bad["page_box"]}
    res2 = score_spans(NOTE, [{"code": "E11.22", "evidence": [span]}])
    assert res2["unsupported_rate"] == 1.0 and res2["codes"][0]["status"] == "invalid"


def test_finding_from_span_builds_the_canonical_schema():
    span = {"start": NOTE.index("sleep apnea"), "end": NOTE.index("sleep apnea") + len("sleep apnea"),
            "text": "sleep apnea", "weight": 0.4}
    f = finding_from_span(NOTE, "G47.33", span, [{"page": 1, "start": 0, "end": len(NOTE)}])
    assert f["status"] == "hypothetical" and f["present_on_admission"] is False
    assert f["page_box"]["page"] == 1 and f["span"]["text"] == "sleep apnea"
    assert validate_finding(f, NOTE)["valid"]
    res = score_spans(NOTE, [{"code": "G47.33", "evidence": [f]}])
    assert res["unsupported_rate"] == 1.0

    affirmed = {"start": NOTE.index("Type 2 diabetes"), "end": NOTE.index("Type 2 diabetes") + 15, "text": "Type 2 diabetes"}
    af = finding_from_span(NOTE, "E11.9", affirmed)
    assert af["status"] == "confirmed" and af["present_on_admission"] is True
    assert validate_finding(af, NOTE)["valid"]
