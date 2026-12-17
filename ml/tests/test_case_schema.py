"""Canonical case schema: required context, typed links across all six surfaces and JSON schema output."""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import ValidationError

from codingict.case_schema import CASE_SURFACES, CanonicalCase, CareSetting, CaseLink, CaseLinks, OrganisationRef


def _case(**over):
    data = {
        "case_id": "case-abc123",
        "tenant": "tenant-a",
        "market": "IN",
        "payer": "Demo Insurer",
        "product": "Group Mediclaim",
        "service_date": "2027-02-03",
        "setting": "inpatient",
        "organisation": {"id": "hospital-demo", "kind": "hospital", "name": "Demo Hospital"},
    }
    data.update(over)
    return CanonicalCase(**data)


def test_case_carries_required_context_and_derives_country_from_market():
    c = _case()
    assert c.market == "IN" and c.country == "IN"
    assert c.service_date == dt.date(2027, 2, 3)
    assert c.setting is CareSetting.inpatient
    us = _case(market="usa")
    assert us.market == "US" and us.country == "US"
    explicit = _case(country="in", market="IN")
    assert explicit.country == "IN"
    dumped = c.model_dump(mode="json")
    assert dumped["service_date"] == "2027-02-03"
    assert dumped["organisation"] == {"id": "hospital-demo", "kind": "hospital", "name": "Demo Hospital"}


def test_case_aliases_for_owner_a_payloads():
    c = CanonicalCase(**{
        "id": "case-x1", "tenant_id": "tenant-b", "market": "US", "country": "US",
        "payer": "Demo Payer", "product": "Commercial PPO", "date_of_service": "2027-01-15",
        "setting": "outpatient", "organisation": {"id": "tpa-demo", "kind": "tpa"},
    })
    assert c.case_id == "case-x1" and c.tenant == "tenant-b" and c.service_date.isoformat() == "2027-01-15"


@pytest.mark.parametrize("field", ["case_id", "tenant", "market", "payer", "product", "service_date", "setting", "organisation"])
def test_every_required_field_is_enforced(field):
    data = _case().model_dump(mode="json")
    data.pop(field)
    with pytest.raises(ValidationError):
        CanonicalCase(**data)


def test_bad_context_is_rejected():
    with pytest.raises(ValidationError):
        _case(market="EU")
    with pytest.raises(ValidationError):
        _case(service_date="2027-02-30")
    with pytest.raises(ValidationError):
        _case(setting="telephone")
    with pytest.raises(ValidationError):
        _case(country="IND")
    with pytest.raises(ValidationError):
        _case(organisation={"id": "Bad Org Name", "kind": "hospital"})
    with pytest.raises(ValidationError):
        _case(organisation={"id": "hospital-demo", "kind": "clinic"})
    with pytest.raises(ValidationError):
        _case(extra_field="not allowed")
    with pytest.raises(ValidationError):
        _case(payer="  ")


def test_case_links_cover_all_surfaces_and_reject_unknown():
    assert CASE_SURFACES == ("intake", "encounter", "e2e", "tpa_claim", "claim_export", "outbox", "us_claim")
    c = _case()
    links = CaseLinks.from_case(c)
    ids = {
        "intake": "case-abc123", "encounter": "enc-123", "e2e": "enc-123",
        "tpa_claim": "tpa-123", "claim_export": "export-enc-123", "outbox": "msg-123", "us_claim": "us-123",
    }
    for surface, source_id in ids.items():
        links = links.bind(surface, source_id)
    assert [link.source for link in links.links()] == list(CASE_SURFACES)
    assert all(isinstance(link, CaseLink) for link in links.links())
    assert all(link.case_id == "case-abc123" and link.tenant == "tenant-a" for link in links.links())
    assert links.get("outbox") == "msg-123"
    assert links.links()[0].model_dump(mode="json")["source"] == "intake"
    assert links.links()[0].country == "IN"

    with pytest.raises(ValueError):
        links.bind("fax", "x")
    with pytest.raises(ValueError):
        links.bind("encounter", " ")
    with pytest.raises(ValidationError):
        CaseLink(case_id="case-abc", tenant="t", market="IN", organisation={"id": "h1", "kind": "hospital"},
                 source="fax", source_id="x")
    with pytest.raises(ValueError):
        CaseLinks.from_case(c, mystery="x")

    direct = c.link("encounter", "enc-999", linked_at=dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc))
    assert direct.source == "encounter" and direct.source_id == "enc-999" and direct.case_id == c.case_id


def test_json_schema_names_canonical_fields_and_organisation_kinds():
    schema = CanonicalCase.model_json_schema()
    required = set(schema["required"])
    assert {"case_id", "tenant", "market", "payer", "product", "service_date", "setting",
            "organisation"} <= required
    org = schema["$defs"]["OrganisationRef"]
    assert org["properties"]["kind"]["enum"] == ["hospital", "tpa", "insurer", "other"]
    assert CareSetting.outpatient.value == "outpatient"
    assert OrganisationRef(id="insurer-demo", kind="insurer").kind == "insurer"
