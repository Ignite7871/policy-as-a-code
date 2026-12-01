"""Deterministic rule evaluation. No LLM is involved here: same input, same verdict."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import polars as pl

from ..detect import ner
from ..detect.detector import DatasetProfile, present_expr
from ..detect.patterns import COMPILED, CONTEXT, LEXICON, luhn_ok
from ..policy.schema import Element, PolicyIR


def _element_expr(el: Element, el_cols: dict[str, list[str]], flag_cols: set[str]) -> pl.Expr:
    if el.scope == "free_text":
        parts = [pl.col(f"ft__{t.value}").cast(pl.Int32) for t in el.entity_types if f"ft__{t.value}" in flag_cols]
        if not parts:
            return pl.lit(False)
        return pl.sum_horizontal(parts) >= el.min_distinct
    parts = [present_expr(c) for c in el_cols.get(el.id, [])]
    parts += [pl.col(f"any__{t.value}") for t in el.entity_types if f"any__{t.value}" in flag_cols]
    return pl.any_horizontal(parts) if parts else pl.lit(False)


def evaluate(df: pl.DataFrame, flags: pl.DataFrame, profile: DatasetProfile, ir: PolicyIR) -> pl.DataFrame:
    """Return one row per record: ``triggered`` (list of rule IDs) and ``decision``."""
    frame = pl.concat([df, flags], how="horizontal") if flags.width else df
    flag_cols = set(flags.columns)
    el_cols = profile.element_columns()
    el_exprs = {el.id: _element_expr(el, el_cols, flag_cols) for el in ir.elements}

    fired: dict[str, pl.Expr] = {}
    for r in ir.rules:
        clauses = [pl.any_horizontal([el_exprs[e] for e in clause if e in el_exprs] or [pl.lit(False)]) for clause in r.all_of]
        fired[r.rule_id] = pl.all_horizontal(clauses) if clauses else pl.lit(False)

    triggered = (
        pl.concat_list([pl.when(f).then(pl.lit(rid)).otherwise(pl.lit(None, dtype=pl.Utf8)) for rid, f in fired.items()])
        .list.drop_nulls()
        if fired
        else pl.lit([], dtype=pl.List(pl.Utf8))
    )

    decision = pl.lit(ir.default_decision)
    # Build from lowest priority to highest so the highest priority wins.
    for d in reversed([p for p in ir.decision_priority if p != ir.default_decision]):
        ids = [r.rule_id for r in ir.rules if r.decision == d]
        if ids:
            decision = pl.when(pl.any_horizontal([fired[i] for i in ids])).then(pl.lit(d)).otherwise(decision)

    return frame.select(triggered.alias("triggered"), decision.alias("decision"))


# ---------------------------------------------------------------------------- exceptions
@dataclass
class ExceptionEntry:
    record_id: str
    rule_ids: list[str]  # ["*"] covers every rule
    expires_on: str  # ISO date
    approval_ref: str

    def valid_on(self, day: dt.date) -> bool:
        try:
            return dt.date.fromisoformat(self.expires_on) >= day
        except ValueError:
            return False


def exception_for(record_id: str, block_rules: list[str], entries: dict[str, list[ExceptionEntry]], day: dt.date) -> ExceptionEntry | None:
    """An exception applies only if valid entries cover every BLOCK rule that fired."""
    cands = [e for e in entries.get(str(record_id), []) if e.valid_on(day)]
    if not cands:
        return None
    covered: set[str] = set()
    wildcard = None
    for e in cands:
        if "*" in e.rule_ids:
            wildcard = e
        covered |= set(e.rule_ids)
    if wildcard:
        return wildcard
    if set(block_rules) <= covered:
        return cands[0]
    return None


# ---------------------------------------------------------------------------- explanations
def _value_hits(value: str, types: list[str], free_text: bool, use_ner: bool) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    for t in types:
        pat = COMPILED.get(t)
        if t == "PERSON_NAME" and free_text and use_ner:
            for s, e in ner.person_spans([value]).get(value, []):
                hits.append((t, value[s:e]))
            continue
        if pat is None:
            continue
        if not free_text and (t in LEXICON or t in CONTEXT):
            continue
        for m in pat.finditer(value):
            if t == "PAYMENT_CARD" and not luhn_ok(m.group(0)):
                continue
            hits.append((t, m.group(0)))
    return hits


def explain_record(row: dict, triggered: list[str], profile: DatasetProfile, ir: PolicyIR, use_ner: bool) -> list[dict]:
    """Plain-English evidence for each rule that fired on one record."""
    el_map = ir.element_map()
    el_cols = profile.element_columns()
    free = set(profile.free_text_columns)
    rules = {r.rule_id: r for r in ir.rules}
    out = []
    for rid in triggered:
        r = rules.get(rid)
        if not r:
            continue
        clauses = []
        for clause in r.all_of:
            found = []
            for eid in clause:
                el = el_map.get(eid)
                if not el:
                    continue
                types = [t.value for t in el.entity_types]
                if el.scope != "free_text":
                    for c in el_cols.get(eid, []):
                        v = row.get(c)
                        if v is not None and str(v).strip() and not str(v).startswith(("tok_", "msk_", "gen_")):
                            found.append(f"{el.label}: column '{c}' has a value")
                for c in profile.scan_columns:
                    v = row.get(c)
                    if v is None or not str(v).strip():
                        continue
                    hits = _value_hits(str(v), types, c in free, use_ner)
                    if el.scope == "free_text" and c not in free:
                        continue
                    for t, txt in hits[:3]:
                        found.append(f"{el.label}: {t.replace('_', ' ').lower()} found in '{c}'")
            clauses.append(sorted(set(found)))
        out.append({
            "rule_id": rid, "title": r.title, "category": r.category, "decision": r.decision,
            "qualifier": r.qualifier, "source_text": r.source_text, "evidence": clauses,
        })
    return out
