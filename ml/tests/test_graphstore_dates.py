"""Item 47: date-of-service code sets, dated Excludes1/NCCI edges and combination codes."""
from __future__ import annotations

import pytest

from codingict import codeset, ncci
from codingict.graphstore import NeptuneStore, NetworkXStore, reference
from codingict.graphstore.schema import SchemaError, active_on

from test_graphstore_package import MemoryCypher


@pytest.fixture(params=["networkx", "neptune"])
def store(request):
    return NetworkXStore() if request.param == "networkx" else NeptuneStore(MemoryCypher())


def test_schema_accepts_valid_from_to_and_filters_inclusively():
    assert active_on({"valid_from": "2027-04-01", "valid_to": "2027-09-30"}, "2027-04-01")
    assert active_on({"valid_from": "2027-04-01", "valid_to": "2027-09-30"}, "2027-09-30")
    assert not active_on({"valid_from": "2027-04-01", "valid_to": "2027-09-30"}, "2027-03-31")
    assert not active_on({"valid_from": "2027-04-01", "valid_to": "2027-09-30"}, "2027-10-01")


def test_invalid_dates_are_rejected(store):
    with pytest.raises(SchemaError, match="ISO date"):
        store.upsert([{"id": "X", "type": "code", "valid_from": "next-year"}], [])
    with pytest.raises(SchemaError, match="after"):
        store.upsert([{"id": "X", "type": "code", "valid_from": "2027-01-01", "valid_to": "2026-01-01"}], [])
    store.upsert([{"id": "A", "type": "code"}, {"id": "B", "type": "code"}], [])
    with pytest.raises(SchemaError, match="after"):
        store.upsert([], [{"source": "A", "target": "B", "rel": "EXCLUDES1",
                           "valid_from": "2027-02-01", "valid_to": "2027-01-01"}])


def test_code_versions_and_edges_follow_the_date_of_service(store):
    store.upsert(
        [
            {"id": "E11.22", "type": "code", "edition": "FY2026", "title": "FY2026 text",
             "valid_from": "2025-10-01", "valid_to": "2026-09-30"},
            {"id": "E11.22", "type": "code", "edition": "FY2027", "title": "FY2027 text",
             "valid_from": "2026-10-01", "valid_to": "2027-09-30"},
            {"id": "E10.9", "type": "code", "title": "Type 1 diabetes"},
            {"id": "N18.9", "type": "code", "title": "CKD unspecified"},
            {"id": "A", "type": "code"}, {"id": "B", "type": "code"},
        ],
        [
            {"source": "E11.22", "target": "E10.9", "rel": "EXCLUDES1", "edition": "FY2026",
             "valid_from": "2025-10-01", "valid_to": "2026-09-30"},
            {"source": "E11.22", "target": "E10.9", "rel": "EXCLUDES1", "edition": "FY2027",
             "valid_from": "2026-10-01", "valid_to": "2027-09-30"},
            {"source": "E11.22", "target": "N18.9", "rel": "NCCI_PTP",
             "valid_from": "2027-04-01", "valid_to": "2027-09-30"},
            {"source": "A", "target": "B", "rel": "NCCI", "valid_from": "2026-01-01",
             "valid_to": "2026-03-31"},
        ],
    )
    old = store.neighbors("E11.22", rel="EXCLUDES1", as_of="2026-03-01")
    assert len(old) == 1 and old[0]["id"] == "E10.9"
    assert old[0]["edge"]["edition"] == "FY2026" and old[0]["edge"]["valid_from"] == "2025-10-01"
    new = store.neighbors("E11.22", rel="EXCLUDES1", as_of="2027-01-15")
    assert len(new) == 1 and new[0]["edge"]["edition"] == "FY2027"
    assert store.neighbors("E11.22", as_of="2025-01-01") == []
    assert {n["id"] for n in store.neighbors("E11.22", rel="NCCI_PTP", as_of="2027-03-31")} == set()
    assert {n["id"] for n in store.neighbors("E11.22", rel="NCCI_PTP", as_of="2027-04-01")} == {"N18.9"}
    assert store.path("A", "B", as_of="2026-02-01") == ["A", "B"]
    assert store.path("A", "B", as_of="2026-04-01") == []


def test_reference_loader_builds_dated_code_nodes_excludes1_and_combination_edges(store):
    codes_2026 = codeset._load(2026)
    subset = {k: codes_2026[k] for k in ("E11", "E11.9", "E11.22", "E10", "E10.9", "N18.9")}
    notes = {"E11": {"EXCLUDES1": ["type 1 diabetes mellitus (E10.-)"]}}
    nodes = reference.codeset_nodes(2026, subset)
    edges = reference.coding_edges(2026, subset, notes)
    combo = next(n for n in nodes if n["id"] == "E11.22")
    assert combo["combination"] is True and combo["combination_of"] == ["E11.9", "N18.9"]
    assert combo["valid_from"] == "2025-10-01" and combo["valid_to"] == "2026-09-30"
    ex = next(e for e in edges if e["rel"] == "EXCLUDES1" and e["target"] == "E10.9")
    assert ex["source"] == "E11" and ex["target"] == "E10.9"
    assert ex["valid_from"] == "2025-10-01" and ex["valid_to"] == "2026-09-30"
    assert any(e["rel"] == "COMBINATION_OF" and e["source"] == "E11.22" and e["target"] == "N18.9" for e in edges)
    store.upsert(nodes, edges)
    at_2026 = {n["id"] for n in store.neighbors("E11", rel="EXCLUDES1", as_of="2026-03-01")}
    assert "E10.9" in at_2026
    assert store.neighbors("E11.22", rel="COMBINATION_OF", as_of="2026-03-01")
    assert store.neighbors("E11.22", rel="COMBINATION_OF", as_of="2027-01-15") == []


def test_real_fy2026_excludes_note_gives_e11a_to_e10_9_pair():
    codes = codeset._load(2026)
    subset = {k: codes[k] for k in ("E08", "E08.9", "E09", "E09.9", "E10", "E10.9", "E11", "E11.9", "E11.22",
                                    "E13", "E13.9", "O24.4", "O24.41", "P70.2")}
    edges = reference.excludes1_edges(2026, subset, reference._notes(2026))
    targets = {e["target"] for e in edges if e["source"] == "E11"}
    assert {"E08.9", "E09.9", "E10.9", "E13.9", "P70.2"} <= targets
    assert all(e["valid_from"] == "2025-10-01" and e["valid_to"] == "2026-09-30" for e in edges)


PTP = (
    "Column 1\tColumn 2\t*\tEffective\tDeletion\tModifier\tRationale\n"
    "00100\t99214\t\t20251001\t*\t0\tStandard preparation\n"
    "90471\t99213\t\t20251001\t*\t1\tCMS coding instruction\n"
    "00100\t99215\t\t20261115\t*\t0\tEffective mid-quarter\n"
    "12345\t99213\t\t20240101\t20260930\t0\tDeleted before quarter\n"
)
MUE = (
    '"CPT notice",,,,\n'
    '"HCPCS/\nCPT Code",Practitioner Services MUE Values,MUE Adjudication Indicator,MUE Rationale\n'
    '99213,2,3 Date of Service Edit: Clinical,Clinical: Data\n'
)


def test_ncci_edges_carry_row_validity_and_work_with_both_adapters(tmp_path, store):
    d = tmp_path / "ncci" / "2026Q4"
    (d / "ptp").mkdir(parents=True)
    (d / "mue").mkdir(parents=True)
    (d / "ptp" / "fixture.txt").write_text(PTP)
    (d / "mue" / "fixture.csv").write_text(MUE)
    ncci.clear_cache()
    try:
        nodes, edges = reference.ncci_nodes_edges(tmp_path / "ncci")
        ptp = {(e["source"], e["target"]): e for e in edges if e["rel"] == "NCCI_PTP"}
        assert ptp[("00100", "99215")]["valid_from"] == "2026-11-15"
        assert ptp[("00100", "99215")]["valid_to"] == "2026-12-31"
        assert ptp[("00100", "99214")]["valid_from"] == "2026-10-01"
        assert ptp[("90471", "99213")]["modifier_indicator"] == "1"
        assert ("12345", "99213") not in ptp
        assert any(e["rel"] == "NCCI_MUE" and e["source"] == "99213" for e in edges)
        store.upsert(nodes, edges)
        before = {n["id"] for n in store.neighbors("00100", rel="NCCI_PTP", as_of="2026-11-10")}
        after = {n["id"] for n in store.neighbors("00100", rel="NCCI_PTP", as_of="2026-11-20")}
        assert before == {"99214"} and after == {"99214", "99215"}
        assert store.neighbors("00100", rel="NCCI_PTP", as_of="2027-01-05") == []
        mue = store.neighbors("99213", rel="NCCI_MUE", as_of="2026-11-20")
        assert len(mue) == 1 and mue[0]["max_units"] == 2
    finally:
        ncci.clear_cache()
