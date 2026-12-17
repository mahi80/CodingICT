"""NCCI PTP/MUE edit packs from a tiny synthetic fixture (no licensed tables are committed)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from codingict import api, ncci
from codingict.edits import PACKS, catalog, evaluate

PTP = (
    "CPT only copyright 2025 American Medical Association.  All rights reserved.\t\t\t\t\t\t\n"
    "Column1/Column2 Edits\t\t\t\t\t\t\n"
    "Column 1\tColumn 2\t*=in existence\tEffective\tDeletion\tModifier\tPTP Edit Rationale\n"
    "\t\tprior to 1996\tDate\tDate\t0=not allowed\t\n"
    "\t\t\t\t\t1=allowed\t\n"
    "\t\t\t\t\t9=not applicable\t\n"
    "00100\t99214\t\t20251001\t*\t0\tStandard preparation/monitoring services\n"
    "90471\t99213\t\t20251001\t*\t1\tCPT Manual or CMS manual coding instruction\n"
    "00100\t99215\t\t20261115\t*\t0\tEffective part-way through the quarter\n"
    "12345\t99213\t\t20240101\t20260930\t0\tDeleted before the quarter\n"
    "22222\t99213\t\t20251001\t*\t9\tNot applicable modifier indicator\n"
)

MUE = (
    '"Current Procedural Terminology (CPT) codes, descriptions and other data only are copyright 2026 AMA.\n'
    '"Fee schedules, relative value units, conversion factors and/or related components are not assigned by the AMA.\n'
    '"HCPCS/\n'
    'CPT Code",Practitioner Services MUE Values,MUE Adjudication Indicator,MUE Rationale\n'
    '99213,2,3 Date of Service Edit: Clinical,Clinical: Data\n'
    '99215,1,3 Date of Service Edit: Clinical,Clinical: Data\n'
    '90472,8,3 Date of Service Edit: Clinical,Clinical: Society Comment\n'
    '0001U,1,2 Date of Service Edit: Policy,Code Descriptor / CPT Instruction\n'
)


@pytest.fixture()
def ncci_root(tmp_path, monkeypatch):
    d = tmp_path / "ncci" / "2026Q4"
    (d / "ptp").mkdir(parents=True)
    (d / "mue").mkdir(parents=True)
    (d / "ptp" / "fixture-ptp.txt").write_text(PTP)
    (d / "mue" / "fixture-mue.csv").write_text(MUE)
    monkeypatch.setattr(ncci, "ROOT", tmp_path / "ncci")
    ncci.clear_cache()
    yield tmp_path / "ncci"
    ncci.clear_cache()


def _ncci_findings(r):
    return [f for f in r["findings"] if f["pack"].startswith("ncci-")]


def test_quarter_bounds():
    assert ncci.quarter_bounds("2026Q4") == ("2026-10-01", "2026-12-31")
    assert ncci.quarter_bounds("2027Q1") == ("2027-01-01", "2027-03-31")
    assert ncci.quarter_bounds("2027Q2") == ("2027-04-01", "2027-06-30")
    with pytest.raises(ValueError):
        ncci.quarter_bounds("2026Q5")


def test_pack_is_versioned_by_quarter_and_parses_tables(ncci_root):
    packs = ncci.packs()
    assert len(packs) == 1
    p = packs[0]
    assert p.id == "ncci-2026Q4" and p.version == "2026Q4"
    assert [e.id for e in p.edits] == ["N01", "N02", "N03"]
    assert {(e.effective_from, e.effective_to) for e in p.edits} == {("2026-10-01", "2026-12-31")}
    assert all(e.active(dt.date(2026, 11, 1)) for e in p.edits)
    st = ncci.status()
    assert st == {"quarters": [{"quarter": "2026Q4", "effective_from": "2026-10-01",
                                "effective_to": "2026-12-31", "ptp_files": 1, "mue_files": 1}]}


def test_ptp_pairs_run_for_medicare_inside_the_quarter(ncci_root):
    bundled = evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10", procedures=["90471"])
    hits = _ncci_findings(bundled)
    assert [f["edit"] for f in hits] == ["N02"] and hits[0]["severity"] == "review"
    assert "99213 is bundled with 90471" in hits[0]["message"] and bundled["clean"]

    denied = evaluate(["J06.9"], "99214", payer="medicare", dos="2026-11-10", procedures=["00100"])
    hits = _ncci_findings(denied)
    assert [f["edit"] for f in hits] == ["N01"] and hits[0]["severity"] == "deny" and not denied["clean"]

    # Pair effective 2026-11-15 is not flagged on 2026-11-10, only afterwards.
    assert not _ncci_findings(evaluate(["J06.9"], "99215", payer="medicare", dos="2026-11-10",
                                       procedures=["00100"]))
    assert _ncci_findings(evaluate(["J06.9"], "99215", payer="medicare", dos="2026-11-20",
                                   procedures=["00100"]))

    # Deleted rows, indicator-9 rows and one-code claims do not fire.
    assert not _ncci_findings(evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10",
                                       procedures=["12345"]))
    assert not _ncci_findings(evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10",
                                       procedures=["22222"]))
    assert not _ncci_findings(evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10"))


def test_mue_units_over_limit_deny(ncci_root):
    ok = evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10", units={"99213": 2})
    assert not _ncci_findings(ok)
    over = evaluate(["J06.9"], "99213", payer="medicare", dos="2026-11-10", units={"99213": 3})
    hits = _ncci_findings(over)
    assert [f["edit"] for f in hits] == ["N03"] and hits[0]["severity"] == "deny" and not over["clean"]
    assert "limit is 2" in hits[0]["message"] and "99213" in hits[0]["message"]
    # Units default to one per occurrence, so a repeated procedure line counts twice.
    twice = evaluate(["J06.9"], None, payer="medicare", dos="2026-11-10", procedures=["90472"] * 9)
    assert [f["edit"] for f in _ncci_findings(twice)] == ["N03"]


def test_ncci_pack_expires_with_its_quarter_and_is_medicare_only(ncci_root):
    after = evaluate(["J06.9"], "99214", payer="medicare", dos="2027-01-05", procedures=["00100"])
    assert not _ncci_findings(after) and {"N01", "N02", "N03"} <= set(after["not_in_force"])
    assert [p["version"] for p in after["packs"]] == [PACKS["core"].version, "2026Q4"]
    assert not _ncci_findings(evaluate(["J06.9"], "99214", payer="none", dos="2026-11-10",
                                       procedures=["00100"]))
    assert not _ncci_findings(evaluate(["J06.9"], "99214", payer="demo-payer-a", dos="2027-02-10",
                                       procedures=["00100"]))
    cat = catalog()
    assert cat["payers"]["medicare"] == ["core", "ncci-2026Q4"]
    assert "ncci-2026Q4" not in cat["payers"]["demo-payer-a"]
    assert any(p["id"] == "ncci-2026Q4" and p["version"] == "2026Q4" for p in cat["packs"])


def test_real_rule_replaced_the_demo_immunization_rule(ncci_root):
    # Demo Payer A's fictional A02 (immunization-only visit with E/M) is gone; the real NCCI PTP
    # pairs 90471-90474 x office E/M now carry that scenario for Medicare.
    assert [e.id for e in PACKS["demo-payer-a"].edits] == ["A01"]
    hit = evaluate(["Z23"], "99213", payer="medicare", dos="2026-11-10", procedures=["90471"])
    assert [f["edit"] for f in _ncci_findings(hit)] == ["N02"]


def test_no_ncci_data_leaves_edits_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(ncci, "ROOT", tmp_path / "missing")
    ncci.clear_cache()
    assert ncci.packs() == [] and ncci.status() == {"quarters": []}
    r = evaluate(["J06.9"], "99214", payer="medicare", dos="2026-11-10", procedures=["00100"])
    assert [p["id"] for p in r["packs"]] == ["core"] and not _ncci_findings(r)
    assert catalog()["payers"]["medicare"] == ["core"]
    ncci.clear_cache()


def test_edits_check_api_accepts_procedures_and_units(ncci_root):
    client = TestClient(api.app)
    body = {"codes": ["J06.9"], "em": "99213", "payer": "medicare", "date_of_service": "2026-11-10",
            "procedures": ["90471"], "units": {"99213": 3}}
    r = client.post("/edits/check", json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    assert {f["edit"] for f in _ncci_findings(data)} == {"N02", "N03"}
    assert client.post("/edits/check", json={**body, "payer": "no-such-payer"}).status_code == 409
