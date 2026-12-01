"""Words that name each detector type, shared by Gate 1 (coverage) and Gate 3 (comparison)."""
from __future__ import annotations

import re

# Words in a rule's source text that name a data type the detectors know. If a rule's text names one, the rule's
# elements must be able to find it (by detector type, or by a field name that contains the word); otherwise the
# extraction dropped a concept and that part of the rule would silently never fire.
MENTIONS: dict[str, str] = {
    "EMAIL": r"e-?mail",
    "PHONE": r"phone|telephone|mobile number|\bmobile\b",
    "POSTCODE": r"post ?code|postal code|zip code",
    "POSTAL_ADDRESS": r"(?:home|postal|residential|street) address",
    "NI_NUMBER": r"national insurance|\bnino\b|\bni number",
    "PASSPORT_NUMBER": r"passport",
    "DRIVING_LICENCE": r"driving licen[cs]e|driver'?s licen[cs]e",
    "BANK_ACCOUNT": r"bank account|account number|\biban\b",
    "SORT_CODE": r"sort code",
    "PAYMENT_CARD": r"(?:payment|credit|debit) card|card number",
    "IP_ADDRESS": r"\bip address",
    "DEVICE_ID": r"device id|device identifier|\bimei\b",
    "DATE_OF_BIRTH": r"date of birth|\bdob\b|birth date",
    "VEHICLE_REG": r"vehicle registration|number plate|registration plate",
    "GEO_COORDINATES": r"gps|geolocation|coordinates",
    "TAX_ID": r"tax id|tax identification|taxpayer|\butr\b",
    "ETHNICITY": r"ethnic|racial",
    "RELIGION": r"religio",
    "POLITICAL_OPINION": r"political",
    "TRADE_UNION": r"trade union|union member",
    "BIOMETRIC_GENETIC": r"biometric|genetic|fingerprint|faceprint|iris scan|\bdna\b",
    "SEXUAL_ORIENTATION": r"sexual orientation",
    "CRIMINAL_RECORD": r"criminal|conviction|offence",
    "IMMIGRATION_STATUS": r"immigration|asylum|visa status",
    "FINANCIAL_HARDSHIP": r"financial hardship|insolven|bankrupt|\bdebt\b|arrears",
}

# Types a rule's text rarely names by one word, but an element's own name or label does.
TYPE_WORDS: dict[str, str] = {
    **MENTIONS,
    "PERSON_NAME": r"\bname\b|surname|forename|first name|last name|full name|\bperson",
    "HEALTH": r"health|medical|disabilit|diagnos|treatment|illness|clinical|patient|reasonable adjustment|psychiatric|therapy",
    "GENDER": r"gender|\bsex\b",
    "URL": r"\burl\b|website|web site|link",
    "ONLINE_ID": r"user ?name|user id|handle|cookie|online id|account id|screen name",
}
_TYPE_RE = {t: re.compile(p, re.I) for t, p in TYPE_WORDS.items()}


def type_fits(entity_type: str, text: str) -> bool:
    """Does an element's own name or label plausibly describe this detector type?"""
    rx = _TYPE_RE.get(entity_type)
    return bool(rx and rx.search(text.replace("_", " ")))
