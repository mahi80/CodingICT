import json
from types import SimpleNamespace

import pytest

from codingict.policies import (india, markets, rule_pack_for_id, rule_pack_for_market, rule_pack_for_tenant,
                                tenant_market, who_icd10)


@pytest.fixture(autouse=True)
def _clear_caches(monkeypatch):
    for key in ("CODINGICT_WHO_ICD10", "CODINGICT_INDIA_RATES", "CODINGICT_MARKET", "CODINGICT_TENANT_MARKET"):
        monkeypatch.delenv(key, raising=False)
    who_icd10.clear_cache()
    india.clear_cache()
    yield
    who_icd10.clear_cache()
    india.clear_cache()


def test_WHO1_bundled_starter_is_loaded_and_clearly_not_official():
    st = who_icd10.status()
    assert st["code_set"] == "WHO ICD-10" and st["market"] == "IN"
    assert st["subset"] is True and st["source_kind"] == "starter"
    assert "not the complete official WHO" in st["note"]
    assert st["codes"] >= 20
    assert who_icd10.lookup("i10")["title"] == "Essential (primary) hypertension"
    assert who_icd10.normalize_code("e119") == "E11.9"
    assert who_icd10.is_valid("E119") and who_icd10.is_valid(" i10 ")
    assert not who_icd10.is_valid("not-a-code")
    assert who_icd10.search("hypertension")[0]["code"] == "I10"
    assert who_icd10.validate_code("I10")["valid"] is True
    assert who_icd10.validate_code("ZZZ")["valid"] is False
    assert "format" in who_icd10.validate_code("ZZZ")["reason"]


def test_WHO2_user_supplied_file_overrides_starter_and_marks_not_subset(tmp_path, monkeypatch):
    p = tmp_path / "who.csv"
    p.write_text("code,title,billable,chapter\nI10,Hypertension,true,IX\nZ99.9,Header only,false,XXI\n", encoding="utf-8")
    monkeypatch.setenv("CODINGICT_WHO_ICD10", str(p))
    st = who_icd10.status()
    assert st["subset"] is False and st["source_kind"] == "official_file" and st["codes"] == 2
    assert st["billable"] == 1
    assert who_icd10.validate_code("Z99.9")["valid"] is False
    assert "not billable" in who_icd10.validate_code("Z99.9")["reason"]
    bad = who_icd10.validate_code("X99.9")
    assert bad["valid"] is False and bad["subset"] is False and "not in WHO ICD-10" in bad["reason"]


def test_WHO3_json_mapping_format_and_missing_file(tmp_path):
    p = tmp_path / "who_icd10.json"
    p.write_text(json.dumps({"codes": {"I10": "Hypertension", "E11.9": {"title": "Type 2 diabetes", "billable": True}}}),
                 encoding="utf-8")
    loaded = who_icd10.load_who_icd10(p)
    assert set(loaded) == {"I10", "E11.9"}
    assert loaded["I10"]["title"] == "Hypertension"
    with pytest.raises(FileNotFoundError):
        who_icd10.load_who_icd10(tmp_path / "missing.csv")


def test_IN1_package_tables_are_labelled_illustrative_and_lookup_works():
    st = india.status()
    assert st["market"] == "IN" and st["rule_pack"]["id"] == "india"
    assert st["code_system"]["subset"] is True
    for prog in ("pmjay", "cghs"):
        assert st["programs"][prog]["official"] is False
        assert st["programs"][prog]["source_kind"] == "illustrative_starter"
        assert "illustrative" in st["programs"][prog]["note"].lower()
    row = india.package_rate("PM-JAY", "PMJAY-DEMO-002")
    assert row["rate_inr"] == 2500.0 and row["official"] is False and row["program"] == "pmjay"
    assert india.normalize_program("Ayushman Bharat PM-JAY") == "pmjay"
    assert india.normalize_program("Central Government Health Scheme") == "cghs"
    assert len(india.find_package("cghs", "dialysis")) == 1
    assert india.find_package("cghs", "no-such-package") == []
    with pytest.raises(ValueError):
        india.normalize_program("nhs")


def test_IN2_official_rate_file_override(tmp_path, monkeypatch):
    d = tmp_path / "rates"
    d.mkdir()
    (d / "pmjay_packages.csv").write_text(
        "package_code,package_name,category,rate_inr,version,source,official\n"
        "OFF-001,Official test package,medical,1234.5,2026.0,NHA test,true\n", encoding="utf-8")
    monkeypatch.setenv("CODINGICT_INDIA_RATES", str(d))
    st = india.status()["programs"]["pmjay"]
    assert st["official"] is True and st["source_kind"] == "official_file"
    row = india.package_rate("pmjay", "off-001")
    assert row["rate_inr"] == 1234.5 and row["official"] is True
    # CGHS still falls back to its bundled illustrative table.
    assert india.status()["programs"]["cghs"]["official"] is False


def test_IN3_evaluate_validates_who_codes_and_flags_malformed_and_unknown():
    ok = india.evaluate(["I10", "e119"])
    assert ok["clean"] is True and ok["findings"] == []
    assert [c["code"] for c in ok["codes"]] == ["I10", "E11.9"]
    assert ok["codes"][1]["title"] == "Type 2 diabetes mellitus without complications"

    missing = india.evaluate([])
    assert missing["clean"] is False
    assert missing["findings"][0]["rule"] == "IN01" and missing["findings"][0]["severity"] == "deny"

    bad = india.evaluate(["I10", "bad code"])
    assert bad["clean"] is False
    assert {f["rule"] for f in bad["findings"]} == {"IN01"}
    assert bad["findings"][0]["edit"] == "IN01" and bad["findings"][0]["pack"] == "india"

    # A well-formed code outside the starter subset is sent to review while the subset is loaded.
    outside = india.evaluate(["X99.9"])
    assert outside["clean"] is True
    f = outside["findings"][0]
    assert f["rule"] == "IN02" and f["severity"] == "review" and "starter subset" in f["message"]
    assert outside["who_icd10"]["subset"] is True


def test_IN4_unknown_code_is_denied_when_a_user_supplied_who_file_is_loaded(tmp_path, monkeypatch):
    p = tmp_path / "who.csv"
    p.write_text("code,title,billable\nI10,Hypertension,true\nZ99.9,Header,false\n", encoding="utf-8")
    monkeypatch.setenv("CODINGICT_WHO_ICD10", str(p))
    res = india.evaluate(["X99.9"])
    assert res["clean"] is False
    assert res["findings"][0]["severity"] == "deny" and "not in the loaded WHO ICD-10" in res["findings"][0]["message"]
    header = india.evaluate(["Z99.9"])
    assert header["clean"] is False
    assert header["findings"][0]["rule"] == "IN03" and header["findings"][0]["severity"] == "deny"


def test_IN5_package_lookup_rate_comparison_and_units():
    res = india.evaluate(["I10"], procedures=["PMJAY-DEMO-002"], program="pm-jay", billed_amount=3000)
    assert res["program"] == "pmjay" and res["clean"] is True
    assert len(res["packages"]) == 1 and res["packages"][0]["rate_inr"] == 2500.0
    est = res["package_estimate"]
    assert est["package_total"] == 2500.0 and est["within_package_rate"] is False
    assert est["official"] is False and est["rates_are_illustrative"] is True and est["estimate"] is True
    f = [x for x in res["findings"] if x["rule"] == "IN05"][0]
    assert f["severity"] == "review" and "illustrative" in f["message"] and "exceeds" in f["message"]

    within = india.evaluate(["I10"], procedures=["PMJAY-DEMO-002"], program="pmjay", billed_amount=2000)
    assert within["package_estimate"]["within_package_rate"] is True
    assert not [x for x in within["findings"] if x["rule"] == "IN05"]

    twice = india.evaluate(["I10"], procedures=[{"code": "cghs-demo-002", "units": 2}], program="cghs",
                           billed_amount=5000)
    assert twice["packages"][0]["line_rate"] == 3600.0
    assert twice["package_estimate"]["within_package_rate"] is False

    unknown = india.evaluate(["I10"], procedures=["NOPE"], program="cghs", billed_amount=100)
    assert unknown["clean"] is True
    assert unknown["package_estimate"]["package_total"] is None
    assert [x for x in unknown["findings"] if x["rule"] == "IN04"][0]["severity"] == "review"

    no_prog = india.evaluate(["I10"], procedures=["PMJAY-DEMO-001"])
    assert no_prog["package_estimate"] is None
    assert [x for x in no_prog["findings"] if x["rule"] == "IN04"][0]["message"].find("without an India program") > 0

    with pytest.raises(ValueError):
        india.evaluate(["I10"], procedures=["PMJAY-DEMO-001"], program="nhs")
    with pytest.raises(ValueError):
        india.evaluate(["I10"], procedures=["PMJAY-DEMO-001"], program="pmjay", billed_amount=-1)


def test_M1_tenant_market_precedence_and_settings_sources(tmp_path, monkeypatch):
    assert tenant_market() == "US"
    assert tenant_market(market="in") == "IN"
    assert tenant_market(market="India") == "IN"
    assert tenant_market(market="USA") == "US"
    with pytest.raises(ValueError):
        tenant_market(market="EU")

    assert tenant_market(tenant={"tenant_id": "acme", "market": "IN"}) == "IN"
    assert tenant_market(tenant={"tenant": "acme", "settings": {"market": "in"}}) == "IN"

    settings = tmp_path / "tenants" / "acme" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"market": "IN"}), encoding="utf-8")
    assert tenant_market(tenant="acme", root=tmp_path) == "IN"
    # Tenant setting beats the global environment override; explicit market beats both.
    monkeypatch.setenv("CODINGICT_MARKET", "US")
    assert tenant_market(tenant="acme", root=tmp_path) == "IN"
    assert tenant_market(market="US", tenant="acme", root=tmp_path) == "US"
    # Tenant without a setting falls back to env, then default.
    assert tenant_market(tenant="other", root=tmp_path) == "US"
    monkeypatch.setenv("CODINGICT_MARKET", "IN")
    assert tenant_market(tenant="other", root=tmp_path) == "IN"
    assert tenant_market(tenant="../evil", root=tmp_path) == "IN"


def test_M2_rule_pack_for_market_selects_india_and_us_packs():
    ind = rule_pack_for_market("IN")
    assert isinstance(ind, markets.RulePack)
    assert ind.market == "IN" and ind.currency == "INR" and ind.code_system == "WHO ICD-10"
    assert ind.code_set_id == "who-icd10" and ind.rule_pack["id"] == "india"
    assert ind.programs == ("cghs", "pmjay")
    assert ind.time_limits["preauth"] == 3600 and ind.time_limits["discharge"] == 10800
    assert "NHCX" in ind.claim_format
    meta = ind.to_dict()
    assert meta["market"] == "IN" and meta["rule_pack"]["version"] == "india-rule-pack-1"
    assert meta["disclaimer"] == india.DISCLAIMER
    assert ind.status()["programs"]["pmjay"]["official"] is False
    assert ind.package_rate("pmjay", "PMJAY-DEMO-001")["rate_inr"] == 12000.0
    assert ind.validate_codes("i10")[0]["valid"] is True
    res = ind.evaluate(["I10"], procedures=["PMJAY-DEMO-001"], program="pmjay")
    assert res["market"] == "IN" and res["packages"][0]["package_code"] == "PMJAY-DEMO-001"

    us = rule_pack_for_market("us")
    assert us.market == "US" and us.currency == "USD" and us.code_system == "ICD-10-CM"
    assert us.code_set_id == "icd10cm" and us.time_limits == {} and us.programs == ()
    assert us.rule_pack["id"] == "us" and "CPT" in us.procedure_codes
    assert us.to_dict()["market"] == "US"
    with pytest.raises(ValueError):
        us.package_rate("pmjay", "x")
    us_res = us.evaluate(["I10"], em=None)
    assert us_res["market"] == "US" and us_res["code_system"] == "ICD-10-CM" and "clean" in us_res
    with pytest.raises(ValueError):
        rule_pack_for_market("EU")


def test_M3_tenant_market_from_market_py_and_profile_rule_pack_ids(tmp_path, monkeypatch):
    from codingict import market

    assert rule_pack_for_id("in-default").market == "IN"
    assert rule_pack_for_id("us-default").market == "US"
    assert rule_pack_for_market("in-default").market == "IN"
    assert rule_pack_for_market("us-default").market == "US"

    market.set_market(tmp_path, "IN", "admin@x.test")
    assert tenant_market(root=tmp_path) == "IN"
    assert tenant_market(tenant=SimpleNamespace(root=tmp_path)) == "IN"
    assert rule_pack_for_tenant(root=tmp_path).market == "IN"
    market.set_market(tmp_path, "US", "admin@x.test")
    assert rule_pack_for_tenant(root=tmp_path).market == "US"
    # Explicit ALL means no market chosen: fall back to env, then the US default.
    market.set_market(tmp_path, "ALL", "admin@x.test")
    assert tenant_market(root=tmp_path) == "US"
    monkeypatch.setenv("CODINGICT_MARKET", "IN")
    assert tenant_market(root=tmp_path) == "IN"
    # The workspace market.json still beats the env override when it names a market.
    market.set_market(tmp_path, "US", "admin@x.test")
    assert tenant_market(root=tmp_path) == "US"
