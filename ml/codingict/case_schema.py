"""Typed canonical case model shared by intake, coding, e2e, TPA, claim export and outbox.

The canonical case carries the market context (market, country, payer, product, service date,
setting, tenant and organisation) and one ``case_id`` that every downstream record can reference
through ``CaseLink`` or the ``CaseLinks`` index. ``country`` is an ISO 3166-1 alpha-2 field,
kept independent of ``market`` so a new country can be added without changing this schema.
"""
from __future__ import annotations

import datetime as dt
from enum import Enum
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from .policies.markets import normalize_market

CASE_SURFACES = ("intake", "encounter", "e2e", "tpa_claim", "claim_export", "outbox", "us_claim")
_SURFACE_ID_FIELDS = {
    "intake": "intake_case_id",
    "encounter": "encounter_id",
    "e2e": "e2e_run_id",
    "tpa_claim": "tpa_claim_id",
    "claim_export": "claim_export_id",
    "outbox": "outbox_message_id",
    "us_claim": "us_claim_id",
}
_MARKET_COUNTRY = {"US": "US", "IN": "IN"}
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$"


class CareSetting(str, Enum):
    outpatient = "outpatient"
    inpatient = "inpatient"
    emergency = "emergency"
    telehealth = "telehealth"
    home = "home"
    other = "other"


class OrganisationRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9._-]{0,79}$")
    kind: Literal["hospital", "tpa", "insurer", "other"]
    name: str | None = Field(default=None, max_length=200)


class CanonicalCase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    case_id: str = Field(validation_alias=AliasChoices("case_id", "id"),
                         min_length=3, max_length=80, pattern=_ID)
    tenant: str = Field(validation_alias=AliasChoices("tenant", "tenant_id"),
                        min_length=1, max_length=60)
    market: str = Field(min_length=2, max_length=40)
    country: str | None = Field(default=None, max_length=2)
    payer: str = Field(min_length=1, max_length=120)
    product: str = Field(min_length=1, max_length=120)
    service_date: dt.date = Field(validation_alias=AliasChoices("service_date", "date_of_service"))
    setting: CareSetting
    organisation: OrganisationRef
    patient_ref: str | None = Field(default=None, max_length=120)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("market")
    @classmethod
    def _market(cls, value: str) -> str:
        return normalize_market(value)

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        value = value.strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        return value

    @model_validator(mode="after")
    def _country_for_market(self):
        if self.country is None:
            self.country = _MARKET_COUNTRY.get(self.market, self.market)
        return self

    def link(self, source: str, source_id: str, linked_at: dt.datetime | None = None) -> "CaseLink":
        return CaseLink(case_id=self.case_id, tenant=self.tenant, market=self.market,
                        country=self.country, organisation=self.organisation, source=source,
                        source_id=source_id, linked_at=linked_at)


class CaseLink(BaseModel):
    """A typed reference from one system surface to the canonical case."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(min_length=3, max_length=80, pattern=_ID)
    tenant: str = Field(min_length=1, max_length=60)
    market: str = Field(min_length=2, max_length=40)
    country: str | None = Field(default=None, max_length=2)
    organisation: OrganisationRef
    source: Literal["intake", "encounter", "e2e", "tpa_claim", "claim_export", "outbox", "us_claim"]
    source_id: str = Field(min_length=1, max_length=120)
    linked_at: dt.datetime | None = None

    @field_validator("market")
    @classmethod
    def _market(cls, value: str) -> str:
        return normalize_market(value)

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        value = value.strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        return value

    @model_validator(mode="after")
    def _country_for_market(self):
        if self.country is None:
            self.country = _MARKET_COUNTRY.get(self.market, self.market)
        return self


class CaseLinks(BaseModel):
    """Index of the surface identifiers attached to one canonical case."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(min_length=3, max_length=80, pattern=_ID)
    tenant: str = Field(min_length=1, max_length=60)
    market: str = Field(min_length=2, max_length=40)
    country: str | None = Field(default=None, max_length=2)
    organisation: OrganisationRef
    intake_case_id: str | None = Field(default=None, max_length=120)
    encounter_id: str | None = Field(default=None, max_length=120)
    e2e_run_id: str | None = Field(default=None, max_length=120)
    tpa_claim_id: str | None = Field(default=None, max_length=120)
    claim_export_id: str | None = Field(default=None, max_length=120)
    outbox_message_id: str | None = Field(default=None, max_length=120)
    us_claim_id: str | None = Field(default=None, max_length=120)

    @field_validator("market")
    @classmethod
    def _market(cls, value: str) -> str:
        return normalize_market(value)

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        value = value.strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        return value

    @model_validator(mode="after")
    def _country_for_market(self):
        if self.country is None:
            self.country = _MARKET_COUNTRY.get(self.market, self.market)
        return self

    @classmethod
    def from_case(cls, case: CanonicalCase, **surface_ids: str | None) -> "CaseLinks":
        unknown = set(surface_ids) - set(_SURFACE_ID_FIELDS.values())
        if unknown:
            raise ValueError(f"unknown case link field(s): {sorted(unknown)}")
        return cls(case_id=case.case_id, tenant=case.tenant, market=case.market,
                   country=case.country, organisation=case.organisation, **surface_ids)

    def bind(self, surface: str, source_id: str) -> "CaseLinks":
        if surface not in _SURFACE_ID_FIELDS:
            raise ValueError(f"unknown case surface {surface!r}; use one of {CASE_SURFACES}")
        if not str(source_id or "").strip():
            raise ValueError("source_id is required")
        return self.model_copy(update={_SURFACE_ID_FIELDS[surface]: str(source_id).strip()})

    def get(self, surface: str) -> str | None:
        if surface not in _SURFACE_ID_FIELDS:
            raise ValueError(f"unknown case surface {surface!r}; use one of {CASE_SURFACES}")
        return getattr(self, _SURFACE_ID_FIELDS[surface])

    def links(self, linked_at: dt.datetime | None = None) -> list[CaseLink]:
        return [
            CaseLink(case_id=self.case_id, tenant=self.tenant, market=self.market, country=self.country,
                     organisation=self.organisation, source=surface, source_id=source_id,
                     linked_at=linked_at)
            for surface in CASE_SURFACES
            if (source_id := self.get(surface))
        ]


__all__ = ["CASE_SURFACES", "CanonicalCase", "CareSetting", "CaseLink", "CaseLinks", "OrganisationRef"]
