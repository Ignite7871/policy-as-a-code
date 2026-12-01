"""Real (natural) public datasets used to test and demonstrate the scanner. No synthetic data.

Every dataset here was published for research under an open licence. Full copies are downloaded on demand
into ``datasets/raw`` (never committed); small slices for the offline tests and the website live in
``samples/datasets`` with attribution in ``samples/datasets/SOURCES.md``.

Ground truth is independent of the scanner: each column is annotated by hand from the dataset's own
documentation with the data types it holds, and the expected decision for a record is computed from those
annotations and the hand-checked rule set by a deliberately simple evaluator (``expected_decisions``).
TAB adds human span annotations of personal identifiers in real court judgments.
"""
from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from .policy.schema import SEVERITY, PolicyIR

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = Path(os.environ.get("DATASETS_DIR", ROOT / "datasets" / "raw"))
SAMPLES_DIR = ROOT / "samples" / "datasets"

# Values real datasets use for "no value". UCI uses "?", the diabetes data also "None" (not measured)
# and "Unknown/Invalid".
MISSING = {"", "?", "none", "null", "nan", "na", "n/a", "unknown", "unknown/invalid", "not available"}


@dataclass
class Spec:
    name: str
    title: str
    source: str
    licence: str
    url: str
    # column -> concepts it holds: EntityType names, or the id of a rule-set element that has no detector type
    truth: dict[str, list[str]]
    notes: str = ""
    sample_rows: int = 0
    files: list[str] = field(default_factory=list)


ADULT_COLUMNS = [
    "age", "workclass", "fnlwgt", "education", "education_num", "marital_status", "occupation", "relationship",
    "race", "sex", "capital_gain", "capital_loss", "hours_per_week", "native_country", "income",
]

DATASETS: dict[str, Spec] = {
    "titanic": Spec(
        "titanic", "Titanic passenger list (1,309 real passengers)",
        "Vanderbilt University Department of Biostatistics (titanic3)", "Public data set (hbiostat.org/data)",
        "https://hbiostat.org/data/repo/titanic3.csv",
        truth={"name": ["PERSON_NAME"], "sex": ["GENDER"], "home_dest": ["city"]},
        notes="Names are written 'Surname, Title. Forenames'; home_dest is a home town, not a postal address.",
        sample_rows=1309,
    ),
    "adult": Spec(
        "adult", "UCI Adult census income (48,842 real people, 1994 US census)",
        "Becker & Kohavi, UCI Machine Learning Repository, doi:10.24432/C5XW20", "CC BY 4.0",
        "https://archive.ics.uci.edu/static/public/2/adult.zip",
        truth={"race": ["ETHNICITY"], "sex": ["GENDER"], "occupation": ["role", "job_title"]},
        notes="No direct identifiers; race is special-category data. Missing values are '?'.",
        sample_rows=2000,
    ),
    "diabetes": Spec(
        "diabetes", "UCI Diabetes 130-US hospitals (101,766 real de-identified hospital encounters)",
        "Clore, Cios, DeShazo & Strack, UCI Machine Learning Repository, doi:10.24432/C5230J", "CC BY 4.0",
        "https://archive.ics.uci.edu/static/public/296/diabetes+130-us+hospitals+for+years+1999-2008.zip",
        truth={
            "race": ["ETHNICITY"], "gender": ["GENDER"],
            "diag_1": ["HEALTH"], "diag_2": ["HEALTH"], "diag_3": ["HEALTH"],
            "max_glu_serum": ["HEALTH"], "A1Cresult": ["HEALTH"], "insulin": ["HEALTH"],
        },
        notes="Diagnoses are ICD-9 codes (e.g. 250.83). '?' and 'None' mean missing / not measured.",
        sample_rows=2000,
    ),
}

TAB = Spec(
    "tab", "Text Anonymization Benchmark: real European Court of Human Rights judgments, human-annotated",
    "Pilán et al. 2022, Norsk Regnesentral (github.com/NorskRegnesentral/text-anonymization-benchmark)", "MIT",
    "https://raw.githubusercontent.com/NorskRegnesentral/text-anonymization-benchmark/master/echr_{split}.json",
    truth={"judgment_text": ["free_text"]},
    notes="Each mention of a person, date, place, code, organisation ... is annotated as a direct or quasi identifier.",
)

# The same 15 committed TAB judgments, one row per paragraph (text unchanged). Unlike the tabular datasets, where a
# personal-data column is filled in on every row, only some paragraphs mention a person, date or health detail, so a
# scan gives a realistic mix of PASS / FLAG / BLOCK. Website sample only: it has no per-column truth for the
# structured evaluation, which scores TAB against its span annotations instead.
TAB_PARAGRAPHS = Spec(
    "tab_paragraphs", "Court judgments, one paragraph per row (276 paragraphs of 15 real ECHR judgments)",
    TAB.source, TAB.licence, TAB.url,
    truth={"paragraph_text": ["free_text"]},
    notes="Only some paragraphs name people or give personal details. Checked against TAB's human annotations, "
          "52 of the 54 paragraphs that name a person are caught; 16 other paragraphs are also flagged for a name.",
    sample_rows=276,
)

# Downloadable from the website (/api/samples), in display order.
WEB_SAMPLES: dict[str, Spec] = {**DATASETS, "tab_paragraphs": TAB_PARAGRAPHS}


def tab_paragraph_rows(docs: list[dict]) -> list[dict]:
    """TAB documents split into one row per non-empty paragraph (how samples/datasets/tab_paragraphs.csv is built)."""
    return [{"doc_id": d["doc_id"], "paragraph_no": str(i), "paragraph_text": p}
            for d in docs for i, p in enumerate((p.strip() for p in d["text"].split("\n") if p.strip()), 1)]


# ---------------------------------------------------------------------------- download / load
def _fetch(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        req = urllib.request.Request(url, headers={"User-Agent": "policy-as-code-eval"})
        with urllib.request.urlopen(req, timeout=300) as r:
            dest.write_bytes(r.read())
    return dest


def _text_frame(df: pl.DataFrame) -> pl.DataFrame:
    df = df.rename({c: c.replace(".", "_").replace("-", "_") for c in df.columns})
    return df.select([pl.col(c).cast(pl.Utf8).str.strip_chars().alias(c) for c in df.columns])


def load(name: str, *, full: bool = False) -> pl.DataFrame:
    """A real dataset as an all-text frame. ``full`` downloads the complete dataset, otherwise the committed slice."""
    if not full:
        return pl.read_csv(SAMPLES_DIR / f"{name}.csv", infer_schema=False)
    spec = DATASETS[name]
    if name == "titanic":
        df = pl.read_csv(_fetch(spec.url, RAW_DIR / "titanic" / "titanic3.csv"), infer_schema=False)
    elif name == "adult":
        z = zipfile.ZipFile(_fetch(spec.url, RAW_DIR / "adult" / "adult.zip"))
        parts = []
        for member, skip in (("adult.data", 0), ("adult.test", 1)):
            raw = z.read(member).decode("utf-8")
            lines = [ln for ln in raw.splitlines()[skip:] if ln.strip()]
            parts.append(pl.read_csv(io.StringIO("\n".join(lines)), has_header=False, new_columns=ADULT_COLUMNS,
                                     infer_schema=False))
        df = pl.concat(parts).with_columns(pl.col("income").str.strip_chars().str.strip_suffix("."))
    elif name == "diabetes":
        z = zipfile.ZipFile(_fetch(spec.url, RAW_DIR / "diabetes" / "diabetes.zip"))
        member = next(m for m in z.namelist() if m.endswith("diabetic_data.csv"))
        df = pl.read_csv(io.BytesIO(z.read(member)), infer_schema=False)
    else:
        raise KeyError(name)
    return _text_frame(df)


def load_tab(split: str = "test", *, full: bool = True, limit: int | None = None) -> list[dict]:
    """TAB documents: {"doc_id", "text", "persons": [(start, end, text, identifier_type)], "mentions": [...]}"""
    if full:
        path = _fetch(TAB.url.format(split=split), RAW_DIR / "tab" / f"echr_{split}.json")
        docs = json.loads(path.read_text(encoding="utf-8"))
    else:
        docs = [json.loads(ln) for ln in (SAMPLES_DIR / "tab.jsonl").read_text(encoding="utf-8").splitlines() if ln]
    out = []
    for d in docs[:limit]:
        ann = next(iter(d["annotations"].values()))["entity_mentions"]  # first annotator
        out.append({
            "doc_id": d["doc_id"], "text": d["text"],
            "mentions": [(m["start_offset"], m["end_offset"], m["entity_type"], m["identifier_type"], m["span_text"])
                         for m in ann],
        })
    return out


# ---------------------------------------------------------------------------- Kaggle: student essays with PII labels
KAGGLE_PII = Spec(
    "kaggle_pii", "The Learning Agency Lab - PII Data Detection: real student essays with labelled personal data",
    "Kaggle competition pii-detection-removal-from-educational-data", "Kaggle competition rules (local use only, not redistributed)",
    "https://www.kaggle.com/api/v1/competitions/data/download-all/pii-detection-removal-from-educational-data",
    truth={"essay": ["free_text"]},
    notes="Needs a Kaggle API token in backend/.env and the competition rules accepted on kaggle.com. Never committed.",
)
# competition label -> the scanner's entity type (None: no matching type in the sample policies)
KAGGLE_LABELS = {
    "NAME_STUDENT": "PERSON_NAME", "EMAIL": "EMAIL", "PHONE_NUM": "PHONE", "URL_PERSONAL": "URL",
    "STREET_ADDRESS": "POSTAL_ADDRESS", "USERNAME": "ONLINE_ID", "ID_NUM": None,
}


def _kaggle_auth() -> dict:
    from . import config  # noqa: F401  (loads backend/.env)

    token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if token:
        return {"headers": {"Authorization": f"Bearer {token}"}}
    user, key = os.environ.get("KAGGLE_USERNAME", "").strip(), os.environ.get("KAGGLE_KEY", "").strip()
    if user and key:
        import base64

        return {"headers": {"Authorization": "Basic " + base64.b64encode(f"{user}:{key}".encode()).decode()}}
    raise RuntimeError("No Kaggle token: set KAGGLE_API_TOKEN, or KAGGLE_USERNAME and KAGGLE_KEY, in backend/.env")


def load_kaggle_pii(limit: int | None = None) -> list[dict]:
    """Essays as {"doc_id", "text", "mentions": [(start, end, label, "DIRECT", span_text)]}.

    The competition labels tokens (BIO tags); spans are rebuilt in character offsets from the tokens and
    their trailing whitespace, which reproduce ``full_text`` exactly.
    """
    dest = RAW_DIR / "kaggle_pii" / "data.zip"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(KAGGLE_PII.url, headers={"User-Agent": "policy-as-code-eval", **_kaggle_auth()["headers"]})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                dest.write_bytes(r.read())
        except urllib.error.HTTPError as e:
            hint = " (accept the competition rules on kaggle.com first)" if e.code == 403 else ""
            raise RuntimeError(f"Kaggle download failed: HTTP {e.code}{hint}") from None
    z = zipfile.ZipFile(dest)
    docs = json.loads(z.read("train.json"))
    out = []
    for d in docs[:limit]:
        text, pos, spans = d["full_text"], 0, []
        cur = None
        for tok, ws, lab in zip(d["tokens"], d["trailing_whitespace"], d["labels"]):
            start = text.find(tok, pos)
            if start < 0:
                start = pos
            end = start + len(tok)
            pos = end + (1 if ws else 0)
            if lab == "O":
                cur = None
                continue
            kind = lab[2:]
            if lab.startswith("I-") and cur and cur[2] == kind:
                cur[1] = end
            else:
                cur = [start, end, kind]
                spans.append(cur)
        out.append({"doc_id": str(d["document"]), "text": text,
                    "mentions": [(s, e, k, "DIRECT", text[s:e]) for s, e, k in spans]})
    return out


# ---------------------------------------------------------------------------- ground truth
def present(df: pl.DataFrame, col: str) -> pl.Series:
    s = df[col].cast(pl.Utf8).str.strip_chars()
    return (s.is_not_null() & ~s.str.to_lowercase().is_in(list(MISSING))).fill_null(False)


def expected_decisions(df: pl.DataFrame, truth: dict[str, list[str]], ir: PolicyIR) -> tuple[list[str], list[list[str]]]:
    """Decision per record from the hand annotations alone (no detectors involved).

    An element is present in a record when an annotated column holds one of its detector types (or is
    annotated with the element's own id) and has a real value. A rule fires when every clause has a present
    element. Highest-priority decision wins, otherwise the policy default.
    """
    n = df.height
    el_present: dict[str, pl.Series] = {}
    for el in ir.elements:
        if el.scope == "free_text":
            continue
        types = {t.value for t in el.entity_types}
        hit = pl.Series([False] * n)
        for col, concepts in truth.items():
            if col in df.columns and (types & set(concepts) or el.id in concepts):
                hit = hit | present(df, col)
        el_present[el.id] = hit
    fired: list[list[str]] = [[] for _ in range(n)]
    for r in ir.rules:
        ok = pl.Series([True] * n)
        for clause in r.all_of:
            c = pl.Series([False] * n)
            for e in clause:
                if e in el_present:
                    c = c | el_present[e]
            ok = ok & c
        for i in ok.arg_true().to_list():
            fired[i].append(r.rule_id)
    rules = {r.rule_id: r for r in ir.rules}
    decisions = []
    for f in fired:
        if not f:
            decisions.append(ir.default_decision)
        else:
            decisions.append(max((rules[x].decision for x in f), key=lambda d: SEVERITY.get(d, 0)))
    return decisions, fired
