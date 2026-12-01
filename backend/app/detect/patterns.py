"""Tier 1 detectors: regex, checksums and keyword lexicons.

All patterns are written for the Rust regex engine used by Polars (no look-around,
no back-references) and are also valid Python ``re`` patterns, so the same
pattern is used for vectorised detection and for span-level redaction.
"""
from __future__ import annotations

import re

# Strong patterns: distinctive enough to run on every cell of every column.
STRONG: dict[str, str] = {
    "EMAIL": r"(?i)\b[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b",
    "PHONE": r"(?:\+44\s?\(?0?\)?\s?|\(?\b0)(?:7\d{3}\s?\d{3}\s?\d{3}|[1-3]\d{1,4}\)?\s?\d{3,4}\s?\d{3,4})\b",
    "POSTCODE": r"(?i)\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[ABD-HJLNP-UW-Z]{2}\b",
    "NI_NUMBER": r"(?i)\b[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z]\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b",
    "SORT_CODE": r"\b\d{2}-\d{2}-\d{2}\b",
    "PAYMENT_CARD": r"\b(?:\d[ -]?){12,18}\d\b",  # confirmed with a Luhn check
    "IP_ADDRESS": r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"
    r"|\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b",
    "VEHICLE_REG": r"\b[A-Z]{2}\d{2}\s?[A-Z]{3}\b",
    "DRIVING_LICENCE": r"\b[A-Z9]{5}\d{6}[A-Z9]{2}\d[A-Z]{2}\b",
    "GEO_COORDINATES": r"-?\b\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}\b",
}

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = rf"(?:\d{{1,2}}[/.\- ]\d{{1,2}}[/.\- ]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\s+\d{{4}})"

# Context patterns: need a keyword nearby, so they only run on free-text columns.
CONTEXT: dict[str, str] = {
    "DATE_OF_BIRTH": rf"(?i)\b(?:dob|d\.o\.b\.?|date of birth|birth ?date|born(?: on)?)\s*[:\-]?\s*(?:on\s+)?{_DATE}",
    "PASSPORT_NUMBER": r"(?i)\bpassport(?:\s*(?:no|number|ref(?:erence)?|#))?\.?\s*[:\-]?\s*[A-Z0-9]{8,9}\b",
    "BANK_ACCOUNT": r"(?i)\b(?:a/c|acct?|account)(?:\s*(?:no|number|#))?\.?\s*[:\-]?\s*\d{8}\b",
    "TAX_ID": r"(?i)\b(?:utr|tax\s*(?:id|ref(?:erence)?|number)|taxpayer(?:\s*(?:no|number))?)\.?\s*[:\-]?\s*[A-Z0-9]{8,12}\b",
    "DEVICE_ID": r"(?i)\b(?:device\s*id|imei|idfa|android\s*id)\s*[:\-]?\s*[A-Za-z0-9-]{8,}",
    "ONLINE_ID": r"(?i)\b(?:username|user\s*id|user\s*name|handle|cookie\s*id|screen\s*name)\s*[:\-]?\s*@?[A-Za-z0-9_.\-]{3,}"
    r"|(?:^|\s)@[A-Za-z0-9_]{3,}\b",
    "POSTAL_ADDRESS": r"(?i)\b\d{1,4}[a-z]?\s+(?:[a-z]+\s+){1,3}(?:street|st|road|rd|avenue|ave|lane|ln|close|drive|dr|way|court|ct|crescent|place|pl|gardens|terrace|grove|hill|square|sq|row|mews|parade|walk)\b",
    "URL": r"(?i)\bhttps?://[^\s]+|\bwww\.[a-z0-9-]+\.[^\s]+",
}

# A courtesy title followed by a name: "Mr Kamil Prus", "Ms A.M. Chisholm", "Miss. Elisabeth Walton", "Dr Price".
# Real text (court judgments, passenger lists, case notes) names people this way, and the small spaCy model
# often misses these. Case-sensitive on purpose: the title and the name must be capitalised.
_UP = "A-ZÀ-ÖØ-ÞĀĂĄĆĈĊČĎĐĒĖĘĚĞĠĢĤĪĮİĶĹĻĽŁŃŅŇŌŐŒŔŘŚŜŞŠŢŤŪŮŰŲŹŻŽ"
_NAME_WORD = rf"[{_UP}][^\W\d_]+(?:[-'’][{_UP}]?[^\W\d_]+)?"
PERSON_TITLED = (
    r"\b(?:Mr|Mrs|Ms|Miss|Mx|Master|Dr|Prof|Professor|Sir|Dame|Lord|Lady|Rev|Revd|Fr|Judge|Justice)\.?"
    rf" (?:(?:[{_UP}]\. ?){{1,3}}|{_NAME_WORD} ){{0,3}}{_NAME_WORD}"  # single spaces: never across fields/lines
)
# A name introduced by a label, as in bylines and forms: "Submitted by: Nadine Born", "Interviewer Name: Vijay
# Shende", "My name is Salma", "By Hugo Mcintyre" (line start). Only the name (group "n") is redacted.
PERSON_CUED = (
    r"(?:(?i:\b(?:my name is|(?:full |student |interviewer |interviewee |author'?s? )?name\s*[:\-]|"
    r"(?:submitted|written|prepared|presented|authored)\s+by|author\s*[:\-])\s*[:\-]?\s*)|(?m:^[ \t]*By[ \t]+))"
    rf"(?P<n>{_NAME_WORD}(?: (?:[{_UP}]\. ?)?{_NAME_WORD}){{0,3}})"
)
CONTEXT["PERSON_NAME"] = rf"{PERSON_TITLED}|{PERSON_CUED}"
# Phone numbers in any national format when labelled, e.g. "Tel: (223)392-2765", "Mobile: +91 98765 43210".
CONTEXT["PHONE"] = (
    r"(?i:\b(?:tel|telephone|phone|ph|mobile|mob|cell|contact no|whatsapp)\.?\s*(?:no\.?|number)?\s*[:\-]?\s*)"
    r"(?P<n>\+?\(?\d[\d \t().\-]{6,18}\d(?:\s?(?:x|ext\.?)\s?\d{1,5})?)"
)
# US-style numbers are distinctive enough to find anywhere: "(223) 392-2765".
STRONG["PHONE"] = STRONG["PHONE"] + r"|\(\d{3}\)\s?\d{3}[-.]\d{4}\b"

_W = lambda words: r"(?i)\b(?:" + "|".join(words) + r")\b"  # noqa: E731

# Sensitive-category lexicons, free-text columns only.
LEXICON: dict[str, str] = {
    "HEALTH": _W([
        "diagnos(?:is|ed|es)", "diabet(?:es|ic)", "cancer", "tumou?r", "chemotherapy", "depression", "depressive",
        "anxiety", "asthma", "hiv", "aids", "epilep(?:sy|tic)", "dementia", "alzheimer'?s", "schizophreni[ac]",
        "bipolar", "adhd", "autis(?:m|tic)", "pregnan(?:t|cy)", "miscarriage", "medication", "prescri(?:bed|ption)",
        "therapy", "therapist", "counsell?ing", "psychiatr(?:ic|ist|y)", "mental health", "disab(?:led|ility)",
        "wheelchair", "surgery", "hospitali[sz]ed", "a&e", "stroke", "heart attack", "chronic", "illness",
        "medical condition", "treatment for", "sick note", "reasonable adjustment", "blind", "deaf",
    ]),
    "ETHNICITY": _W([
        "ethnicity", "ethnic", "racial", "black british", "white british", "british asian", "mixed race",
        "afro-caribbean", "caribbean", "pakistani", "bangladeshi", "indian heritage", "chinese heritage",
        "gypsy", "traveller", "roma",
    ]),
    "RELIGION": _W([
        "muslim", "islam(?:ic)?", "christian(?:ity)?", "catholic", "protestant", "hindu(?:ism)?", "sikh(?:ism)?",
        "jewish", "judaism", "buddhis[mt]", "atheist", "agnostic", "church", "mosque", "temple", "synagogue",
        "gurdwara", "ramadan", "prayer", "worship", "religio(?:n|us)", "faith",
    ]),
    "POLITICAL_OPINION": _W([
        "labour party", "conservative party", "tory", "tories", "lib dems?", "liberal democrats?", "reform uk",
        "green party", "snp", "plaid cymru", "voted for", "votes for", "political (?:view|opinion|party)",
        "party member(?:ship)?", "campaigned for",
    ]),
    "TRADE_UNION": _W(["trade union", "union member(?:ship)?", "unison", "unite union", "gmb union", "union rep(?:resentative)?"]),
    "BIOMETRIC_GENETIC": _W([
        "fingerprints?", "faceprint", "facial recognition", "iris scan", "retina scan", "voiceprint", "dna",
        "genetic", "genome", "biometric",
    ]),
    "SEXUAL_ORIENTATION": _W(["gay", "lesbian", "bisexual", "homosexual", "heterosexual", "lgbtq?\\+?", "queer", "sexual orientation"]),
    "CRIMINAL_RECORD": _W([
        "convicted", "conviction", "criminal record", "arrested", "offence", "offender", "prison", "jail",
        "probation", "cautioned by police", "court case", "sentenced",
    ]),
    "FINANCIAL_HARDSHIP": _W([
        "debt", "debts", "arrears", "insolven(?:t|cy)", "bankrupt(?:cy)?", "iva", "debt relief", "payday loan",
        "food bank", "financial hardship", "struggling to pay", "ccj",
    ]),
    "IMMIGRATION_STATUS": _W([
        "visa", "asylum", "refugee", "immigration status", "leave to remain", "settled status", "work permit",
        "deport(?:ed|ation)", "undocumented",
    ]),
}

# Entity types that can only be recognised from a column name (no value pattern).
ALIAS_ONLY = {"GENDER"}

FREE_TEXT_NAMES = {
    "comment", "comments", "notes", "note", "feedback", "description", "free_text", "freetext", "remarks",
    "message", "details", "summary", "narrative", "text", "body", "review", "complaint", "transcript",
    "agent_notes", "case_notes", "call_notes",
}
ID_COLUMN_NAMES = {"record_id", "id", "row_id", "_record_id", "rec_id", "record"}

ALL_PATTERNS: dict[str, str] = {**STRONG, **LEXICON}
for _t, _p in CONTEXT.items():  # a type can have both a strong and a labelled pattern (PHONE): keep both
    ALL_PATTERNS[_t] = f"{ALL_PATTERNS[_t]}|{_p}" if _t in ALL_PATTERNS else _p
COMPILED: dict[str, re.Pattern[str]] = {k: re.compile(v) for k, v in ALL_PATTERNS.items()}


def luhn_ok(s: str) -> bool:
    digits = [int(c) for c in s if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def has_valid_card(text: str) -> bool:
    return any(luhn_ok(m.group(0)) for m in COMPILED["PAYMENT_CARD"].finditer(text))


def find_spans(text: str, types: list[str] | None = None) -> list[tuple[int, int, str]]:
    """Regex spans in ``text`` for the given entity types (all when None)."""
    spans: list[tuple[int, int, str]] = []
    for t, pat in COMPILED.items():
        if types is not None and t not in types:
            continue
        if t in LEXICON:
            continue  # lexicon hits mark the record, they are not redaction spans by themselves
        for m in pat.finditer(text):
            if t == "PAYMENT_CARD" and not luhn_ok(m.group(0)):
                continue
            # labelled patterns mark the value itself as group "n": redact the name, keep "Submitted by:"
            if "n" in pat.groupindex and m.group("n"):
                spans.append((m.start("n"), m.end("n"), t))
            else:
                spans.append((m.start(), m.end(), t))
    return spans
