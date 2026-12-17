from codingict import kgraph
from codingict.advisor import advise

CODES = {"E11": {"code": "E11", "title": "Type 2 diabetes mellitus", "billable": False},
         "E11.2": {"code": "E11.2", "title": "T2DM with kidney complications", "billable": False},
         "E11.21": {"code": "E11.21", "title": "T2DM with diabetic nephropathy", "billable": True},
         "E10.9": {"code": "E10.9", "title": "Type 1 diabetes without complications", "billable": True},
         "I10": {"code": "I10", "title": "Essential hypertension", "billable": True}}

XML = """<ICD10CM.tabular><chapter><section><diag><name>E11</name><desc>T2DM</desc>
<excludes1><note>type 1 diabetes mellitus (E10.-)</note></excludes1></diag></section></chapter></ICD10CM.tabular>"""


def test_tree_hierarchy_and_specificity():
    g = kgraph.build_icd_graph(CODES)
    assert kgraph.parent_of("E11.21") == "E11.2" and kgraph.parent_of("E11.2") == "E11"
    assert [k["code"] for k in kgraph.specific_children(g, "E11")] == ["E11.21"]
    n = kgraph.neighbourhood(g, "E11.21")
    assert "ch:4" in n["path"] and "E11" in n["path"]
    assert kgraph.chapter_of("I10")[1] == "Circulatory system"


def test_excludes1_and_reconcile():
    notes = kgraph.parse_tabular(XML)
    g = kgraph.build_icd_graph(CODES, notes)
    assert kgraph.conflicts(g, ["E11", "E10.9"])[0]["b"] == "E10.9"
    rep = kgraph.reconcile(g, CODES)
    assert rep["ok"] and rep["source_rows"] == 5 and rep["orphans"] == []


def test_evidence_graph_and_advice_use_the_tree(monkeypatch):
    g = kgraph.build_icd_graph(CODES, kgraph.parse_tabular(XML))
    monkeypatch.setattr(kgraph, "icd_graph", lambda: g)
    monkeypatch.setattr("codingict.refdata.icd10cm", lambda: ("t", CODES))
    view = {"encounter_id": "e1", "status": "pending_review", "pending": {"proposed_codes": ["E11"], "proposed_em": None},
            "result": {"codes": [{"code": "E11", "title": "T2DM", "confidence": 0.9,
                                  "evidence": [{"start": 0, "end": 8, "text": "diabetes", "weight": 1.0}]}],
                       "candidates": [], "assertions": [{"code": "E11", "status": "affirmed"}]}}
    eg = kgraph.evidence_graph(view)
    assert {"from": "span:0-8", "to": "E11", "rel": "SUPPORTS", "weight": 1.0} in eg["edges"]
    titles = [r["title"] for r in advise(view, codes=["E11", "E10.9"])["recommendations"]]
    assert "E11 and E10.9 cannot be reported together" in titles
    assert any("has more specific codes" in t for t in titles)


def test_excludes1_from_the_real_cms_tabular_file():
    import pytest
    from codingict import refdata
    year, _ = refdata.icd10cm()
    if not year or not list((refdata.ROOT / "icd10cm" / year).glob("*tabular*.xml")):
        pytest.skip("CMS tabular XML not loaded")
    g = kgraph.icd_graph()
    pair = lambda *c: bool(kgraph.conflicts(g, list(c)))  # noqa: E731
    assert pair("E11.9", "E10.9") and pair("E11.22", "E13.9")   # note sits on the E11 category, applies to children
    assert not pair("E11.9", "I10")
