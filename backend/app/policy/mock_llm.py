"""Offline stand-in for the LLM (LLM_PROVIDER=mock and tests). Answers from the hand-checked example rule sets."""
from __future__ import annotations

import json
import re

from ..llm import ScriptedClient
from .golden import golden_for_text

SAMPLE_VALUES = {
    "PERSON_NAME": "Priya Shah", "EMAIL": "priya.shah@example.co.uk", "PHONE": "07700 900123",
    "POSTAL_ADDRESS": "12 Park Road, Leeds", "POSTCODE": "LS1 4AP", "NI_NUMBER": "QQ123456C",
    "PASSPORT_NUMBER": "502135326", "DRIVING_LICENCE": "MORGA753116SM9IJ", "BANK_ACCOUNT": "31926819",
    "SORT_CODE": "20-00-00", "PAYMENT_CARD": "4539 1488 0343 6467", "IP_ADDRESS": "81.2.69.160",
    "DEVICE_ID": "a3f9c2d1-77b0-4e0a", "ONLINE_ID": "priya_s88", "URL": "https://priyashah.example.com",
    "DATE_OF_BIRTH": "1988-04-02", "GENDER": "Female", "VEHICLE_REG": "AB12 CDE", "GEO_COORDINATES": "53.7997, -1.5492",
    "TAX_ID": "1234567890", "HEALTH": "Type 2 diabetes", "ETHNICITY": "British Asian", "RELIGION": "Hindu",
    "POLITICAL_OPINION": "Green Party", "TRADE_UNION": "Yes", "BIOMETRIC_GENETIC": "fp_template_88a1",
    "SEXUAL_ORIENTATION": "Bisexual", "CRIMINAL_RECORD": "Caution 2019", "FINANCIAL_HARDSHIP": "In arrears",
    "IMMIGRATION_STATUS": "Skilled worker visa",
}
FREE_TEXT_SAMPLE = "Customer Priya Shah called from 07700 900123 and asked us to email priya.shah@example.co.uk"


def _value(el: dict) -> str:
    for t in el.get("entity_types", []):
        if t in SAMPLE_VALUES:
            return SAMPLE_VALUES[t]
    return f"sample {el['label'].lower()}"


def _tests(rule_ids: list[str], text: str) -> dict:
    from .golden import ALL

    gold = None
    for g in ALL:
        if rule_ids and set(rule_ids) <= {r["rule_id"] for r in g["rules"]}:
            gold = g
            break
    if gold is None:
        return {"tests": []}
    els = {e["id"]: e for e in gold["elements"]}
    tests = []
    for r in gold["rules"]:
        if r["rule_id"] not in rule_ids:
            continue
        for variant in (0, 1):
            rec = {}
            for clause in r["all_of"]:
                el = els[clause[min(variant, len(clause) - 1)]]
                if el["scope"] == "free_text":
                    rec["notes"] = FREE_TEXT_SAMPLE
                else:
                    aliases = el["field_aliases"] or [el["id"]]
                    rec[aliases[min(variant, len(aliases) - 1)]] = _value(el)
            tests.append({"rule_id": r["rule_id"], "should_fire": True, "record": rec, "why": "all parts present"})
        if len(r["all_of"]) > 1:
            el = els[r["all_of"][0][0]]
            neg = {(el["field_aliases"] or [el["id"]])[0]: _value(el)}
        else:
            neg = {"product_category": "Garden furniture"}
        tests.append({"rule_id": r["rule_id"], "should_fire": False, "record": neg, "why": "insufficient data"})
    return {"tests": tests}


def _handler(system: str, prompt: str, temperature: float) -> object:
    if system.startswith("You convert data-protection policy"):
        g = golden_for_text(prompt)
        if g is None:
            raise ValueError("mock LLM only knows the three example policies in samples/policies")
        return json.loads(g.model_dump_json())
    if system.startswith("You write test records"):
        data = json.loads(prompt)
        return _tests([r["rule_id"] for r in data["rules"]], prompt)
    raise ValueError("unexpected prompt for mock LLM")


def golden_mock() -> ScriptedClient:
    return ScriptedClient(_handler)
