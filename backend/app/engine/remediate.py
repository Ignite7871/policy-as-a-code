"""Automatic remediation of FLAG records (masking, tokenisation, generalisation, removal).

Every remediated value starts with a marker (``tok_``, ``msk_``, ``gen_``) or is a
``[TYPE]`` placeholder inside text, so the re-scan treats it as resolved.
"""
from __future__ import annotations

import hashlib
import hmac
import re

import polars as pl

from ..detect import ner
from ..detect.detector import DatasetProfile, present_expr
from ..detect.patterns import COMPILED, LEXICON, find_spans
from ..policy.schema import Element, PolicyIR


class Remediator:
    def __init__(self, secret: bytes, use_ner: bool):
        self.secret = secret
        self.use_ner = use_ner

    # ---- value-level methods
    def tokenise(self, v: str) -> str:
        return "tok_" + hmac.new(self.secret, v.encode(), hashlib.sha256).hexdigest()[:12]

    @staticmethod
    def generalise_date(v: str) -> str:
        m = re.search(r"(19|20)\d{2}", v)
        return f"gen_{m.group(0)[:3]}0s" if m else "gen_date"

    @staticmethod
    def generalise_postcode(v: str) -> str:
        m = re.match(r"\s*([A-Za-z]{1,2}\d[A-Za-z\d]?)", v)
        return f"gen_{m.group(1).upper()}" if m else "gen_area"

    @staticmethod
    def mask_email(v: str) -> str:
        user, _, dom = v.partition("@")
        return f"msk_{user[:1]}***@{dom}" if dom else "msk_***"

    @staticmethod
    def mask_tail(v: str) -> str:
        digits = re.sub(r"\D", "", v)
        return f"msk_***{digits[-3:]}" if len(digits) >= 6 else "msk_***"

    def method_for(self, el: Element) -> tuple[str, callable]:
        types = {t.value for t in el.entity_types}
        name = el.id
        if "DATE_OF_BIRTH" in types or "birth" in name or name == "dob":
            return "generalisation (date to decade)", self.generalise_date
        if types == {"POSTCODE"} or name == "postcode":
            return "generalisation (postcode to district)", self.generalise_postcode
        if "EMAIL" in types and len(types) == 1:
            return "masking (email)", self.mask_email
        if "PHONE" in types and len(types) == 1:
            return "masking (phone)", self.mask_tail
        return "tokenisation", self.tokenise

    def redact_text(self, text: str, types: list[str], lexicon_types: list[str], free_text: bool) -> str:
        if not text:
            return text
        spans = find_spans(text, types)
        for t in lexicon_types:
            spans += [(m.start(), m.end(), t) for m in COMPILED[t].finditer(text)]
        if free_text and self.use_ner and "PERSON_NAME" in types:
            spans += [(s, e, "PERSON_NAME") for s, e in ner.person_spans([text]).get(text, [])]
        if not spans:
            return text
        # merge overlapping spans so no fragment of a name stays readable
        # (e.g. spaCy finds "Kamil Prus" and the title pattern "Mr Kamil Prus")
        spans.sort()
        merged: list[list] = []
        for s, e, t in spans:
            if merged and s < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e, t])
        out, pos = [], 0
        for s, e, t in merged:
            out.append(text[pos:s])
            out.append(f"[{t}]")
            pos = e
        out.append(text[pos:])
        return "".join(out)

    # ---- frame-level
    def remediate(self, df: pl.DataFrame, triggered: list[list[str]], profile: DatasetProfile, ir: PolicyIR) -> tuple[pl.DataFrame, list[str]]:
        """Remediate rows of ``df`` (all FLAG). Returns new frame and a method summary per row."""
        rules = {r.rule_id: r for r in ir.rules}
        el_map = ir.element_map()
        el_cols = profile.element_columns()
        free = set(profile.free_text_columns)
        methods_per_row: list[set[str]] = [set() for _ in range(df.height)]
        out = df

        # 1) columns mapped to elements of the rules that fired
        for eid, cols in el_cols.items():
            el = el_map.get(eid)
            if el is None:
                continue
            mask = [any(eid in c for rid in trig for c in rules[rid].all_of) if trig else False for trig in triggered]
            if not any(mask):
                continue
            label, fn = self.method_for(el)
            for c in cols:
                if c in free:
                    continue
                present = out.select(present_expr(c)).to_series().to_list()
                vals = out[c].cast(pl.Utf8).to_list()
                new = []
                for i, v in enumerate(vals):
                    if mask[i] and present[i]:
                        new.append(fn(str(v)))
                        methods_per_row[i].add(f"{label}: {c}")
                    else:
                        new.append(v)
                out = out.with_columns(pl.Series(c, new, dtype=pl.Utf8))

        # 2) identifiers inside any other text cell (free text gets names and sensitive terms too)
        span_types = [t for t in COMPILED if t not in LEXICON] + ["PERSON_NAME"]
        lex_types = [t for t in LEXICON]
        mapped = {c for cols in el_cols.values() for c in cols}
        for c in profile.scan_columns:
            if c not in out.columns or (c in mapped and c not in free):
                continue
            vals = out[c].cast(pl.Utf8).to_list()
            new = []
            for i, v in enumerate(vals):
                if v is None:
                    new.append(v)
                    continue
                r = self.redact_text(v, span_types, lex_types if c in free else [], c in free)
                if r != v:
                    methods_per_row[i].add(f"redaction: {c}")
                new.append(r)
            out = out.with_columns(pl.Series(c, new, dtype=pl.Utf8))

        return out, ["; ".join(sorted(m)) for m in methods_per_row]
