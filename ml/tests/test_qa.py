import pytest

from codingict.qa import QA


class FakeWs:
    def __init__(self, n_auto=40, n_coder=20):
        self.rows = [{"encounter_id": f"a{i}", "decision": "auto"} for i in range(n_auto)] + \
                    [{"encounter_id": f"c{i}", "decision": "review"} for i in range(n_coder)]
        self.views = {r["encounter_id"]: {"text": f"note {r['encounter_id']}", "claim": {
            "icd10": [{"code": "E11.9"}, {"code": "I10"}], "reviewer": "coder@x" if r["decision"] != "auto" else None,
            "router_score": 0.97}} for r in self.rows}

    def encounters(self, status, queue, limit):
        return self.rows

    def view(self, eid):
        return self.views.get(eid)


def test_draw_audit_report(tmp_path):
    ws, qa = FakeWs(), QA(tmp_path)
    d = qa.draw(ws, pct=5, minimum=3, seed=1)
    assert d["auto"] == 3 and d["coder"] == 3                          # 5% of 40 = 2, so the minimum of 3 applies
    assert qa.draw(ws, pct=5, minimum=3, seed=1)["drawn"] == 6         # never draws the same encounter twice
    items = qa.items()
    first = next(i for i in items if i["lane"] == "auto")
    assert "result" not in first and "E11.9" not in str(qa.note_for_audit(ws, first["encounter_id"]))
    r = qa.audit(ws, first["encounter_id"], "auditor@x", ["E11.9", "I10"])
    assert r["agreed"] and r["family_results"] == {"E11": True, "I10": True}
    coder_item = next(i for i in items if i["lane"] == "coder")
    with pytest.raises(ValueError):
        qa.audit(ws, coder_item["encounter_id"], "coder@x", ["E11.9"])  # the coder cannot audit their own claim
    r2 = qa.audit(ws, coder_item["encounter_id"], "auditor@x", ["E11.65", "I10"])
    assert not r2["agreed"] and r2["missed"] == ["E11.65"] and r2["extra"] == ["E11.9"]
    with pytest.raises(ValueError):
        qa.audit(ws, first["encounter_id"], "auditor@x", ["E11.9"])
    rep = qa.report()
    assert rep["lanes"]["auto"]["agreement_pct"] == 100.0 and rep["lanes"]["coder"]["agreement_pct"] == 0.0
    assert rep["lanes"]["auto"]["lower_bound_pct"] < 100
    lines = (tmp_path / "qa_audits.jsonl").read_text().strip().splitlines()
    assert len(lines) == 2
    from codingict.router import load_qa_audits
    assert len(load_qa_audits(tmp_path / "qa_audits.jsonl")) == 2       # the router calibration can read them
