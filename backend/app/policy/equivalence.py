"""Exact comparison of two independently extracted rule sets (Gate 3).

Two models name elements differently ("employee_id" vs "employee_number") and may split one data type into
several elements or merge several into one. So each element is first reduced to the *atoms* it stands for:

* an element with detector types stands for those types (an element is present when ANY of its types is),
* an element matched only by column name stands for a concept, matched across the two rule sets by a shared
  field name or a shared label word,
* a free-text element stands for "free text with at least k identifiers".

A rule is then a boolean function over atoms, and two rules are compared on every combination of atoms.
That gives an exact yes or no, and a counterexample when they differ, instead of an LLM judge's opinion.
"""
from __future__ import annotations

import itertools
import random
import re
from dataclasses import dataclass, field

from .schema import Element, PolicyIR, Rule

EXHAUSTIVE_MAX = 14  # 2**14 = 16,384 combinations per rule; larger rules use a deterministic sample
SAMPLE_SIZE = 20_000

_STOP = {
    "id", "identifier", "identifiers", "number", "no", "num", "details", "detail", "information", "info", "data",
    "the", "of", "and", "or", "a", "an", "record", "records", "code", "ref", "reference", "value", "field",
    "personal", "name", "date", "type", "status",
}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", s.lower()) if w not in _STOP and len(w) > 2}


class _UnionFind:
    def __init__(self):
        self.parent: dict = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


@dataclass
class Atoms:
    """Maps (side, element id) to the atoms the element stands for, plus readable atom names."""

    of: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)
    label: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def build_atoms(a: PolicyIR, b: PolicyIR) -> Atoms:
    out = Atoms()
    untyped: list[tuple[str, Element]] = []
    for side, ir in (("a", a), ("b", b)):
        for el in ir.elements:
            if el.scope == "free_text":
                atom = f"free_text>={el.min_distinct}"
                out.of[(side, el.id)] = frozenset([atom])
                out.label[atom] = (f"free text with {el.min_distinct}+ kinds of identifier" if el.min_distinct > 1
                                   else "free text with an identifier")
            elif el.entity_types:
                types = frozenset(t.value for t in el.entity_types)
                out.of[(side, el.id)] = types
                for t in types:
                    out.label.setdefault(t, t.replace("_", " ").lower())
            else:
                untyped.append((side, el))

    # Column-name-only concepts: the same concept if the two elements share a field name or a label word.
    # Only elements from different rule sets are joined, so one model's two concepts are never merged by name alone.
    uf = _UnionFind()
    keys = {(s, el.id): (set(el.field_aliases) | {el.id}, _words(el.label) | _words(el.id)) for s, el in untyped}
    for (s1, e1), (s2, e2) in itertools.combinations(untyped, 2):
        if s1 == s2:
            continue
        al1, w1 = keys[(s1, e1.id)]
        al2, w2 = keys[(s2, e2.id)]
        # label words must not be a loose overlap: "location history" and "work location" share a word but are
        # different concepts. Join when the field names overlap, or when one label's words contain the other's.
        # STOPGAP (2026-11-27): a bare label such as "Location" would still join "Work location". The proper fix is
        # to link column-only concepts by type and vocabulary (vocab.py), not by label words; that needs the
        # concept types held back until a held-out policy set exists. See README "Known limits".
        if al1 & al2 or (w1 and w2 and (w1 <= w2 or w2 <= w1)):
            uf.union((s1, e1.id), (s2, e2.id))
    for s, el in untyped:
        root = uf.find((s, el.id))
        atom = f"concept:{root[0]}:{root[1]}"
        out.of[(s, el.id)] = frozenset([atom])
        out.label.setdefault(atom, el.label.lower())

    # An element with detector types ALSO matches its column names. When one of those names is a column-only
    # concept on the other side ("supervisor_name" typed as any person's name vs. the supervisor_name column only),
    # the typed element stands for that concept too, so it is correctly seen as the broader reading.
    # Only exact field names link here: label words are too loose next to a detector type. And only when the type
    # fits the element's own name: "visit_timestamp" typed as a date of birth is a wrong type, not a broader
    # reading, so it must stay a plain difference (and fail the gate).
    from .vocab import type_fits

    by_alias: dict[tuple[str, str], str] = {}
    for s, el in untyped:
        for alias in set(el.field_aliases) | {el.id}:
            by_alias[(s, alias)] = next(iter(out.of[(s, el.id)]))
    for side, ir in (("a", a), ("b", b)):
        other = "b" if side == "a" else "a"
        for el in ir.elements:
            if el.scope == "free_text" or not el.entity_types:
                continue
            types = [t.value for t in el.entity_types]
            # the linking column name itself must fit the type: "supervisor_name" fits a person name, while
            # "visit_timestamp" never fits a date of birth, whatever the element's label says
            linked = {by_alias[(other, x)] for x in set(el.field_aliases) | {el.id}
                      if (other, x) in by_alias and any(type_fits(t, x) for t in types)}
            if linked:
                out.of[(side, el.id)] = out.of[(side, el.id)] | frozenset(linked)
    return out


def _fires(rule: Rule, side: str, atoms: Atoms, present: set[str]) -> bool:
    for clause in rule.all_of:
        if not any(atoms.of.get((side, e), frozenset()) & present for e in clause):
            return False
    return True


def _rule_atoms(rule: Rule, side: str, atoms: Atoms) -> set[str]:
    return {x for c in rule.all_of for e in c for x in atoms.of.get((side, e), frozenset())}


def _assignments(names: list[str]):
    n = len(names)
    if n <= EXHAUSTIVE_MAX:
        for bits in range(1 << n):
            yield {names[i] for i in range(n) if bits >> i & 1}
        return
    # Too many atoms to try every combination: the cases that decide AND vs OR first, then a fixed random sample.
    yield set()
    yield set(names)
    for x in names:
        yield {x}
        yield set(names) - {x}
    rng = random.Random(20261127)
    for _ in range(SAMPLE_SIZE):
        yield {x for x in names if rng.random() < 0.5}


@dataclass
class RuleDiff:
    rule_id: str
    problem: str
    kind: str = "different"  # "check_broader" | "main_broader" | "different" | "decision"
    example: str = ""  # an input on which the two readings differ
    main_logic: str = ""
    check_logic: str = ""
    main_clauses: int = 0  # number of AND conditions in each reading
    check_clauses: int = 0


@dataclass
class Comparison:
    compared: int = 0
    identical: list[str] = field(default_factory=list)
    diffs: list[RuleDiff] = field(default_factory=list)
    only_main: list[str] = field(default_factory=list)
    only_check: list[str] = field(default_factory=list)
    policy_diffs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    combinations: int = 0


def _describe(present: set[str], atoms: Atoms) -> str:
    if not present:
        return "with no personal data present"
    return "with only " + " + ".join(sorted(atoms.label.get(x, x) for x in present)) + " present"


def compare(main: PolicyIR, check: PolicyIR) -> Comparison:
    """Compare the published candidate (``main``) with an independent extraction (``check``)."""
    atoms = build_atoms(main, check)
    res = Comparison()
    if [d for d in main.decision_priority] != [d for d in check.decision_priority]:
        res.policy_diffs.append(f"decision priority differs: {' > '.join(main.decision_priority)} vs "
                                f"{' > '.join(check.decision_priority)}")
    if main.default_decision != check.default_decision:
        res.policy_diffs.append(f"default decision differs: {main.default_decision} vs {check.default_decision}")

    a_rules = {r.rule_id: r for r in main.rules}
    b_rules = {r.rule_id: r for r in check.rules}
    res.only_main = sorted(set(a_rules) - set(b_rules))
    res.only_check = sorted(set(b_rules) - set(a_rules))

    for rid in [r.rule_id for r in main.rules if r.rule_id in b_rules]:
        ra, rb = a_rules[rid], b_rules[rid]
        res.compared += 1
        if ra.decision != rb.decision:
            res.diffs.append(RuleDiff(rid, f"decision differs: {ra.decision} vs {rb.decision} from the check model",
                                      kind="decision"))
            continue
        names = sorted(_rule_atoms(ra, "a", atoms) | _rule_atoms(rb, "b", atoms))
        only_a = only_b = None  # first input on which only one reading fires
        for present in _assignments(names):
            res.combinations += 1
            fa, fb = _fires(ra, "a", atoms, present), _fires(rb, "b", atoms, present)
            if fa and not fb and only_a is None:
                only_a = set(present)
            elif fb and not fa and only_b is None:
                only_b = set(present)
            if only_a is not None and only_b is not None:
                break
        sampled = len(names) > EXHAUSTIVE_MAX
        if sampled:
            res.warnings.append(f"{rid}: {len(names)} data types, checked on a sample of combinations")
        if only_a is None and only_b is None:
            res.identical.append(rid)
            continue
        ma, mb = _cnf(ra, "a", atoms), _cnf(rb, "b", atoms)
        logic = f"(rules: {ma}; check: {mb})"
        if only_b is None:  # on every combination, wherever the check reading fires the rules fire too
            kind, ex = "main_broader", _describe(only_a, atoms)
            text = f"{ex}, the rules fire but the check model's reading does not {logic}"
        elif only_a is None:  # wherever the rules fire, the check reading fires too
            kind, ex = "check_broader", _describe(only_b, atoms)
            text = f"{ex}, the rules do not fire but the check model's reading does {logic}"
        else:
            kind, ex = "different", _describe(only_a, atoms)
            text = (f"the readings differ both ways: {ex}, only the rules fire; {_describe(only_b, atoms)}, "
                    f"only the check model's reading does {logic}")
        if sampled:
            kind = "different"  # a sample cannot prove that one reading contains the other
        res.diffs.append(RuleDiff(rid, text, kind=kind, example=ex, main_logic=ma, check_logic=mb,
                                  main_clauses=len(ra.all_of), check_clauses=len(rb.all_of)))

    # Free-text elements: the same threshold can still list different identifier kinds. Report, do not fail.
    def ft_types(ir: PolicyIR) -> dict[int, set[str]]:
        out: dict[int, set[str]] = {}
        for el in ir.elements:
            if el.scope == "free_text":
                out.setdefault(el.min_distinct, set()).update(t.value for t in el.entity_types)
        return out

    fa_, fb_ = ft_types(main), ft_types(check)
    for k in sorted(set(fa_) & set(fb_)):
        if fa_[k] != fb_[k]:
            extra, missing = sorted(fa_[k] - fb_[k]), sorted(fb_[k] - fa_[k])
            bits = []
            if extra:
                bits.append("only the rules count " + ", ".join(t.lower() for t in extra))
            if missing:
                bits.append("only the check model counts " + ", ".join(t.lower() for t in missing))
            res.warnings.append(f"free-text identifiers ({k}+): " + "; ".join(bits))
    return res


def _cnf(rule: Rule, side: str, atoms: Atoms) -> str:
    clauses = []
    for c in rule.all_of:
        names = sorted({atoms.label.get(x, x) for e in c for x in atoms.of.get((side, e), frozenset())})
        clauses.append(names[0] if len(names) == 1 else "(" + " OR ".join(names) + ")")
    return " AND ".join(clauses) or "nothing"


def adopt_check_rules(main: PolicyIR, check: PolicyIR, rule_ids: list[str]) -> PolicyIR:
    """Replace the logic of ``rule_ids`` in ``main`` with the check model's reading.

    Check elements are mapped onto main elements that stand for the same atoms (so main's fuller field names are
    kept); anything new is added under an unused id. Rule text, category and remediation stay as extracted.
    """
    if not rule_ids:
        return main
    atoms = build_atoms(main, check)
    by_atoms: dict[tuple, str] = {}
    for el in main.elements:
        by_atoms.setdefault((el.scope, atoms.of[("a", el.id)]), el.id)
    elements = list(main.elements)
    used = {el.id for el in elements}
    check_els = check.element_map()
    check_rules = {r.rule_id: r for r in check.rules}
    rules = []
    for r in main.rules:
        if r.rule_id not in rule_ids or r.rule_id not in check_rules:
            rules.append(r)
            continue
        new_all_of = []
        for clause in check_rules[r.rule_id].all_of:
            out = []
            for eid in clause:
                el = check_els[eid]
                key = (el.scope, atoms.of[("b", eid)])
                if key not in by_atoms:
                    nid, k = eid, 2
                    while nid in used:
                        nid, k = f"{eid}_{k}", k + 1
                    elements.append(el.model_copy(update={"id": nid}))
                    used.add(nid)
                    by_atoms[key] = nid
                if by_atoms[key] not in out:
                    out.append(by_atoms[key])
            new_all_of.append(out)
        rules.append(r.model_copy(update={"all_of": new_all_of}))
    return main.model_copy(update={"elements": elements, "rules": rules})
