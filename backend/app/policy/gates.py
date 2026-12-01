"""The four automated verification gates (no human sign-off).

Gate 1  Structure          deterministic checks against the source document
Gate 2  Agreement          majority vote across independent extraction runs (see extract.vote)
Gate 3  Independent check  a second model extracts the rules on its own; both sets are compared exactly
Gate 4  Behaviour tests    example records written from the source text alone must get the expected result
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field

import polars as pl
from rapidfuzz import fuzz

from ..llm import LLMClient
from .parse import ParsedPolicy
from .schema import PolicyIR


@dataclass
class GateResult:
    gate: str
    passed: bool
    summary: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------- gate 1
def expected_ids(parsed: ParsedPolicy) -> set[str]:
    if parsed.source_ids:
        return set(parsed.source_ids)
    if parsed.numbered_conditions:
        return {f"R-{i:02d}" for i in range(1, parsed.numbered_conditions + 1)}
    return set()


def gate_structure(ir: PolicyIR, parsed: ParsedPolicy) -> GateResult:
    problems: list[str] = []
    warnings: list[str] = []
    exp = expected_ids(parsed)
    got = {r.rule_id for r in ir.rules}
    accounted = got | set(ir.ignored_ids)

    if not ir.rules:
        problems.append("No rules were extracted.")
    missing = sorted(exp - accounted)
    if missing:
        problems.append(f"Rule IDs in the document but not extracted: {', '.join(missing)}")
    if exp:
        invented = sorted(got - exp)
        if invented:
            problems.append(f"Rule IDs not found in the document: {', '.join(invented)}")
        invented_ignored = sorted(set(ir.ignored_ids) - exp)
        if invented_ignored:
            problems.append(f"IDs set aside as non-rules but not found in the document: {', '.join(invented_ignored)}")
    dupes = sorted({r.rule_id for r in ir.rules if [x.rule_id for x in ir.rules].count(r.rule_id) > 1})
    if dupes:
        problems.append(f"Duplicate rule IDs: {', '.join(dupes)}")

    allowed = set(ir.decision_priority) | {"PASS", "FLAG", "BLOCK"}
    for r in ir.rules:
        if r.decision not in allowed:
            problems.append(f"{r.rule_id}: decision {r.decision} is not defined by the policy")
        if not r.all_of or any(not c for c in r.all_of):
            problems.append(f"{r.rule_id}: empty condition")

    for el in ir.elements:
        if not el.field_aliases and not el.entity_types:
            problems.append(f"element '{el.id}' has neither field names nor detector types, so it can never match")
    cov_problems, cov_warnings = detector_coverage(ir)
    problems += cov_problems
    warnings += cov_warnings

    doc = re.sub(r"\s+", " ", parsed.text.lower())
    doc_norm = re.sub(r"[^a-z0-9]+", "_", parsed.text.lower())
    for r in ir.rules:
        if not _source_found(r.rule_id, r.source_text, doc):
            problems.append(f"{r.rule_id}: source_text does not appear in the document")
    not_in_doc = sorted({a for el in ir.elements for a in el.field_aliases if a not in doc_norm})
    if not_in_doc:
        warnings.append("Field names added by the model (not written in the document): " + ", ".join(not_in_doc[:30]))

    return GateResult(
        gate="1 · Structure",
        passed=not problems,
        summary=f"{len(got)} rules extracted, {len(ir.ignored_ids)} non-rule IDs set aside, {len(exp)} IDs expected",
        problems=problems,
        warnings=warnings,
        details={"expected_ids": sorted(exp), "extracted_ids": sorted(got), "ignored_ids": ir.ignored_ids},
    )


from .vocab import MENTIONS  # noqa: E402  (words that name each detector type)
_MENTION_RE = {t: re.compile(p, re.I) for t, p in MENTIONS.items()}


def detector_coverage(ir: PolicyIR) -> tuple[list[str], list[str]]:
    """Every part of every rule must be findable by some detector, or publishing fails.

    Returns (problems, warnings). Column-name-only elements are a warning: they work on structured columns but
    are invisible inside free text.
    """
    from ..detect.detector import NAME_HINTS
    from ..detect.patterns import ALL_PATTERNS

    value_types = set(ALL_PATTERNS) | {"PERSON_NAME"}  # PERSON_NAME also has the spaCy model
    name_types = set(NAME_HINTS)
    els = ir.element_map()
    problems: list[str] = []
    warnings: list[str] = []

    def findable(el) -> bool:
        types = {t.value for t in el.entity_types}
        if el.scope == "free_text":
            return bool(types & value_types)
        return bool(el.field_aliases) or bool(types & (value_types | name_types))

    for el in ir.elements:
        types = {t.value for t in el.entity_types}
        if el.scope == "free_text":
            usable = types & value_types
            if not usable:
                problems.append(f"element '{el.id}' is about free text but none of its types "
                                f"({', '.join(sorted(types)) or 'none'}) can be found inside text, so it can never match")
            elif el.min_distinct > len(usable):
                problems.append(f"element '{el.id}' needs {el.min_distinct} kinds of identifier in free text but only "
                                f"{len(usable)} of its types can be detected, so it can never match")
        elif not findable(el):
            problems.append(f"element '{el.id}' has no field names and no detector for its types "
                            f"({', '.join(sorted(types))}), so it can never match")

    alias_only: set[str] = set()
    for r in ir.rules:
        for clause in r.all_of:
            if clause and not any(e in els and findable(els[e]) for e in clause):
                problems.append(f"{r.rule_id}: no detector can find any of {', '.join(clause)}, so the rule never fires")
        rule_els = [els[e] for c in r.all_of for e in c if e in els]
        covered = {t.value for el in rule_els for t in el.entity_types}
        names = " ".join(a.replace("_", " ") for el in rule_els for a in el.field_aliases + [el.id, el.label])
        text = re.sub(r"_", " ", r.source_text)
        for t, rx in _MENTION_RE.items():
            if t not in covered and rx.search(text) and not rx.search(names):
                problems.append(f"{r.rule_id}: the policy text mentions {t.replace('_', ' ').lower()} "
                                f"('{rx.search(text).group(0)}') but none of the rule's elements can detect it")
        alias_only |= {el.id if el.label.lower().replace(" ", "_") == el.id else f"{el.label} ({el.id})"
                       for el in rule_els if el.scope != "free_text" and not el.entity_types}
    if alias_only:
        warnings.append("Found by column name only (not detected inside free text): " + ", ".join(sorted(alias_only)))
    return problems, warnings


_TOK = re.compile(r"[a-z0-9_]{2,}")


def _source_found(rule_id: str, source: str, doc: str) -> bool:
    """Table rows wrap across lines in PDFs, so compare words near the rule ID rather than exact strings."""
    src = re.sub(r"\s+", " ", source.lower()).strip()
    if not src:
        return False
    words = set(_TOK.findall(src))
    pos = doc.find(rule_id.lower())
    if pos < 0 and rule_id.upper().startswith("R-"):
        pos = doc.find(rule_id[2:] + ".")
    if pos >= 0 and words:
        window = set(_TOK.findall(doc[max(0, pos - 50) : pos + 500]))
        if len(words & window) / len(words) >= 0.8:
            return True
    return fuzz.partial_ratio(src[:200], doc) >= 85


# ---------------------------------------------------------------------------- gate 3
GATE3_METHOD = "exact-v2"  # rule sets published before this carry no method: they passed the older LLM judge
MAX_JUDGEMENT_SHARE = 0.15  # more automatic judgements than this share of the rules fails the gate


def _raises_severity(ir: PolicyIR, decision: str) -> bool:
    """True when a rule firing more often can only make a record stricter (it can never downgrade a BLOCK)."""
    prio = ir.decision_priority
    return decision in ("FLAG", "BLOCK") and decision in prio and "PASS" in prio and prio.index(decision) < prio.index("PASS")


def gate_independent(ir: PolicyIR, check: PolicyIR) -> tuple[GateResult, PolicyIR]:
    """Compare the candidate rules with a second model's independent extraction, on every combination of inputs.

    When one reading is proven to contain the other, the safe one is kept automatically and recorded as a
    judgement: the broader reading for FLAG/BLOCK rules (more records are caught), the narrower one for anything
    that leads to PASS (fewer records are let through). Any other difference fails the gate.
    Returns the gate result and the rule set to publish.
    """
    from .equivalence import adopt_check_rules, compare

    cmp = compare(ir, check)
    problems: list[str] = []
    reasons: list[dict] = []  # every failure reason, typed, so a disagreement and the cap can be told apart

    def fail(kind: str, rule_id: str, text: str) -> None:
        problems.append(text)
        reasons.append({"kind": kind, "rule_id": rule_id, "text": text})

    for t in cmp.policy_diffs:
        fail("policy_setting", "", t)
    judgements: list[dict] = []
    adopt: list[str] = []
    rules = {r.rule_id: r for r in ir.rules}
    for d in cmp.diffs:
        dec = rules[d.rule_id].decision
        broader_safe = _raises_severity(ir, dec)
        narrower_safe = dec == "PASS"
        if d.kind == "check_broader" and (broader_safe or narrower_safe):
            take_check = broader_safe
        elif d.kind == "main_broader" and (broader_safe or narrower_safe):
            take_check = narrower_safe
        else:
            kind = {"decision": "decision_differs", "different": "disagreement"}.get(d.kind, "unsafe_direction")
            fail(kind, d.rule_id, f"{d.rule_id}: {d.problem}")
            continue
        which = "broader" if broader_safe else "narrower"
        kept, other = (d.check_logic, d.main_logic) if take_check else (d.main_logic, d.check_logic)
        kept_n, other_n = (d.check_clauses, d.main_clauses) if take_check else (d.main_clauses, d.check_clauses)
        if rules[d.rule_id].category == "CPII" and kept_n < other_n:
            # a combination rule that loses an AND condition is no longer the same rule, however safe it looks
            fail("combination_condition_dropped", d.rule_id,
                 f"{d.rule_id}: the broader reading drops a combination condition ({kept} vs {other}); "
                 "a combination rule is not changed automatically")
            continue
        fires = (d.kind == "check_broader") == take_check  # does the kept reading fire on the example?
        effect = f"{d.example}, the rule {'fires' if fires else 'does not fire'}"
        judgements.append({
            "rule_id": d.rule_id, "kept": which, "from": "check model" if take_check else "main extraction",
            "reading": kept, "other_reading": other, "effect": effect,
            "text": f"{d.rule_id} published with the {which} reading ({kept}): {effect}.",
        })
        if take_check:
            adopt.append(d.rule_id)
    cap = max(1, math.ceil(MAX_JUDGEMENT_SHARE * len(ir.rules)))
    if len(judgements) > cap:
        # many "safe" adjustments means the extraction is unreliable, not that the policy is unusually ambiguous
        fail("judgement_cap", "", f"{len(judgements)} rules needed an automatic judgement ("
             + ", ".join(j["rule_id"] for j in judgements) + f"); at most {cap} "
             f"({MAX_JUDGEMENT_SHARE:.0%} of {len(ir.rules)} rules) are accepted")
    if cmp.only_main:
        fail("missing_in_check", "", "The check model found no rule for: " + ", ".join(cmp.only_main))
    if cmp.only_check:
        fail("only_in_check", "", "Only the check model found rules: " + ", ".join(cmp.only_check))
    out = adopt_check_rules(ir, check, adopt) if not problems else ir
    total = len(ir.rules)
    summary = (f"{len(cmp.identical)}/{total} rules give the same result as a second model's independent reading "
               f"on every combination of data ({cmp.combinations:,} combinations checked)")
    if judgements:
        summary += f" · {len(judgements)} ambiguous rule(s) resolved to the safer reading"
    return GateResult(
        gate="3 · Independent check",
        passed=not problems,
        summary=summary,
        problems=problems,
        warnings=[j["text"] for j in judgements] + cmp.warnings,
        details={"method": GATE3_METHOD, "identical": cmp.identical, "judgements": judgements, "reasons": reasons,
                 "differ": [d.rule_id for d in cmp.diffs], "only_main": cmp.only_main, "only_check": cmp.only_check},
    ), out


# ---------------------------------------------------------------------------- gate 4
_TEST_SYS = """You write test records for privacy rules, using only the original policy text.
Return JSON {"tests": [{"rule_id": str, "should_fire": bool, "record": {column_name: string_value}, "why": str}]}.
For EACH rule write 2 records that should trigger it and 1 that should not.
- Use realistic but fake UK values (e.g. phone 07700 900123, NI number QQ123456C, postcode LS1 4AP).
- Name columns as a typical dataset would, preferring field names written in the rule text.
- A record that should not trigger the rule must contain related but insufficient data (for a combination rule,
  only some of the parts; for a single-field rule, a harmless field like "product_category").
- Do not use the words of other sensitive categories in a record that should not fire."""

POSITIVE_MIN = 0.9
NEGATIVE_MIN = 0.8


def gate_behaviour(ir: PolicyIR, llm: LLMClient, run_tests) -> GateResult:
    """``run_tests(ir, records) -> list[list[str]]`` returns the rule IDs that fired for each record."""
    src = [{"rule_id": r.rule_id, "text": r.source_text, "qualifier_ignored": r.qualifier} for r in ir.rules]
    raw = llm.generate_json(_TEST_SYS, json.dumps({"rules": src}, indent=1), temperature=0.2)
    tests = [t for t in (raw or {}).get("tests", []) if isinstance(t, dict) and isinstance(t.get("record"), dict)]
    known = {r.rule_id for r in ir.rules}
    tests = [t for t in tests if t.get("rule_id") in known]
    if not tests:
        return GateResult("4 · Behaviour tests", False, "No usable test records were generated", ["no tests generated"])

    records = [{str(k): ("" if v is None else str(v)) for k, v in t["record"].items()} for t in tests]
    fired = run_tests(ir, records)

    pos = [(t, f) for t, f in zip(tests, fired) if t.get("should_fire")]
    neg = [(t, f) for t, f in zip(tests, fired) if not t.get("should_fire")]
    pos_ok = [t for t, f in pos if t["rule_id"] in f]
    neg_ok = [t for t, f in neg if t["rule_id"] not in f]
    pos_rate = len(pos_ok) / len(pos) if pos else 1.0
    neg_rate = len(neg_ok) / len(neg) if neg else 1.0

    failures = []
    for t, f in zip(tests, fired):
        hit = t["rule_id"] in f
        if hit != bool(t.get("should_fire")):
            failures.append({"rule_id": t["rule_id"], "should_fire": bool(t.get("should_fire")), "fired": sorted(f),
                             "record": t["record"], "why": t.get("why", "")})

    tested = {t["rule_id"] for t, _ in pos}
    dead = sorted(tested - {t["rule_id"] for t in pos_ok})
    untested = sorted({r.rule_id for r in ir.rules} - tested)
    problems = []
    if untested:
        problems.append(f"No should-trigger test was generated for: {', '.join(untested)}")
    if pos_rate < POSITIVE_MIN:
        problems.append(f"Only {pos_rate:.0%} of records that should trigger a rule did (need {POSITIVE_MIN:.0%})")
    if neg_rate < NEGATIVE_MIN:
        problems.append(f"Only {neg_rate:.0%} of records that should not trigger a rule stayed clear (need {NEGATIVE_MIN:.0%})")
    if dead:
        problems.append(f"Rules that never fired on their own positive tests: {', '.join(dead)}")
    return GateResult(
        gate="4 · Behaviour tests",
        passed=not problems,
        summary=f"{len(tests)} generated tests · {pos_rate:.0%} should-fire passed · {neg_rate:.0%} should-not-fire passed",
        problems=problems,
        warnings=[f"{x['rule_id']}: expected {'fire' if x['should_fire'] else 'no fire'}, got {x['fired'] or 'nothing'}" for x in failures[:25]],
        details={"tests": len(tests), "failures": failures},
    )


def run_tests_with_engine(ir: PolicyIR, records: list[dict]) -> list[list[str]]:
    from ..config import settings
    from ..detect.detector import detect, profile_dataset
    from ..engine.evaluate import evaluate

    fired: list[list[str]] = []
    for rec in records:  # one record per frame: each test has its own columns
        df = pl.DataFrame({k: [v] for k, v in rec.items()}, schema={k: pl.Utf8 for k in rec})
        prof = profile_dataset(df, ir)
        flags = detect(df, prof, ir, use_ner=settings.ner_enabled)
        res = evaluate(df, flags, prof, ir)
        fired.append(res["triggered"][0].to_list())
    return fired
