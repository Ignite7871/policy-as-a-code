"""Typed intermediate representation (IR) for a compiled policy.

Rules are written in conjunctive normal form: a rule fires when EVERY clause in
``all_of`` is satisfied, and a clause is satisfied when ANY of its elements is
present in the record. This makes "A OR B" vs "A AND B" explicit instead of
leaving it to free text.

    DI-07  bank_account OR sort_code OR card    -> all_of = [[bank_account, sort_code, card]]
    LK-02  name AND (address OR postcode)       -> all_of = [[full_name], [home_address, postcode]]
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class EntityType(str, Enum):
    """Vocabulary shared by the LLM (policy side) and the detectors (data side)."""

    PERSON_NAME = "PERSON_NAME"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    POSTAL_ADDRESS = "POSTAL_ADDRESS"
    POSTCODE = "POSTCODE"
    NI_NUMBER = "NI_NUMBER"
    PASSPORT_NUMBER = "PASSPORT_NUMBER"
    DRIVING_LICENCE = "DRIVING_LICENCE"
    BANK_ACCOUNT = "BANK_ACCOUNT"
    SORT_CODE = "SORT_CODE"
    PAYMENT_CARD = "PAYMENT_CARD"
    IP_ADDRESS = "IP_ADDRESS"
    DEVICE_ID = "DEVICE_ID"
    ONLINE_ID = "ONLINE_ID"
    URL = "URL"
    DATE_OF_BIRTH = "DATE_OF_BIRTH"
    GENDER = "GENDER"
    VEHICLE_REG = "VEHICLE_REG"
    GEO_COORDINATES = "GEO_COORDINATES"
    TAX_ID = "TAX_ID"
    HEALTH = "HEALTH"
    ETHNICITY = "ETHNICITY"
    RELIGION = "RELIGION"
    POLITICAL_OPINION = "POLITICAL_OPINION"
    TRADE_UNION = "TRADE_UNION"
    BIOMETRIC_GENETIC = "BIOMETRIC_GENETIC"
    SEXUAL_ORIENTATION = "SEXUAL_ORIENTATION"
    CRIMINAL_RECORD = "CRIMINAL_RECORD"
    FINANCIAL_HARDSHIP = "FINANCIAL_HARDSHIP"
    IMMIGRATION_STATUS = "IMMIGRATION_STATUS"


ENTITY_TYPES = [e.value for e in EntityType]

Decision = Literal["PASS", "FLAG", "BLOCK"]
Category = Literal["PII", "SPII", "CPII", "OTHER"]


class Element(BaseModel):
    """A data element the policy talks about (e.g. "full name")."""

    id: str = Field(description="snake_case identifier, unique in the policy, e.g. full_name")
    label: str = Field(description="human label, e.g. 'Full name'")
    field_aliases: list[str] = Field(
        default_factory=list,
        description="dataset column names that hold this element, taken from the policy examples, snake_case",
    )
    entity_types: list[EntityType] = Field(
        default_factory=list, description="detector entity types that indicate this element inside values"
    )
    scope: Literal["any", "free_text"] = Field(
        default="any",
        description="'free_text' when the policy talks about free-text fields containing identifiers",
    )
    min_distinct: int = Field(
        default=1, ge=1, description="for scope=free_text: how many distinct entity types must appear"
    )

    @field_validator("id")
    @classmethod
    def _snake(cls, v: str) -> str:
        return normalise_name(v)

    @field_validator("field_aliases")
    @classmethod
    def _aliases(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for a in v:
            n = normalise_name(a)
            if n and n not in out:
                out.append(n)
        return out


class Rule(BaseModel):
    rule_id: str
    category: Category
    title: str = Field(description="short name of the data type, e.g. 'National Insurance number'")
    all_of: list[list[str]] = Field(
        description="CNF: list of clauses; each clause is a list of element ids, satisfied if ANY is present"
    )
    decision: Decision
    remediation: str = Field(default="", description="remediation guidance from the policy, if any")
    qualifier: str = Field(
        default="", description="condition text that cannot be checked from data, e.g. 'where linkable to a person'"
    )
    source_text: str = Field(description="the exact sentence or table row the rule came from")


class PolicyIR(BaseModel):
    policy_id: str = Field(description="policy identifier from the document, or '' if none")
    policy_name: str = ""
    version: str = ""
    decision_priority: list[str] = Field(
        default_factory=lambda: ["BLOCK", "FLAG", "PASS"],
        description="highest priority first",
    )
    default_decision: Decision = "PASS"
    exception_decision: str = Field(
        default="EXCEPTION APPROVED", description="label used when an approved exception covers a BLOCK"
    )
    elements: list[Element]
    rules: list[Rule]
    ignored_ids: list[str] = Field(
        default_factory=list,
        description="IDs in the document that are NOT data-classification rules (e.g. governance requirements GOV-01)",
    )
    remediation_methods: list[str] = Field(default_factory=list)

    def element_map(self) -> dict[str, Element]:
        return {e.id: e for e in self.elements}


def normalise_name(s: str) -> str:
    import re

    s = s.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    return s.strip("_")


SEVERITY = {"PASS": 0, "FLAG": 1, "BLOCK": 2}
