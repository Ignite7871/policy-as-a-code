"""LLM rule extraction (stage 02) and the agreement vote (gate 2)."""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from pydantic import ValidationError

from ..llm import LLMClient, LLMError, LLMUnavailable
from .parse import ParsedPolicy
from .schema import ENTITY_TYPES, SEVERITY, Element, PolicyIR, Rule

log = logging.getLogger(__name__)

SYSTEM = f"""You convert data-protection policy documents into a typed JSON rule set for a policy-as-code engine.
Return ONLY a JSON object with this shape:
{{
  "policy_id": str, "policy_name": str, "version": str,
  "decision_priority": ["BLOCK","FLAG","PASS"], "default_decision": "PASS", "exception_decision": "EXCEPTION APPROVED",
  "elements": [{{"id": str, "label": str, "field_aliases": [str], "entity_types": [str], "scope": "any"|"free_text", "min_distinct": int}}],
  "rules": [{{"rule_id": str, "category": "PII"|"SPII"|"CPII"|"OTHER", "title": str, "all_of": [[element_id, ...], ...],
             "decision": "PASS"|"FLAG"|"BLOCK", "remediation": str, "qualifier": str, "source_text": str}}],
  "ignored_ids": [str], "remediation_methods": [str]
}}

Instructions:
1. A rule is anything in the document that says a type of personal data, a field, or a combination of fields leads to an outcome.
   Process requirements (pre-use scanning, audit trail, exception handling, remediation evidence ...) are NOT rules:
   put their IDs in "ignored_ids".
2. Use the document's own rule IDs exactly as written (e.g. "DI-01", "LK-07"). Extract EVERY rule, do not skip any.
   If the document has no rule IDs but numbers its rules ("01.", "02." ...), use "R-" plus the two-digit number ("R-01").
   Lines that only state the default outcome ("if no condition is satisfied then PASS") or the exception outcome are not rules:
   put their IDs in "ignored_ids" and set "default_decision" / "exception_decision" instead.
3. Decisions: "Flag record" -> FLAG; "Block record" / "Block until removed or approved" -> BLOCK. If a table cell is blank or
   misaligned, use the outcome stated for that section (e.g. "must be blocked").
4. "all_of" is conjunctive normal form: every clause must hold; a clause holds if ANY of its elements is present.
   "A or B" -> [["a","b"]].  "A + B" or "A and B" -> [["a"],["b"]].  "A + (B or C)" -> [["a"],["b","c"]].
   A list of example fields for ONE data type means ANY of them, so it is ONE element in ONE clause. Never turn "or" into "and".
   When a data type lists clearly different identifiers joined by "or" (e.g. "bank account or payment card number"),
   use one element per identifier inside the same clause.
5. "elements": one per distinct data concept. Reuse the same element id across rules for the same concept
   (e.g. "full_name" in both a PII rule and a combination rule). "field_aliases": the example field names the document gives
   for that concept, in snake_case with the document's spelling; if the document gives none, add the obvious column names.
   "entity_types": choose ONLY from {json.dumps(ENTITY_TYPES)} — the detector types that recognise this concept inside values.
   Leave it empty when none applies (e.g. department, employer, job title).
6. An element about free-text fields containing identifiers uses "scope": "free_text", lists the identifier entity types that
   count, and sets "min_distinct" to how many distinct attributes are required ("two or more" -> 2, otherwise 1).
7. "qualifier": any part of the condition that cannot be checked from the data alone (e.g. "where linkable to a person").
8. "source_text": copy the rule's table row or sentence from the document, on one line.
9. "category": PII, SPII or CPII from the document's section or wording; OTHER if none.
10. "decision_priority": as stated in the document, highest priority first; otherwise ["BLOCK","FLAG","PASS"].
"""

PROMPTS = [
    "Extract the complete rule set from this policy document.\n\n<document>\n{doc}\n</document>",
    "Read the policy document below section by section. For each section list every rule it defines, then output the full "
    "JSON rule set.\n\n<document>\n{doc}\n</document>",
    "You are auditing a privacy policy so it can be enforced automatically. Translate every classification rule in it, "
    "exactly as written, into the JSON rule set.\n\n<document>\n{doc}\n</document>",
]


class ExtractionError(RuntimeError):
    pass


def _norm_id(x: object) -> str:
    s = str(x).strip()
    m = re.search(r"\b([A-Z]{1,6}-\d{1,4})\b", s)
    if m:
        return m.group(1)
    num = re.fullmatch(r"(?:rule\s*|r-?)?0*(\d{1,3})\.?", s, re.I)
    if num:
        return f"R-{int(num.group(1)):02d}"
    return s


# Field names that unambiguously name one identifier type. When the document lists such a field as an example
# for a data concept, that detector type belongs to the concept even if the model left it out.
# Postcode is deliberately absent: policies list it as part of an address ("postcode with address"), and a bare
# postcode on its own must not count as a full address.
_ALIAS_TYPES: dict[str, str] = {
    "sort_code": "SORT_CODE", "sortcode": "SORT_CODE", "bank_sort_code": "SORT_CODE",
    "bank_account": "BANK_ACCOUNT", "bank_account_number": "BANK_ACCOUNT", "account_number": "BANK_ACCOUNT",
    "iban": "BANK_ACCOUNT",
    "credit_card_number": "PAYMENT_CARD", "card_number": "PAYMENT_CARD", "payment_card_number": "PAYMENT_CARD",
    "debit_card_number": "PAYMENT_CARD", "pan": "PAYMENT_CARD",
    "email": "EMAIL", "email_address": "EMAIL",
    "phone": "PHONE", "phone_number": "PHONE", "mobile": "PHONE", "mobile_number": "PHONE", "telephone": "PHONE",
    "ni_number": "NI_NUMBER", "national_insurance_number": "NI_NUMBER", "nino": "NI_NUMBER",
    "passport_number": "PASSPORT_NUMBER", "passport_no": "PASSPORT_NUMBER",
    "driving_licence": "DRIVING_LICENCE", "driving_licence_number": "DRIVING_LICENCE",
    "driving_license_number": "DRIVING_LICENCE",
    "ip_address": "IP_ADDRESS", "ip": "IP_ADDRESS",
    "device_id": "DEVICE_ID",
    "date_of_birth": "DATE_OF_BIRTH", "dob": "DATE_OF_BIRTH", "birth_date": "DATE_OF_BIRTH",
    "vehicle_registration": "VEHICLE_REG", "registration_plate": "VEHICLE_REG", "number_plate": "VEHICLE_REG",
}


def _alias_types(aliases: list[str]) -> list[str]:
    out = []
    for a in aliases:
        t = _ALIAS_TYPES.get(re.sub(r"[^a-z0-9]+", "_", str(a).lower()).strip("_"))
        if t and t not in out:
            out.append(t)
    return out


def _validate(obj: object) -> PolicyIR:
    if not isinstance(obj, dict):
        raise ExtractionError("top-level JSON must be an object")
    # tolerate unknown entity types by dropping them (reported by gate 1 as warnings)
    for el in obj.get("elements", []) or []:
        if isinstance(el, dict):
            el["entity_types"] = [t for t in el.get("entity_types", []) or [] if t in ENTITY_TYPES]
            el.setdefault("scope", "any")
            if el.get("scope") not in ("any", "free_text"):
                el["scope"] = "any"
            if el["scope"] == "any":  # free-text elements list the identifiers that count; leave those as written
                for t in _alias_types(el.get("field_aliases", []) or []):
                    if t not in el["entity_types"]:
                        el["entity_types"].append(t)
            try:
                el["min_distinct"] = max(1, int(el.get("min_distinct") or 1))
            except (TypeError, ValueError):
                el["min_distinct"] = 1
    for r in obj.get("rules", []) or []:
        if isinstance(r, dict):
            for k in ("remediation", "qualifier"):
                if r.get(k) is None:
                    r[k] = ""
            if isinstance(r.get("decision"), str):
                r["decision"] = r["decision"].strip().upper()
    # "19", "Rule 19" or "R19" for numbered documents -> "R-19"; keep real IDs as they are
    obj["ignored_ids"] = [_norm_id(x) for x in obj.get("ignored_ids", []) or []]
    for r in obj.get("rules", []) or []:
        if isinstance(r, dict) and "rule_id" in r:
            r["rule_id"] = _norm_id(r["rule_id"])
    try:
        ir = PolicyIR.model_validate(obj)
    except ValidationError as e:
        raise ExtractionError(f"schema validation failed: {e.errors()[:5]}") from e
    ids = {e.id for e in ir.elements}
    missing = sorted({e for r in ir.rules for c in r.all_of for e in c if e not in ids})
    if missing:
        raise ExtractionError(f"rules reference undefined elements: {missing}")
    return ir


def extract_once(llm: LLMClient, parsed: ParsedPolicy, variant: int, feedback: str = "") -> PolicyIR:
    prompt = PROMPTS[variant % len(PROMPTS)].format(doc=parsed.text)
    if feedback:
        prompt += f"\n\nA previous attempt had these problems. Fix them:\n{feedback}"
    temperature = 0.0 if variant == 0 else 0.3
    path = _extract_cache_path(llm, prompt, temperature)
    cached = _read_cached(path)
    if cached is not None:
        log.info("extraction variant %s reused from cache (%s)", variant, path.name)
        return cached
    last = ""
    for attempt in range(2):
        p = prompt if not last else prompt + f"\n\nYour last answer was invalid: {last}. Return corrected JSON."
        try:
            obj = llm.generate_json(SYSTEM, p, temperature=temperature)
            ir = _validate(obj)
            _write_cached(path, ir)  # kept under the original prompt, so the next identical run reuses it
            return ir
        except LLMUnavailable:
            raise
        except (ExtractionError, LLMError) as e:
            last = str(e)[:800]
            log.warning("extraction variant %s attempt %s failed: %s", variant, attempt, last)
    raise ExtractionError(last)


# ---------------------------------------------------------------------------- independent extraction (gate 3)
CHECK_PROMPT = (
    "Independently of any other reading, translate this policy document into the JSON rule set. To keep the answer "
    "short, leave \"source_text\", \"title\", \"remediation\" and \"qualifier\" as empty strings and "
    "\"remediation_methods\" as an empty list, keep each \"label\" to a few words, and give at most 2 "
    "\"field_aliases\" for an element that has \"entity_types\" (at most 4 for one that has none). Every other field "
    "must be complete.{scope}\n\n<document>\n{doc}\n</document>"
)
BATCH_SCOPE = (
    "\n\nThis answer covers ONLY these IDs from the document: {ids}. Put each of them either in \"rules\" or in "
    "\"ignored_ids\", list only the elements those rules use, and leave every other ID out. Read the whole "
    "document, including its definitions, to interpret them."
)
TOKENS_PER_ID = 170  # one compact rule with its elements, measured on the sample policies


def check_batches(parsed: ParsedPolicy, prompt_chars: int) -> list[list[str]]:
    """Split the document's IDs so each answer fits the per-request output budget (Groq free tier)."""
    from ..config import settings

    ids = list(parsed.source_ids) or [f"R-{i:02d}" for i in range(1, (parsed.numbered_conditions or 0) + 1)]
    budget = settings.groq_tpm - prompt_chars // 3 - 250
    per = max(4, int(budget * 0.8) // TOKENS_PER_ID)
    if not ids or len(ids) <= per:
        return [[]]  # one call for the whole document
    n = -(-len(ids) // per)
    size = -(-len(ids) // n)
    return [ids[i : i + size] for i in range(0, len(ids), size)]


def _check_once(llm: LLMClient, prompt: str) -> PolicyIR:
    last = ""
    for attempt in range(2):
        p = prompt if not last else prompt + f"\n\nYour last answer was invalid: {last}. Return corrected JSON."
        try:
            obj = llm.generate_json(SYSTEM, p, temperature=0.0, model="verifier")
            if isinstance(obj, dict):
                for r in obj.get("rules", []) or []:
                    if isinstance(r, dict):
                        r.setdefault("source_text", "")
                        r["title"] = r.get("title") or str(r.get("rule_id", ""))
                        if r.get("category") not in ("PII", "SPII", "CPII", "OTHER"):
                            r["category"] = "OTHER"
            return _validate(obj)
        except LLMUnavailable:
            raise
        except (ExtractionError, LLMError) as e:
            last = str(e)[:800]
            log.warning("check extraction attempt %s failed: %s", attempt, last)
    raise ExtractionError(last)


def _require_trusted(llm: LLMClient) -> None:
    from ..config import settings
    from ..llm import ChainClient, verifier_model_of

    if isinstance(llm, ChainClient):
        return  # the chain itself only tries trusted check models
    key = f"{getattr(llm, 'name', '')}:{verifier_model_of(llm)}"
    if key not in settings.check_models:
        raise LLMUnavailable(f"{key} is not a trusted check model (CHECK_MODELS: {', '.join(settings.check_models)})")


def extract_check(llm: LLMClient, parsed: ParsedPolicy) -> PolicyIR:
    """A second, independent extraction by a trusted check model, in the same rule format (no feedback, no hints).

    Long documents are split into batches of rule IDs, each with the whole document, and the parts are merged.
    Missing rules then show up in the gate 3 comparison like any other difference.
    """
    _require_trusted(llm)
    base_chars = len(SYSTEM) + len(CHECK_PROMPT) + len(parsed.text) + len(BATCH_SCOPE)
    batches = check_batches(parsed, base_chars)
    parts: list[PolicyIR] = []
    for k, ids in enumerate(batches, 1):
        scope = BATCH_SCOPE.format(ids=", ".join(ids)) if ids else ""
        prompt = CHECK_PROMPT.format(doc=parsed.text, scope=scope)
        path = _cache_path(llm, prompt)
        cached = path is not None and path.exists()
        part = _cached_check(llm, prompt)
        parts.append(part)
        if ids:
            got = {r.rule_id for r in part.rules} | set(part.ignored_ids)
            source = "cache" if cached else getattr(llm, "last_model", "?")  # last_model is the latest live call
            log.info("check batch %s/%s from %s: asked %s IDs, returned %s rules + %s set aside, missing %s",
                     k, len(batches), source, len(ids), len(part.rules),
                     len(part.ignored_ids), sorted(set(ids) - got) or "none")
    return parts[0] if len(parts) == 1 else merge_parts(parts, batches)


def _cache_dir():
    from ..config import settings

    return settings.data_dir / "check_cache"


def _extract_cache_dir():
    from ..config import settings

    return settings.data_dir / "extract_cache"


def _cache_file(folder, parts: list[str]):
    import hashlib

    key = hashlib.sha256(chr(10).join(parts).encode()).hexdigest()[:32]
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def _read_cached(path) -> PolicyIR | None:
    if path is None or not path.exists():
        return None
    try:
        return PolicyIR.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def _write_cached(path, ir: PolicyIR) -> None:
    if path is None:
        return
    try:
        path.write_text(ir.model_dump_json(), encoding="utf-8")
    except OSError:
        pass  # the cache only saves quota; a read-only disk must not fail the compile


def _cache_path(llm: LLMClient, prompt: str):
    """Completed check batches are kept by a hash of the trusted models, the instructions and the exact prompt
    (document + batch IDs), so a retry after a rate limit only runs the batches that did not finish."""
    from ..config import settings

    if getattr(llm, "name", "") == "mock" or not settings.check_cache:
        return None
    return _cache_file(_cache_dir(), [",".join(settings.check_models), SYSTEM, prompt])


def _cached_check(llm: LLMClient, prompt: str) -> PolicyIR:
    path = _cache_path(llm, prompt)
    ir = _read_cached(path)
    if ir is not None:
        log.info("check batch reused from cache (%s)", path.name)
        return ir
    ir = _check_once(llm, prompt)
    _write_cached(path, ir)
    return ir


def _extract_cache_path(llm: LLMClient, prompt: str, temperature: float):
    """A main-extraction answer is kept by a hash of the providers and their main models, the instructions, the exact
    prompt (document, variant, feedback) and the temperature. Only answers that passed validation are stored."""
    from ..config import settings

    if getattr(llm, "name", "") == "mock" or not settings.extract_cache:
        return None
    parts = [",".join(settings.main_models()), SYSTEM, prompt, f"t={temperature}"]
    return _cache_file(_extract_cache_dir(), parts)


def merge_parts(parts: list[PolicyIR], batches: list[list[str]]) -> PolicyIR:
    """Join batch answers: each batch keeps only its own IDs; clashing element ids are renamed."""
    elements: dict[str, Element] = {}
    rules: list[Rule] = []
    ignored: list[str] = []
    for k, (ir, ids) in enumerate(zip(parts, batches)):
        want = set(ids)
        els = ir.element_map()
        rename: dict[str, str] = {}
        for r in ir.rules:
            if r.rule_id not in want or r.rule_id in {x.rule_id for x in rules}:
                continue
            for c in r.all_of:
                for eid in c:
                    if eid in rename:
                        continue
                    el = els[eid]
                    if eid in elements and _el_sig(elements[eid]) != _el_sig(el):
                        new_id = f"{eid}_b{k + 1}"
                        rename[eid] = new_id
                        elements[new_id] = el.model_copy(update={"id": new_id})
                    else:
                        rename[eid] = eid
                        elements.setdefault(eid, el)
            rules.append(r.model_copy(update={"all_of": [[rename[e] for e in c] for c in r.all_of]}))
        ignored += [i for i in ir.ignored_ids if i in want and i not in ignored]
    first = parts[0]
    return PolicyIR(
        policy_id=first.policy_id, policy_name=first.policy_name, version=first.version,
        decision_priority=first.decision_priority, default_decision=first.default_decision,
        exception_decision=first.exception_decision, elements=list(elements.values()), rules=rules,
        ignored_ids=ignored,
    )


# ---------------------------------------------------------------------------- agreement vote
def _el_sig(el: Element) -> tuple:
    """Two runs name the same concept differently, so compare what the element detects, not its id.

    Elements with detector types are compared by those types. Elements matched only by column name
    are compared by their label words (e.g. "Employee ID" vs "employee identifier" -> {employee}).
    """
    types = frozenset(t.value for t in el.entity_types)
    if types:
        key: frozenset = types
    else:
        words = {w for w in re.findall(r"[a-z]+", el.label.lower()) if w not in _STOP}
        key = frozenset(words or el.field_aliases[:1])
    return (el.scope, key, el.min_distinct if el.scope == "free_text" else 1)


_STOP = {"id", "identifier", "number", "no", "details", "detail", "information", "info", "data", "the", "of", "and", "or", "a"}


def _rule_sig(r: Rule, els: dict[str, Element]) -> tuple:
    clauses = frozenset(frozenset(_el_sig(els[e]) for e in c if e in els) for c in r.all_of)
    return (r.decision, clauses)


@dataclass
class VoteReport:
    runs: int
    unanimous: list[str] = field(default_factory=list)
    majority: list[str] = field(default_factory=list)
    resolved_strict: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    dropped_ignored: list[str] = field(default_factory=list)  # set-aside IDs not in the document
    disagreements: dict[str, list[str]] = field(default_factory=dict)


def _strictness(r: Rule) -> tuple:
    # higher decision first, then fewer clauses (fires more often), then more elements
    return (SEVERITY.get(r.decision, 0), -len(r.all_of), sum(len(c) for c in r.all_of))


def _describe(r: Rule) -> str:
    return f"{r.decision} when " + " AND ".join("(" + " OR ".join(c) + ")" for c in r.all_of)


def vote(irs: list[PolicyIR], source_ids: set[str], known_ids: set[str] | None = None) -> tuple[PolicyIR, VoteReport]:
    """Majority vote per rule across extraction runs; unresolved ties take the strictest reading.

    ``known_ids`` are the IDs the document really has: a set-aside ID outside them was made up by a run (e.g. R-01..R-10
    listed for a policy numbered DP-/PII-) and is dropped, so only real IDs are recorded as "not a rule"."""
    rep = VoteReport(runs=len(irs))
    all_ids: list[str] = []
    for ir in irs:
        for r in ir.rules:
            if r.rule_id not in all_ids:
                all_ids.append(r.rule_id)

    chosen: list[tuple[Rule, PolicyIR]] = []
    for rid in all_ids:
        cands = [(r, ir) for ir in irs for r in ir.rules if r.rule_id == rid]
        if len(cands) * 2 <= len(irs) and rid not in source_ids:
            rep.dropped.append(rid)  # seen in a minority of runs and not in the document
            continue
        sigs = [_rule_sig(r, ir.element_map()) for r, ir in cands]
        counts = Counter(sigs)
        top, n = counts.most_common(1)[0]
        tie = sum(1 for c in counts.values() if c == n) > 1
        if n == len(irs) and len(counts) == 1:
            rep.unanimous.append(rid)
            pick = cands[sigs.index(top)]
        elif n * 2 > len(irs) and not tie:
            rep.majority.append(rid)
            pick = cands[sigs.index(top)]
            rep.disagreements[rid] = [_describe(r) for r, _ in cands]
        else:
            rep.resolved_strict.append(rid)
            pick = max(cands, key=lambda c: _strictness(c[0]))
            rep.disagreements[rid] = [_describe(r) for r, _ in cands]
        chosen.append(pick)

    # merge the element catalogue; rename on conflicting definitions
    elements: dict[str, Element] = {}
    rules: list[Rule] = []
    for r, ir in chosen:
        els = ir.element_map()
        rename: dict[str, str] = {}
        for c in r.all_of:
            for eid in c:
                el = els[eid]
                if eid in elements and _el_sig(elements[eid]) != _el_sig(el):
                    k = 2
                    while f"{eid}_{k}" in elements and _el_sig(elements[f"{eid}_{k}"]) != _el_sig(el):
                        k += 1
                    new_id = f"{eid}_{k}"
                    rename[eid] = new_id
                    if new_id not in elements:
                        elements[new_id] = el.model_copy(update={"id": new_id})
                elif eid in elements:
                    merged = list(dict.fromkeys(elements[eid].field_aliases + el.field_aliases))
                    elements[eid] = elements[eid].model_copy(update={"field_aliases": merged})
                else:
                    elements[eid] = el
        rules.append(r.model_copy(update={"all_of": [[rename.get(e, e) for e in c] for c in r.all_of]}))

    base = irs[0]
    meta = Counter(json.dumps([ir.policy_id, ir.decision_priority, ir.default_decision]) for ir in irs).most_common(1)[0][0]
    pid, prio, default = json.loads(meta)
    ignored = sorted({i for ir in irs for i in ir.ignored_ids} - {r.rule_id for r in rules})
    if known_ids:
        rep.dropped_ignored = [i for i in ignored if i not in known_ids]
        ignored = [i for i in ignored if i in known_ids]
    merged = PolicyIR(
        policy_id=pid, policy_name=base.policy_name, version=base.version, decision_priority=prio,
        default_decision=default, exception_decision=base.exception_decision,
        elements=list(elements.values()), rules=rules, ignored_ids=ignored,
        remediation_methods=base.remediation_methods,
    )
    return merged, rep
