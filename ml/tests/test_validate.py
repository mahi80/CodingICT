from test_pipeline import pipe  # noqa: F401
import pytest

from codingict.validate import evidence_check as ev
from codingict.validate import riskcov, splits


def _recs():
    out = []
    for p in range(40):
        for k in range(3):   # three notes per patient, like copy-forward visits
            out.append({"patient_id": f"p{p}", "site": f"s{p % 4}", "date": f"2026-{1 + (p * 3 + k) % 12:02d}-15", "i": len(out)})
    return out


def test_A1_patient_split_never_leaks_and_missing_key_raises():
    tr, dv, te = splits.split(_recs(), by=("patient_id",), test_frac=0.25)
    assert te and tr and len(tr) + len(dv) + len(te) == 120
    splits.assert_no_leak(tr + dv, te)
    with pytest.raises(ValueError):
        splits.assert_no_leak([{"patient_id": "x"}], [{"patient_id": "x"}])
    with pytest.raises(ValueError):
        splits.split([{"site": "a"}], by=("patient_id",))


def test_site_and_time_holdout():
    tr, dv, te = splits.split(_recs(), by=("site",), test_frac=0.25)
    assert not splits.leaks(tr + dv, te, ("site",))["site"]
    tr, dv, te = splits.split(_recs(), by=("patient_id",), test_frac=0.2, time_holdout=True)
    assert not splits.leaks(tr + dv, te)["patient_id"]
    assert max(r["date"] for r in te) >= max(r["date"] for r in tr)


NOTE = ("FAMILY HISTORY: Mother with type 2 diabetes mellitus.\n"
        "ASSESSMENT AND PLAN:\n1. Hypertension - stable, continue lisinopril.\n2. No chest pain.")


def _span(word):
    s = NOTE.index(word)
    return {"start": s, "end": s + len(word), "text": word}


def test_A2_family_member_condition_is_unsupported_and_affirmed_is_supported():
    r = ev.score_spans(NOTE, [{"code": "E11.9", "evidence": [_span("type 2 diabetes mellitus")]},
                              {"code": "I10", "evidence": [_span("Hypertension")]},
                              {"code": "R07.9", "evidence": [_span("chest pain")]},
                              {"code": "Z00.00", "evidence": []}])
    v = {c["code"]: c["verdict"] for c in r["codes"]}
    assert v == {"E11.9": "unsupported", "I10": "supported", "R07.9": "unsupported", "Z00.00": "no_evidence"}
    assert r["codes"][0]["spans"][0]["verdict"] == "family"
    assert r["supported_rate"] == 0.25


def test_span_with_wrong_offsets_is_a_mismatch():
    bad = {"start": 0, "end": 5, "text": "Hyper"}
    assert ev.check_code(NOTE, "I10", [bad])["spans"][0]["verdict"] == "span_mismatch"


def test_A3_risk_coverage_matches_hand_count():
    rows = [{"score": 0.9, "correct": True}] * 8 + [{"score": 0.9, "correct": False}] * 2 + \
           [{"score": 0.5, "correct": True}] * 10 + [{"score": 0.99, "correct": True, "hard": True}] * 5
    c = riskcov.curve(rows, [0.8, 0.4], target=0.02, min_auto=5)
    assert c[0]["auto"] == 10 and c[0]["selective_risk"] == 0.2 and c[0]["coverage"] == 10 / 25 and not c[0]["safe"]
    assert c[1]["auto"] == 20 and c[1]["selective_risk"] == 0.1
    big = [{"score": 0.95, "correct": True, "spec": "a"}] * 400 + [{"score": 0.95, "correct": True, "spec": "b"}] * 10
    co = riskcov.by_cohort(big, "spec", [0.9], target=0.02, min_auto=30)
    assert co["a"]["best_safe"] is not None and co["b"]["best_safe"] is None   # too few claims to call b safe


def test_history_and_family_codes_accept_their_own_kind_of_span():
    note = "PAST MEDICAL HISTORY: history of myocardial infarction.\nFAMILY HISTORY: Father with colon cancer."
    s1 = note.index("myocardial infarction"); s2 = note.index("colon cancer")
    sp = lambda a, w: {"start": a, "end": a + len(w), "text": w}  # noqa: E731
    v = {c["code"]: c["verdict"] for c in ev.score_spans(note, [
        {"code": "I25.2", "evidence": [sp(s1, "myocardial infarction")]},
        {"code": "I21.9", "evidence": [sp(s1, "myocardial infarction")]},
        {"code": "Z80.0", "evidence": [sp(s2, "colon cancer")]}])["codes"]}
    assert v == {"I25.2": "supported", "I21.9": "unsupported", "Z80.0": "supported"}


def test_evidence_check_endpoint(pipe, tmp_path, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from codingict import api
    from test_pipeline import _workspace
    p, encs = pipe
    _workspace(p, tmp_path)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path); monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    monkeypatch.delenv("MULTI_TENANT", raising=False); api.ws.cache_clear()
    c = TestClient(api.app)
    eid = c.post("/encounters", json={"text": encs[0].text}, headers={"x-user-email": "c@x.com"}).json()["encounter_id"]
    r = c.get(f"/encounters/{eid}/evidence-check").json()
    assert r["encounter_id"] == eid and "limit" in r and r["n"] == len(r["codes"])
    assert c.get("/encounters/enc-nope/evidence-check").status_code == 404
    api.ws.cache_clear()
