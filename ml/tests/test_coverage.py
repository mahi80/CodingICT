"""Medical necessity under coverage policies (coverage.py), with fictional procedure codes (X9xxx): no CPT is stored."""
from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from codingict import coverage, edits
from codingict.rcm import prebill

POLICIES = """policy_id,title,group,procedure,icd10,effective_from,effective_to
L99001,Fictional vitamin D testing,1,X9001,E55.9,2026-01-01,
L99001,Fictional vitamin D testing,1,X9001,N18.*,2026-01-01,
L99002,Fictional sleep study,1,X9002,G47.33,2026-01-01,2026-12-31
L99002,Fictional sleep study,2,X9003,G47.33,2026-01-01,2026-12-31
L99002,Fictional sleep study,2,X9003,R06.83,2026-01-01,2026-12-31
bad,,1,X9,E55.9,,
,,1,X9004,E55.9,,
L99003,Fictional,1,X9005,not-a-code,,
"""


@pytest.fixture
def tables(tmp_path, monkeypatch):
    rel = tmp_path / "coverage" / "2026-test"
    rel.mkdir(parents=True)
    (rel / "policies.csv").write_text(POLICIES)
    (rel / "manifest.json").write_text(json.dumps({"source": "test tables", "contractor": "none"}))
    monkeypatch.setenv("CODINGICT_REFDATA", str(tmp_path))
    coverage.clear_cache()
    yield tmp_path
    coverage.clear_cache()


def test_the_tables_are_read_and_bad_rows_left_out(tables):
    [rel] = coverage.releases()
    assert sorted(rel.by_procedure) == ["X9001", "X9002", "X9003"]
    assert rel.by_procedure["X9001"][0].covered == ("E559", "N18*")
    assert coverage.status()["releases"] == [{"release": "2026-test", "procedures": 3, "policies": 2, "source": "test tables",
                                               "contractor": "none"}]


@pytest.mark.parametrize("proc,dx,day,flagged", [
    ("X9001", ["E55.9"], "2026-06-01", False),
    ("X9001", ["N18.30"], "2026-06-01", False),          # a category prefix
    ("X9001", ["I10"], "2026-06-01", True),
    ("X9001", ["I10"], "2025-12-31", False),             # before the policy started
    ("X9002", ["I10"], "2027-01-02", False),             # after it ended
    ("X9002", ["I10"], "2026-12-31", True),
    ("X9003", ["R06.83"], "2026-06-01", False),
    ("X9999", ["I10"], "2026-06-01", False),             # no policy lists it
    ("x9001", ["e559"], "2026-06-01", False),            # case and dots do not matter
    ("X9001", ["I10", "E55.9"], "2026-06-01", False),    # one covered diagnosis among others is enough
])
def test_a_listed_procedure_needs_one_of_its_covered_diagnoses(tables, proc, dx, day, flagged):
    [rel] = coverage.releases()
    assert bool(coverage.gaps(rel, [(proc, dx)], day)) == flagged


def test_medicare_claims_get_the_edit_and_other_payers_do_not(tables):
    out = edits.evaluate(["I10"], None, payer="medicare", dos="2026-06-01", procedures=["X9001"])
    hits = [f for f in out["findings"] if f["edit"] == "C01"]
    assert len(hits) == 1 and hits[0]["severity"] == "review" and "L99001" in hits[0]["message"] and "ABN" in hits[0]["message"]
    assert "coverage-2026-test" in [p["id"] for p in out["packs"]]
    assert not [f for f in edits.evaluate(["E55.9"], None, payer="medicare", dos="2026-06-01", procedures=["X9001"])["findings"] if f["edit"] == "C01"]
    assert not [f for f in edits.evaluate(["I10"], None, payer="none", dos="2026-06-01", procedures=["X9001"])["findings"] if f["edit"] == "C01"]


def _claim(payer="Medicare Part B", lines=None, dx=None):
    return {"payer": {"name": payer, "id": "00000"}, "service_date": "2026-06-01", "diagnoses": dx or ["I10", "E55.9"],
            "lines": lines if lines is not None else [{"code": "X9001", "pointers": [1], "modifiers": []}],
            "eligibility": {"status": "active", "on": "2026-06-01"}, "state": "ready", "issues": []}


def test_the_pre_bill_check_reads_the_diagnoses_the_line_points_at(tables):
    found = [f for f in prebill.check(_claim())["look"] if f["id"] == "not_covered_dx"]
    assert len(found) == 1 and found[0]["refs"]["line"] == 1 and found[0]["refs"]["policy"] == "L99001"
    assert "Never add a diagnosis the note does not support" in found[0]["do"]
    ok = _claim(lines=[{"code": "X9001", "pointers": [2], "modifiers": []}])
    assert not [f for f in prebill.check(ok)["look"] if f["id"] == "not_covered_dx"]
    abn = _claim(lines=[{"code": "X9001", "pointers": [1], "modifiers": ["ga"]}])
    assert not [f for f in prebill.check(abn)["look"] if f["id"] == "not_covered_dx"]
    assert not any("medical necessity" in x for x in prebill.check(_claim())["not_checked"])


def test_the_pre_bill_check_says_why_it_did_not_look(tables, monkeypatch):
    other = prebill.check(_claim(payer="Demo Payer A"))
    assert not [f for f in other["look"] if f["id"] == "not_covered_dx"]
    assert any("payer is not Medicare" in x for x in other["not_checked"])
    monkeypatch.setenv("CODINGICT_COVERAGE_PAYERS", "all")
    assert [f for f in prebill.check(_claim(payer="Demo Payer A"))["look"] if f["id"] == "not_covered_dx"]


def test_with_no_tables_nothing_is_claimed(tmp_path, monkeypatch):
    monkeypatch.setenv("CODINGICT_REFDATA", str(tmp_path))
    coverage.clear_cache()
    out = prebill.check(_claim())
    assert not [f for f in out["look"] if f["id"] == "not_covered_dx"]
    assert any("no LCD or NCD tables are loaded" in x for x in out["not_checked"])
    assert coverage.packs() == []


def test_the_cms_article_tables_convert_to_the_simple_form(tmp_path):
    src = tmp_path / "mcd"
    src.mkdir()
    (src / "article.csv").write_text("article_id,article_version,title,article_eff_date,date_retired\n"
                                     "57001,3,Fictional infusion article,2026-02-01,\n")
    (src / "article_x_hcpc_code.csv").write_text("article_id,article_version,hcpc_code_id,hcpc_code_group,long_description\n"
                                                 "57001,3,X9101,1,fictional\n57001,3,X9102,2,fictional\n")
    (src / "article_x_icd10_covered.csv").write_text("article_id,article_version,icd10_code_id,icd10_covered_group,description\n"
                                                     "57001,3,D50.0,1,iron deficiency\n57001,3,K90.0,2,celiac\n")
    script = Path(__file__).resolve().parents[2] / "scripts" / "import_mcd_articles.py"
    r = subprocess.run([sys.executable, str(script), str(src), "2026-02", "--out", str(tmp_path / "coverage")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = list(csv.DictReader(io.StringIO((tmp_path / "coverage" / "2026-02" / "policies.csv").read_text())))
    assert {(x["procedure"], x["icd10"], x["group"]) for x in rows} == {("X9101", "D50.0", "1"), ("X9102", "K90.0", "2")}
    assert rows[0]["policy_id"] == "A57001" and rows[0]["effective_from"] == "2026-02-01"
    assert json.loads((tmp_path / "coverage" / "2026-02" / "manifest.json").read_text())["source"].startswith("CMS")
