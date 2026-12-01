"""Score the scanner on real public datasets (no synthetic data).

    uv run python scripts/eval_real_datasets.py            # full datasets (downloaded to datasets/raw)
    uv run python scripts/eval_real_datasets.py --sample   # the committed slices only (offline)

Structured data: decisions from the real scan code vs decisions computed from hand column annotations
(``app.datasets.expected_decisions``) under each sample policy's hand-checked rule set.
Free text (TAB): how many human-annotated person mentions in real court judgments the scanner finds, and how
many are still readable after redaction.
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import logging  # noqa: E402

logging.basicConfig(level=logging.WARNING)

from app import datasets as D  # noqa: E402
from app.detect.detector import detect, profile_dataset  # noqa: E402
from app.engine.evaluate import evaluate  # noqa: E402
from app.engine.remediate import Remediator  # noqa: E402
from app.policy.golden import GOLDEN  # noqa: E402
from app.policy.schema import PolicyIR  # noqa: E402

POLICIES = {n: PolicyIR.model_validate(g) for n, g in GOLDEN.items()}


def scan(df, ir):
    profile = profile_dataset(df.head(5000), ir)
    flags = detect(df, profile, ir, use_ner=True)
    res = evaluate(df, flags, profile, ir)
    return res["decision"].to_list(), [list(x) for x in res["triggered"].to_list()], profile


def structured(full: bool) -> list[str]:
    lines = ["| Dataset | Rows | Policy | Decisions correct | Rules missed (records) | Rules wrongly fired (records) | Time |",
             "|---|---:|---|---:|---|---|---:|"]
    for name, spec in D.DATASETS.items():
        df = D.load(name, full=full)
        for pn, ir in POLICIES.items():
            exp_d, exp_f = D.expected_decisions(df, spec.truth, ir)
            t = time.time()
            got_d, got_f, _ = scan(df, ir)
            dt = time.time() - t
            ok = sum(a == b for a, b in zip(exp_d, got_d))
            missed, extra = Counter(), Counter()
            for e, g in zip(exp_f, got_f):
                missed.update(set(e) - set(g))
                extra.update(set(g) - set(e))
            fmt = lambda c: ", ".join(f"{k} ({v:,})" for k, v in c.most_common(4)) or "–"  # noqa: E731
            lines.append(f"| {name} | {df.height:,} | {pn} | {ok:,}/{df.height:,} ({ok / df.height:.1%}) | "
                         f"{fmt(missed)} | {fmt(extra)} | {dt:.1f}s |")
    return lines


def _overlaps(a: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(s < a[1] and a[0] < e for s, e in spans)


def tab(full: bool, split: str = "test") -> list[str]:
    docs = D.load_tab(split, full=full)
    rem = Remediator(b"eval", use_ner=True)
    from app.detect import ner

    n_person = found = leaked = 0
    by_type: Counter = Counter()
    by_type_found: Counter = Counter()
    det_spans = det_true = 0
    t = time.time()
    for d in docs:
        text = d["text"]
        persons = [(s, e) for s, e, typ, ident, _ in d["mentions"] if typ == "PERSON" and ident in ("DIRECT", "QUASI")]
        any_person = [(s, e) for s, e, typ, _, _ in d["mentions"] if typ == "PERSON"]
        spans = [(a, b) for a, b, t in rem_spans(rem, text, ["PERSON_NAME"])]
        det_spans += len(spans)
        det_true += sum(_overlaps(sp, any_person) for sp in spans)
        for s, e in persons:
            n_person += 1
            found += _overlaps((s, e), spans)
        redacted = rem.redact_text(text, ["PERSON_NAME"], [], True)
        # a person mention leaks if its exact words are still readable after redaction
        for s, e, typ, ident, span_text in d["mentions"]:
            if typ == "PERSON" and ident in ("DIRECT", "QUASI") and len(span_text) > 3:
                leaked += span_text in redacted
        for s, e, typ, ident, _ in d["mentions"]:
            if ident == "DIRECT":
                by_type[typ] += 1
                by_type_found[typ] += _overlaps((s, e), [(a, b) for a, b, _ in rem_spans(rem, text, None)])
    dt = time.time() - t
    return [
        f"TAB {split} split ({len(docs)} real ECHR judgments, {sum(len(d['text']) for d in docs):,} characters, {dt:.0f}s):",
        f"* Person mentions annotated as identifiers: {n_person:,}; found by the scanner: {found:,} ({found / max(1, n_person):.1%})",
        f"* Still readable after redaction: {leaked:,} ({leaked / max(1, n_person):.1%})",
        f"* Precision of person detection: {det_true:,}/{det_spans:,} detected spans are real person mentions "
        f"({det_true / max(1, det_spans):.1%})",
        "* Direct identifiers caught by any detector: " + ", ".join(
            f"{k} {by_type_found[k]}/{v}" for k, v in by_type.most_common())
        + " (CODE = court application numbers, which no example policy treats as personal data)",
    ]


def kaggle(limit: int | None = None) -> list[str]:
    """Student essays: per label, how much the scanner finds and how much is readable after redaction."""
    try:
        docs = D.load_kaggle_pii(limit)
    except RuntimeError as e:
        return [f"Kaggle PII essays: skipped ({e})"]
    rem = Remediator(b"eval", use_ner=True)
    types = sorted({t for t in D.KAGGLE_LABELS.values() if t})
    total, found, leaked = Counter(), Counter(), Counter()
    name_spans = name_true = 0
    t = time.time()
    for d in docs:
        text = d["text"]
        spans = rem_spans(rem, text, types)
        red = rem.redact_text(text, types, [], True)
        students = [(s, e) for s, e, k, _, _ in d["mentions"] if k == "NAME_STUDENT"]
        for s, e, k, _, span_text in d["mentions"]:
            want = D.KAGGLE_LABELS.get(k)
            total[k] += 1
            found[k] += _overlaps((s, e), [(a, b) for a, b, tt in spans if want is None or tt == want])
            leaked[k] += len(span_text) > 2 and span_text in red
        names = [(a, b) for a, b, tt in spans if tt == "PERSON_NAME"]
        name_spans += len(names)
        name_true += sum(_overlaps(n, students) for n in names)
    dt = time.time() - t
    lines = [f"Kaggle PII essays ({len(docs):,} real student essays, {sum(len(d['text']) for d in docs):,} characters, {dt:.0f}s):",
             "| Label | Annotated | Found | Still readable after redaction |", "|---|---:|---:|---:|"]
    for k, n in total.most_common():
        lines.append(f"| {k}{'' if D.KAGGLE_LABELS.get(k) else ' (no matching type in the policies)'} | {n:,} | "
                     f"{found[k] / n:.1%} | {leaked[k] / n:.1%} |")
    lines.append(f"Detected names that are labelled student names: {name_true:,}/{name_spans:,} "
                 f"({name_true / max(1, name_spans):.1%}); the competition labels only students, not cited or famous people.")
    return lines


def rem_spans(rem: Remediator, text: str, types: list[str] | None) -> list[tuple[int, int, str]]:
    """The spans the remediator would redact: regex patterns plus spaCy person names."""
    from app.detect import ner
    from app.detect.patterns import find_spans

    return find_spans(text, types) + [(s, e, "PERSON_NAME") for s, e in ner.person_spans([text]).get(text, [])]


if __name__ == "__main__":
    full = "--sample" not in sys.argv
    print("\n".join(structured(full)))
    print()
    for split in ("test", "dev") if full else ("test",):
        print("\n".join(tab(full, split)))
        print()
    if full or "--kaggle" in sys.argv:
        print("\n".join(kaggle()))
