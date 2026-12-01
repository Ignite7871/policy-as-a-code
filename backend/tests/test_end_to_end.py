"""End-to-end tests with the offline golden LLM: no API key or network needed."""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import polars as pl
import pytest

os.environ["LLM_PROVIDER"] = "mock"
# never touch the real database or bucket configured in .env
os.environ["DATABASE_URL"] = ""
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_KEY"] = ""
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="pac-test-")
os.environ["NER_ENABLED"] = "true"

from fastapi.testclient import TestClient  # noqa: E402

from app import datasets  # noqa: E402
from app.detect.detector import detect, profile_dataset  # noqa: E402
from app.engine.evaluate import evaluate  # noqa: E402
from app.main import app  # noqa: E402
from app.policy.golden import golden_for_text  # noqa: E402
from app.policy.parse import parse_policy  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "policies"
PDF = {"A": "policy_a_table.pdf", "B": "policy_b_prose.pdf", "C": "policy_c_conditional.pdf"}
client = TestClient(app)


def _wait(url: str, done: set[str], timeout: float = 180) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(url).json()
        if r["status"] in done:
            return r
        time.sleep(0.3)
    raise AssertionError(f"timed out waiting for {url}")


def _ir(n: str):
    p = parse_policy("x.pdf", (SAMPLES / PDF[n]).read_bytes())
    return golden_for_text(p.text)


def _decide(ir, rec: dict) -> tuple[str, list[str]]:
    df = pl.DataFrame({k: [v] for k, v in rec.items()}, schema={k: pl.Utf8 for k in rec})
    prof = profile_dataset(df, ir)
    res = evaluate(df, detect(df, prof, ir, use_ner=True), prof, ir)
    return res["decision"][0], res["triggered"][0].to_list()


# ---------------------------------------------------------------------------- rule semantics
def test_or_is_not_and():
    """The motivating bug: an OR list read as AND. DI-07 must fire on a card number alone."""
    ir = _ir("A")
    d, fired = _decide(ir, {"card_number": "4539 1488 0343 6467"})
    assert d == "BLOCK" and "DI-07" in fired


def test_field_names_complete_detector_types():
    """A real extraction listed sort_code as a field name but left SORT_CODE out of the detector types."""
    from app.policy.extract import _validate

    ir = _ir("A").model_dump(mode="json")
    ir["elements"] = [e for e in ir["elements"] if e["id"] not in ("bank_account", "sort_code", "payment_card")] + [{
        "id": "bank_or_card", "label": "Bank account or payment card number",
        "field_aliases": ["bank_account", "sort_code", "card_number"],
        "entity_types": ["BANK_ACCOUNT", "PAYMENT_CARD"], "scope": "any", "min_distinct": 1,
    }]
    for r in ir["rules"]:
        if r["rule_id"] == "DI-07":
            r["all_of"] = [["bank_or_card"]]
    checked = _validate(ir)
    el = checked.element_map()["bank_or_card"]
    assert "SORT_CODE" in {t.value for t in el.entity_types}
    d, fired = _decide(checked, {"payee_ref": "20-00-00"})  # column name gives no hint: the value must be detected
    assert d == "BLOCK" and "DI-07" in fired


def test_golden_rules_unchanged_by_field_name_types():
    """Completing detector types from field names must not change any hand-checked rule set."""
    from app.policy import golden
    from app.policy.extract import _validate

    import copy

    for g in golden.ALL:
        before = _validate(copy.deepcopy(g))  # golden sets are plain dicts
        assert {e.id: e.entity_types for e in before.elements} == {
            e["id"]: [t for t in e["entity_types"]] for e in g["elements"]
        }


def test_combination_needs_all_parts():
    ir = _ir("A")
    _, fired = _decide(ir, {"date_of_birth": "1990-01-02", "postcode": "LS1 4AP"})
    assert "LK-04" not in fired
    _, fired = _decide(ir, {"date_of_birth": "1990-01-02", "postcode": "LS1 4AP", "gender": "Female"})
    assert "LK-04" in fired


def test_free_text_detection():
    ir = _ir("A")
    d, fired = _decide(ir, {"comments": "Please call Priya Shah back on 07700 900123."})
    assert d == "FLAG" and "LK-07" in fired and "DI-03" in fired


def test_sensitive_in_free_text_blocks():
    ir = _ir("A")
    d, fired = _decide(ir, {"comments": "Customer said they were recently diagnosed with diabetes and asked about delivery."})
    assert d == "BLOCK" and "SC-01" in fired


def test_policy_c_priorities_differ():
    """Same record, different policy: policy C blocks a full name, policy A flags it."""
    d1, _ = _decide(_ir("A"), {"full_name": "Priya Shah"})
    d3, _ = _decide(_ir("C"), {"full_name": "Priya Shah"})
    assert (d1, d3) == ("FLAG", "BLOCK")


def test_clean_record_passes():
    d, fired = _decide(_ir("A"), {"product_category": "Books", "purchase_amount": "12.50", "comments": "Arrived on time."})
    assert d == "PASS" and fired == []


# ---------------------------------------------------------------------------- API flow
@pytest.fixture(scope="module")
def published_policy():
    pdf = SAMPLES / PDF["A"]
    r = client.post("/api/policies", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")})
    assert r.status_code == 202
    p = _wait(f"/api/policies/{r.json()['id']}", {"published", "failed"})
    assert p["status"] == "published", p.get("error")
    assert p["rule_count"] == 23
    assert all(g["passed"] for g in p["gates"])
    return p


def _scan_via_api(policy_id: str, name: str, df: pl.DataFrame) -> dict:
    r = client.post("/api/runs", data={"policy_id": policy_id, "dataset_name": name},
                    files={"file": (f"{name}.csv", df.write_csv().encode(), "text/csv")})
    assert r.status_code == 202
    run = _wait(f"/api/runs/{r.json()['id']}", {"done", "failed"})
    assert run["status"] == "done", run.get("error")
    return run


def _all_records(run_id: str) -> list[dict]:
    out, offset = [], 0
    while True:
        page = client.get(f"/api/runs/{run_id}/records", params={"limit": 500, "offset": offset}).json()
        out += page["items"]
        offset += 500
        if offset >= page["total"]:
            return out


@pytest.mark.parametrize("name", ["titanic", "adult"])
def test_end_to_end_run_on_real_data(published_policy, name):
    """Real public datasets through the API, scored against hand column annotations (no synthetic data)."""
    df = datasets.load(name)
    expected, _ = datasets.expected_decisions(df, datasets.DATASETS[name].truth, _ir("A"))
    run = _scan_via_api(published_policy["id"], name, df)
    c = run["counts"]
    assert c["PASS"] + c["FLAG"] + c["BLOCK"] == df.height

    recs = sorted(_all_records(run["id"]), key=lambda it: it["row"])
    wrong = sum(1 for it in recs if expected[it["row"]] != it["initial_decision"])
    assert wrong / df.height < 0.02

    # every FLAG record was remediated and re-scanned clean, every BLOCK removed
    assert c["remediated"] + c["removed"] == c["FLAG"] + c["BLOCK"]
    approved = pl.read_csv(client.get(f"/api/runs/{run['id']}/download/approved.csv").content, infer_schema=False)
    assert approved.height == c["approved_rows"] == c["PASS"] + c["remediated"]
    if name == "titanic":
        # real passenger names are flagged (DI-01) and never released in readable form
        assert c["FLAG"] == df.height
        assert approved["name"].str.starts_with("tok_").all()
    if name == "adult":
        # race is special-category data (SC-02): those records are blocked, not released
        assert c["BLOCK"] == int(datasets.present(df, "race").sum())

    detail = client.get(f"/api/runs/{run['id']}/records/{recs[0]['row']}").json()
    assert "explanation" in detail
    ev = client.get(f"/api/runs/{run['id']}/download/evidence.csv")
    assert ev.status_code == 200 and b"triggered_rule_ids" in ev.content


def test_missing_value_markers_are_not_data():
    """Real data writes "?" for missing (UCI): a "?" race must not count as ethnicity data."""
    _, fired = _decide(_ir("A"), {"race": "?", "product_category": "Books"})
    assert "SC-02" not in fired
    _, fired = _decide(_ir("A"), {"race": "Caucasian"})
    assert "SC-02" in fired


def test_name_column_without_policy_field_name():
    """Titanic's column is just "name", which policy A doesn't list; the values show it holds people's names."""
    df = datasets.load("titanic").head(200)
    ir = _ir("A")
    prof = profile_dataset(df, ir)
    col = next(c for c in prof.columns if c.name == "name")
    assert not col.free_text and "full_name" in col.elements


def test_titled_names_in_real_court_text():
    """TAB: titled names in real judgments are found and redacted even where spaCy misses them."""
    from app.engine.remediate import Remediator

    doc = datasets.load_tab("test", full=False)[0]
    red = Remediator(b"t", use_ner=True).redact_text(doc["text"], ["PERSON_NAME"], [], True)
    direct = [m[4] for m in doc["mentions"] if m[2] == "PERSON" and m[3] == "DIRECT"]
    assert direct and not any(name in red for name in direct)


def test_long_text_split_keeps_name_positions():
    """spaCy runs on pieces of very long texts (memory); names must still point at the right characters."""
    from app.detect import ner

    docs = [d["text"] for d in datasets.load_tab("test", full=False)]
    joined = "\n\n".join(docs)
    assert len(joined) > ner._PIECE_CHARS and "".join(p for _, p in ner._split(joined)) == joined
    by_doc = ner.person_spans(docs)
    expected, off = set(), 0
    for d in docs:
        expected |= {(off + s, off + e) for s, e in by_doc[d]}
        off += len(d) + 2
    got = set(ner.person_spans([joined])[joined])
    assert got and all(joined[s:e].strip() for s, e in got)
    assert len(got & expected) / len(expected) > 0.95  # only names cut at a piece boundary may differ


def _page_image(n: str, page: int):
    import pypdfium2 as pdfium

    return pdfium.PdfDocument((SAMPLES / PDF[n]).read_bytes())[page].render(scale=2).to_pil()


def test_policy_from_image_and_scanned_pdf():
    import io

    img = _page_image("A", 0)  # the identifier and special-category tables
    png, scan = io.BytesIO(), io.BytesIO()
    img.save(png, "PNG")
    img.convert("RGB").save(scan, "PDF")
    import pdfplumber

    with pdfplumber.open(SAMPLES / PDF["A"]) as pdf:
        page_text = pdf.pages[0].extract_text()
    ref = parse_policy("page.txt", page_text.encode()).source_ids  # what the PDF's own text layer says
    assert len(ref) >= 5
    for name, data in (("page.png", png.getvalue()), ("scan.pdf", scan.getvalue())):
        got = parse_policy(name, data)
        assert set(ref) <= set(got.source_ids), name
        assert "SC-01" in got.text and "DI-07" in got.text


def test_exception_register(published_policy):
    rec = {"record_id": ["X-1", "X-2"], "ni_number": ["QQ123456C", "QQ123456C"]}
    csv = pl.DataFrame(rec).write_csv().encode()
    client.post("/api/exceptions", json={"record_id": "X-1", "rule_ids": ["DI-05"], "expires_on": "2099-01-01", "approval_ref": "DPO-42"})
    r = client.post("/api/runs", data={"policy_id": published_policy["id"]}, files={"file": ("exc.csv", csv, "text/csv")})
    run = _wait(f"/api/runs/{r.json()['id']}", {"done", "failed"})
    items = {i["record_id"]: i for i in client.get(f"/api/runs/{run['id']}/records").json()["items"]}
    assert items["X-1"]["decision"] == "EXCEPTION APPROVED"
    assert items["X-2"]["decision"] == "BLOCK"


def test_audit_is_append_only(published_policy):
    from app import store

    with pytest.raises(Exception):
        with store.tx() as c:
            c.execute("DELETE FROM audit")
    assert client.get("/api/audit").json()


def test_policy_versions_match_despite_casing_and_dashes():
    """The model may write "policy-c" one time and "POLICY-C" the next; OCR turns "–" into "-"."""
    from app.store import policy_code_key

    assert policy_code_key("policy-c") == policy_code_key("POLICY–C") == "POLICY-C"
    assert policy_code_key("TDPS-2026-1") != policy_code_key("TDPS-2026-2")


# ---------------------------------------------------------------------------- court-judgment paragraphs sample
def test_tab_paragraph_sample_is_the_committed_judgments_split_by_paragraph():
    rows = datasets.tab_paragraph_rows(datasets.load_tab("test", full=False))
    df = pl.read_csv(datasets.SAMPLES_DIR / "tab_paragraphs.csv", infer_schema=False)
    assert df.to_dicts() == rows and df.height == datasets.TAB_PARAGRAPHS.sample_rows


def test_tab_paragraph_sample_is_offered_and_gives_mixed_decisions():
    names = [s["name"] for s in client.get("/api/samples").json()]
    assert names == ["titanic", "adult", "diabetes", "tab_paragraphs"]
    r = client.get("/api/samples/tab_paragraphs.csv")
    assert r.status_code == 200 and r.text.startswith("doc_id,paragraph_no,paragraph_text")

    df = datasets.load("tab_paragraphs")
    for n in ("A", "C"):
        ir = _ir(n)
        prof = profile_dataset(df, ir)
        res = evaluate(df, detect(df, prof, ir, use_ner=True), prof, ir)
        got = set(res["decision"].to_list())
        assert "PASS" in got and got & {"FLAG", "BLOCK"}, (n, got)  # some paragraphs hold personal data, most don't
