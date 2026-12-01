"""Column profiling (what does each column hold?) and vectorised PII detection."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import polars as pl
from rapidfuzz import fuzz

from ..policy.schema import PolicyIR, normalise_name
from . import ner
from .patterns import ALIAS_ONLY, ALL_PATTERNS, CONTEXT, FREE_TEXT_NAMES, ID_COLUMN_NAMES, LEXICON, STRONG, luhn_ok

# "?" is the usual missing-value marker in public research data (e.g. UCI); "unknown/invalid" in hospital data.
EMPTY_VALUES = ["", "?", "n/a", "na", "none", "null", "nan", "-", "--", "unknown", "unknown/invalid", "not provided",
                "not applicable", "nil"]
REMEDIATED = r"^(?:tok_|msk_|gen_)"
BENIGN_TOKENS = {
    "customer", "cust", "user", "client", "employee", "emp", "personal", "primary", "contact", "current", "applicant",
    "patient", "staff", "member", "home", "main", "work", "the", "of", "c",
}


def present_expr(col: str) -> pl.Expr:
    """True where the column holds a real value (not empty, not already remediated)."""
    s = pl.col(col).cast(pl.Utf8).str.strip_chars()
    return (
        s.is_not_null()
        & ~s.str.to_lowercase().is_in(EMPTY_VALUES)
        & ~s.str.contains(REMEDIATED)
    ).fill_null(False)


@dataclass
class ColumnInfo:
    name: str
    dtype: str
    free_text: bool = False
    is_id: bool = False
    inferred_types: list[str] = field(default_factory=list)
    elements: dict[str, str] = field(default_factory=dict)  # element_id -> reason


@dataclass
class DatasetProfile:
    columns: list[ColumnInfo]
    id_column: str | None

    @property
    def free_text_columns(self) -> list[str]:
        return [c.name for c in self.columns if c.free_text]

    @property
    def scan_columns(self) -> list[str]:
        return [c.name for c in self.columns if not c.is_id]

    def element_columns(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for c in self.columns:
            for e in c.elements:
                out.setdefault(e, []).append(c.name)
        return out

    def to_dict(self) -> dict:
        return {"id_column": self.id_column, "columns": [asdict(c) for c in self.columns]}

    @classmethod
    def from_dict(cls, d: dict) -> "DatasetProfile":
        return cls(columns=[ColumnInfo(**c) for c in d["columns"]], id_column=d.get("id_column"))


def _alias_match(col: str, alias: str) -> str | None:
    if col == alias:
        return "exact name"
    if col.replace("_", "") == alias.replace("_", ""):
        return "same name without underscores"
    toks = [t for t in col.split("_") if t not in BENIGN_TOKENS]
    if toks and "_".join(toks) == alias:
        return f"name matches '{alias}'"
    if len(alias) >= 6 and len(col) >= 6 and fuzz.ratio(col, alias) >= 92:
        return f"close spelling of '{alias}'"
    # alias appears as whole tokens inside the column name, e.g. "belief" in "religious_belief"
    a_toks = alias.split("_")
    c_toks = col.split("_")
    if (len(a_toks) > 1 or alias not in AMBIGUOUS_TOKENS) and len(c_toks) > len(a_toks):
        for i in range(len(c_toks) - len(a_toks) + 1):
            if c_toks[i : i + len(a_toks)] == a_toks:
                return f"column name contains '{alias}'"
    return None


NAME_HINTS: dict[str, set[str]] = {
    "HEALTH": {"medical", "health", "diagnosis", "diagnoses", "illness", "disability", "disabilities", "medication",
               "treatment", "therapy", "psychiatric", "clinical", "symptoms", "allergies", "allergy"},
    "BIOMETRIC_GENETIC": {"biometric", "biometrics", "fingerprint", "fingerprints", "faceprint", "iris", "retina",
                          "dna", "genetic", "genome", "voiceprint"},
    "RELIGION": {"religion", "religious", "faith", "belief", "beliefs", "worship"},
    "ETHNICITY": {"ethnicity", "ethnic", "race", "racial"},
    "POLITICAL_OPINION": {"political", "politics", "voting"},
    "TRADE_UNION": {"union", "unionised", "unionized"},
    "SEXUAL_ORIENTATION": {"orientation", "sexuality", "lgbt", "lgbtq"},
    "CRIMINAL_RECORD": {"criminal", "conviction", "convictions", "offence", "offences", "offense", "arrest"},
    "IMMIGRATION_STATUS": {"visa", "immigration", "asylum", "refugee"},
    "FINANCIAL_HARDSHIP": {"debt", "arrears", "insolvency", "bankruptcy", "hardship"},
    "DATE_OF_BIRTH": {"dob", "birthdate", "birthday"},
    "GENDER": {"gender", "sex"},
}

AMBIGUOUS_TOKENS = {
    "address", "name", "id", "number", "code", "date", "status", "type", "record", "history", "location", "time",
    "role", "reference", "user", "account", "event", "details", "city", "street", "employer", "organisation",
    "department", "domain", "race", "sex", "orientation", "treatment", "conviction",
}


def _is_free_text(name: str, s: pl.Series) -> bool:
    if name in FREE_TEXT_NAMES or any(t in FREE_TEXT_NAMES for t in name.split("_")):
        return s.dtype == pl.Utf8
    if s.dtype != pl.Utf8:
        return False
    vals = s.drop_nulls()
    if vals.len() == 0:
        return False
    lens = vals.str.len_chars()
    words = vals.str.count_matches(r"\s+")
    return bool(lens.mean() >= 25 and (words >= 3).mean() >= 0.4)


def _holds_person_names(n: str, s: pl.Series) -> bool:
    """Short values that are mostly people's names: titled names anywhere, or spaCy PERSON in a "...name" column."""
    if s.dtype != pl.Utf8:
        return False
    vals = s.drop_nulls().str.strip_chars()
    vals = vals.filter(vals.str.len_chars() > 0).head(300)
    if vals.len() < 3 or vals.str.len_chars().median() > 60:
        return False
    if vals.str.contains(CONTEXT["PERSON_NAME"]).mean() >= 0.6:
        return True
    toks = set(n.split("_"))
    if toks & {"name", "names", "fullname", "surname", "forename", "forenames"}:
        spans = ner.person_spans(vals.to_list())
        covered = [bool(spans.get(v)) and sum(e - b for b, e in spans[v]) >= 0.5 * len(v) for v in vals.to_list()]
        return sum(covered) / len(covered) >= 0.6
    return False


def profile_dataset(sample: pl.DataFrame, ir: PolicyIR) -> DatasetProfile:
    cols: list[ColumnInfo] = []
    id_col: str | None = None
    for name in sample.columns:
        s = sample[name]
        n = normalise_name(name)
        info = ColumnInfo(name=name, dtype=str(s.dtype))
        if id_col is None and n in ID_COLUMN_NAMES:
            info.is_id = True
            id_col = name
            cols.append(info)
            continue
        info.free_text = _is_free_text(n, s)
        if _holds_person_names(n, s):
            # a column of names ("Allen, Miss. Elisabeth Walton") is an identity column, not free text
            info.free_text = False
            info.inferred_types.append("PERSON_NAME")

        # value-based inference: does the column consistently hold one entity type?
        vals = s.cast(pl.Utf8).drop_nulls().head(500)
        if vals.len() and not info.free_text:
            for t, pat in STRONG.items():
                if t in info.inferred_types:
                    continue
                hits = vals.str.contains(pat)
                if t == "PAYMENT_CARD":
                    hits = pl.Series([bool(h) and luhn_ok(v) for h, v in zip(hits, vals)])
                if hits.mean() >= 0.6:
                    info.inferred_types.append(t)

        # column-name hints: a column called "medical_history" holds health data whatever its values look like
        toks = set(n.split("_"))
        for t, words in NAME_HINTS.items():
            if toks & words and t not in info.inferred_types:
                info.inferred_types.append(t)

        for el in ir.elements:
            if el.scope == "free_text":
                continue
            for alias in el.field_aliases:
                why = _alias_match(n, alias)
                if why:
                    info.elements[el.id] = why
                    break
            else:
                common = set(info.inferred_types) & {t.value for t in el.entity_types}
                if common:
                    info.elements[el.id] = f"values look like {sorted(common)[0].lower().replace('_', ' ')}"
        cols.append(info)
    return DatasetProfile(columns=cols, id_column=id_col)


def needed_types(ir: PolicyIR) -> tuple[set[str], set[str]]:
    """Entity types the policy needs anywhere in a record, and inside free text."""
    any_t: set[str] = set()
    ft_t: set[str] = set()
    for el in ir.elements:
        ts = {t.value for t in el.entity_types} - ALIAS_ONLY
        if el.scope == "free_text":
            ft_t |= ts
        else:
            any_t |= ts
    return any_t, ft_t | any_t


def detect(df: pl.DataFrame, profile: DatasetProfile, ir: PolicyIR, *, use_ner: bool) -> pl.DataFrame:
    """Row-level entity flags: ``any__T`` (anywhere in the record) and ``ft__T`` (inside free text)."""
    any_t, ft_t = needed_types(ir)
    scan = [c for c in profile.scan_columns if c in df.columns]
    free = [c for c in profile.free_text_columns if c in df.columns]
    n = df.height
    exprs: dict[str, pl.Expr] = {}

    # Strong patterns on every column
    strong_any: dict[str, pl.Expr] = {}
    for t in sorted(any_t & STRONG.keys()):
        if t == "PAYMENT_CARD":
            continue
        parts = [pl.col(c).cast(pl.Utf8).str.contains(STRONG[t]).fill_null(False) for c in scan]
        if parts:
            strong_any[t] = pl.any_horizontal(parts)

    # Free-text patterns
    ft_exprs: dict[str, pl.Expr] = {}
    for t in sorted(ft_t):
        if t == "PAYMENT_CARD" or t == "PERSON_NAME":
            continue
        pat = ALL_PATTERNS.get(t)
        if pat and free:
            ft_exprs[t] = pl.any_horizontal([pl.col(c).str.contains(pat).fill_null(False) for c in free])

    flags = df.select(
        pl.repeat(True, n).alias("_k"),
        *[e.alias(f"strong__{t}") for t, e in strong_any.items()],
        *[e.alias(f"ft__{t}") for t, e in ft_exprs.items()],
    )

    # Payment cards: regex candidates, then Luhn on candidates only
    if "PAYMENT_CARD" in any_t | ft_t:
        card_any = [False] * n
        card_ft = [False] * n
        for c in scan:
            s = df[c].cast(pl.Utf8)
            cand = s.str.contains(STRONG["PAYMENT_CARD"]).fill_null(False)
            for i in cand.arg_true().to_list():
                if any(luhn_ok(m) for m in _card_candidates(s[i])):
                    card_any[i] = True
                    if c in free:
                        card_ft[i] = True
        flags = flags.with_columns(pl.Series("strong__PAYMENT_CARD", card_any), pl.Series("ft__PAYMENT_CARD", card_ft))

    # Person names in free text: titled names by pattern, the rest with spaCy
    if "PERSON_NAME" in ft_t:
        person = [False] * n
        if free:
            titled = df.select(pl.any_horizontal(
                [pl.col(c).cast(pl.Utf8).str.contains(CONTEXT["PERSON_NAME"]).fill_null(False) for c in free]))
            person = titled.to_series().to_list()
        if use_ner and free:
            for c in free:
                vals = df[c].cast(pl.Utf8).to_list()
                spans = ner.person_spans([v for v in vals if v])
                for i, v in enumerate(vals):
                    if v and spans.get(v):
                        person[i] = True
        flags = flags.with_columns(pl.Series("ft__PERSON_NAME", person))

    # any__T = strong match anywhere OR match inside free text
    cols = set(flags.columns)
    final = []
    for t in sorted(any_t | ft_t):
        parts = [pl.col(x) for x in (f"strong__{t}", f"ft__{t}") if x in cols]
        final.append((pl.any_horizontal(parts) if parts else pl.lit(False)).alias(f"any__{t}"))
        final.append((pl.col(f"ft__{t}") if f"ft__{t}" in cols else pl.lit(False)).alias(f"ft__{t}"))
    return flags.select(pl.col("_k"), *final).drop("_k")


def _card_candidates(text: str | None) -> list[str]:
    import re

    if not text:
        return []
    return [m.group(0) for m in re.finditer(STRONG["PAYMENT_CARD"], text)]
