"""HTTP API. Run with:  uv run uvicorn app.main:app --reload"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import shutil
import datetime as dt
import tempfile
from pathlib import Path
from typing import Annotated

import polars as pl
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, blobs, datasets, pipeline, store
from .config import settings
from .engine.evaluate import explain_record

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
from .llm import install_log_scrubber  # noqa: E402

install_log_scrubber()  # visitors' own API keys never reach the server log

app = FastAPI(title="Policy-as-Code API", version="0.1.0",
              description="Source code: https://github.com/Ignite7871/policy-as-a-code")
app.add_middleware(
    CORSMiddleware, allow_origins=list(settings.cors_origins), allow_origin_regex=settings.cors_origin_regex,
    allow_methods=["*"], allow_headers=["*"],
    expose_headers=["Content-Disposition"],  # the web app reads download file names from it
)

# The caller's workspace: every endpoint below that reads or writes data only sees this owner's rows.
Owner = Annotated[str, Depends(auth.current_owner)]


@app.on_event("startup")
def _recover_interrupted_jobs() -> None:
    install_log_scrubber()  # again, now that uvicorn's log handlers exist
    n1, n2 = store.mark_interrupted()
    if n1 or n2:
        store.audit("jobs_interrupted", policies=n1, runs=n2)


MAX_POLICY_BYTES = 20 * 1024 * 1024
POLICY_EXT = (".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
DATASET_EXT = (".csv", ".xlsx", ".xls", ".parquet", ".json", ".jsonl")


@app.get("/api/health")
def health() -> dict:
    from . import llm as llm_mod

    try:
        client = llm_mod.get_llm()
        configured, err = True, None
    except llm_mod.LLMError as e:
        client, configured, err = None, False, str(e)
    subs = getattr(client, "clients", [client] if client else [])
    models: list[str] = []
    exhausted: list[str] = []
    unreachable: list[str] = []
    for c in subs:
        st = c.status() if hasattr(c, "status") else {}
        if c.name == "ollama":
            if not st.get("reachable"):
                unreachable.append("ollama (not running)")
            elif not any(m in st.get("installed", []) or f"{m}:latest" in st.get("installed", []) for m in c.models[:1]):
                unreachable.append(f"ollama ({c.models[0]} not pulled)")
        models += [f"{c.name}:{m}" for m in getattr(c, "models", ["golden-mock"])]
        exhausted += [f"{c.name}:{m}" for m in st.get("exhausted_today", [])]
    down = {u.split(" ")[0] for u in unreachable}
    live = [m for m in models if m not in exhausted and m.split(":")[0] not in down]
    return {
        "ok": True,
        "llm_provider": settings.llm_provider,
        "llm_model": (live or models or ["none"])[0],
        "llm_models": models,
        "llm_exhausted_today": exhausted + unreachable,
        "llm_configured": configured,
        "llm_error": err,
        "ner_enabled": settings.ner_enabled,
        "version": (os.getenv("RENDER_GIT_COMMIT") or "local")[:7],
        "database": store.backend_name(),
        "file_storage": "supabase" if blobs.enabled() else "local disk",
        "auth": settings.auth_mode,
    }


# ---------------------------------------------------------------------------- policies
def _policy_or_404(pid: str, owner: str) -> dict:
    p = store.get_policy(pid, owner)
    if not p:
        raise HTTPException(404, "Policy not found")
    return p


def _check_upload_quota(owner: str) -> None:
    """The free LLM tier is shared and small, so each workspace may compile only a few policies a day."""
    limit = settings.policy_uploads_per_day
    if not auth.enabled() or limit <= 0:
        return
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat(timespec="seconds")
    if store.policies_created_since(owner, since, exclude_llm=pipeline.EXAMPLE_LLM) >= limit:
        raise HTTPException(429, f"Each workspace can upload {limit} policies a day, because the free LLM capacity is "
                                 "shared. Add your own free Groq API key below the upload box (no daily limit), try again "
                                 "tomorrow, or add an example policy, which needs no LLM.")


@app.get("/api/examples")
def examples() -> list[dict]:
    """The example policies (fictional, written for this project): download the PDF, or add one instantly."""
    return [{"key": k, "title": t, "style": style, "filename": pipeline.EXAMPLE_PDFS[k].name,
             "url": f"/api/examples/{k}.pdf"} for k, (t, style) in pipeline.EXAMPLE_INFO.items()]


@app.get("/api/examples/{key}.pdf")
def example_pdf(key: str) -> FileResponse:
    f = pipeline.EXAMPLE_PDFS.get(key.upper())
    if not f or not f.exists():
        raise HTTPException(404, "Unknown example")
    return FileResponse(f, media_type="application/pdf", filename=f.name)


@app.post("/api/examples/{key}")
def add_example(key: str, owner: Owner) -> dict:
    if key.upper() not in pipeline.EXAMPLE_PDFS:
        raise HTTPException(404, "Unknown example")
    return pipeline.add_example_policy(key.upper(), owner)
async def _check_own_keys(groq_key: str, gemini_key: str) -> None:
    """Reject a mistyped or revoked key at upload time, before a compile job starts. Keys are never logged."""
    import httpx

    if not groq_key:
        raise HTTPException(400, "A Groq key is needed to use your own keys: the independent check (Gate 3) runs on "
                                 "Groq. A Gemini key on its own is not enough.")
    for k in (groq_key, gemini_key):
        if k and (len(k) > 200 or not k.isascii() or any(c.isspace() for c in k)):
            raise HTTPException(400, "That does not look like an API key (check for spaces or a partial copy).")
    checks = [("Groq", "https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {groq_key}"})]
    if gemini_key:
        checks.append(("Gemini", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                       {"x-goog-api-key": gemini_key}))
    async with httpx.AsyncClient(timeout=15) as client:
        for label, url, headers in checks:
            try:
                r = await client.get(url, headers=headers)
            except httpx.HTTPError:
                raise HTTPException(503, f"Could not reach {label} to check your key. Try again in a minute.") from None
            if r.status_code in (400, 401, 403):
                try:
                    err = r.json().get("error") or {}
                    msg = str(err.get("message") if isinstance(err, dict) else err)[:200]
                except ValueError:
                    msg = ""
                for k in (groq_key, gemini_key):  # providers don't echo keys, but never risk it
                    if k:
                        msg = msg.replace(k, "[your key]")
                invalid = r.status_code == 401 or re.search(r"api.?key|invalid_api_key|API_KEY_INVALID", msg, re.I)
                if invalid:
                    raise HTTPException(400, f"{label} rejected your API key. Check it, or remove it to use the shared quota.")
                raise HTTPException(400, f"{label} refused the key check from this server ({r.status_code}): {msg}")


@app.post("/api/policies", status_code=202)
async def upload_policy(owner: Owner, request: Request, file: UploadFile = File(...)) -> dict:
    name = Path(file.filename or "policy").name
    if not name.lower().endswith(POLICY_EXT):
        raise HTTPException(400, f"Policy must be one of {', '.join(POLICY_EXT)}")
    data = await file.read()
    if len(data) > MAX_POLICY_BYTES:
        raise HTTPException(413, "Policy file is larger than 20 MB")
    # The visitor's own keys (optional): used for this upload only, never stored. They lift the daily limit.
    groq_key = request.headers.get("x-groq-key", "").strip()
    gemini_key = request.headers.get("x-gemini-key", "").strip()
    client, own_keys = None, ()
    if groq_key or gemini_key:
        await _check_own_keys(groq_key, gemini_key)
        from . import llm as llm_mod

        try:
            client = llm_mod.client_for_keys(groq_key, gemini_key)
        except llm_mod.LLMError:
            raise HTTPException(400, "Could not set up your API keys.") from None
        own_keys = (groq_key, gemini_key)
    else:
        _check_upload_quota(owner)
    p = store.create_policy(name, owner)
    if client is not None:  # marked at once, so the daily limit never counts it (see store.policies_created_since)
        store.update_policy(p["id"], llm="waiting · your key")
        p = store.get_policy(p["id"], owner) or p
    src = store.policy_dir(p["id"]) / f"source{Path(name).suffix.lower()}"
    src.write_bytes(data)
    blobs.put_many([src])
    store.audit("policy_uploaded", policy_id=p["id"], filename=name, bytes=len(data), own_key=client is not None)
    pipeline.executor.submit(pipeline.compile_policy_job, p["id"], name, data, client, own_keys)
    return p


@app.get("/api/policies")
def list_policies(owner: Owner) -> list[dict]:
    return store.list_policies(owner)


@app.get("/api/policies/{pid}")
def get_policy(pid: str, owner: Owner) -> dict:
    p = _policy_or_404(pid, owner)
    p["active"] = pid in store.active_policy_ids(owner)
    if p.get("status") == "published":
        from .pipeline import policy_verification

        p["verification"] = policy_verification(p)
    return p


@app.get("/api/policies/{pid}/source")
def policy_source(pid: str, owner: Owner) -> FileResponse:
    p = _policy_or_404(pid, owner)
    d = store.policy_dir(pid)
    if p:
        blobs.ensure_local(d / f"source{Path(p['filename']).suffix.lower()}") or blobs.ensure_local(d / "source.txt")
    files = [f for f in d.glob("source.*") if f.suffix != ".txt"] or list(d.glob("source.txt"))
    if not files:
        raise HTTPException(404, "No source file")
    return FileResponse(files[0], filename=f"{pid}{files[0].suffix}")


# ---------------------------------------------------------------------------- runs
@app.post("/api/runs", status_code=202)
async def create_run(owner: Owner, policy_id: str = Form(...), file: UploadFile = File(...),
                     dataset_name: str = Form("")) -> dict:
    p = store.get_policy(policy_id, owner)
    if not p or p["status"] != "published":
        raise HTTPException(400, "Choose a published policy")
    name = Path(file.filename or "dataset.csv").name
    if not name.lower().endswith(DATASET_EXT):
        raise HTTPException(400, f"Dataset must be one of {', '.join(DATASET_EXT)}")
    tmp = Path(tempfile.mkdtemp(dir=store.data_dir())) / name
    with tmp.open("wb") as f:
        shutil.copyfileobj(file.file, f, length=1024 * 1024)
    run = store.create_run(policy_id, dataset_name.strip() or Path(name).stem, name, owner)
    store.audit("dataset_uploaded", run_id=run["id"], policy_id=policy_id, filename=name, bytes=tmp.stat().st_size)
    pipeline.executor.submit(pipeline.scan_dataset_job, run["id"], tmp)
    return run


@app.get("/api/runs")
def list_runs(owner: Owner) -> list[dict]:
    return store.list_runs(owner)


def _run_or_404(rid: str, owner: str) -> dict:
    r = store.get_run(rid, owner)
    if not r:
        raise HTTPException(404, "Run not found")
    return r


@app.get("/api/runs/{rid}")
def get_run(rid: str, owner: Owner) -> dict:
    r = _run_or_404(rid, owner)
    p = store.get_policy(r["policy_id"]) or {}
    r["policy"] = {k: p.get(k) for k in ("id", "policy_code", "name", "version", "rule_count")}
    return r


@app.get("/api/runs/{rid}/records")
def list_records(
    rid: str,
    owner: Owner,
    decision: str | None = Query(None),
    status: str | None = Query(None),
    rule: str | None = Query(None),
    q: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    _run_or_404(rid, owner)
    path = store.run_dir(rid) / "results.parquet"
    if not blobs.ensure_local(path):
        return {"total": 0, "items": []}
    lf = pl.scan_parquet(path)
    if decision:
        lf = lf.filter(pl.col("initial_decision") == decision.upper())
    if status:
        lf = lf.filter(pl.col("remediation_status") == status)
    if rule:
        lf = lf.filter(pl.col("triggered").list.contains(rule))
    if q:
        ql = q.strip().lower()
        lf = lf.filter(
            pl.col("_record_id").str.to_lowercase().str.contains(ql, literal=True)
            | pl.col("triggered").list.join(" ").str.to_lowercase().str.contains(ql, literal=True)
        )
    total = lf.select(pl.len()).collect().item()
    items = lf.sort("_row").slice(offset, limit).collect()
    return {
        "total": total,
        "items": [
            {"row": r["_row"], "record_id": r["_record_id"], "initial_decision": r["initial_decision"], "decision": r["decision"],
             "triggered": r["triggered"], "remediation_status": r["remediation_status"]}
            for r in items.iter_rows(named=True)
        ],
    }


@app.get("/api/runs/{rid}/records/{row}")
def get_record(rid: str, row: int, owner: Owner) -> dict:
    run = _run_or_404(rid, owner)
    rdir = store.run_dir(rid)
    for f in ("results.parquet", "input.parquet", "approved.parquet"):
        if not blobs.ensure_local(rdir / f):
            raise HTTPException(404, "Run files are not available")
    res = pl.scan_parquet(rdir / "results.parquet").filter(pl.col("_row") == row).collect()
    if res.height == 0:
        raise HTTPException(404, "Record not found")
    rec = res.row(0, named=True)
    original = pl.scan_parquet(rdir / "input.parquet").filter(pl.col("_row") == row).collect().row(0, named=True)
    data = {k: v for k, v in original.items() if k not in ("_row", "_record_id")}
    policy = store.get_policy(run["policy_id"])
    ir = pipeline.load_ir(policy)
    profile = pipeline.run_profile(run)
    explanation = explain_record(data, rec["triggered"], profile, ir, settings.ner_enabled)

    cleaned = None
    if rec["remediation_status"] in ("completed",):
        appr = pl.scan_parquet(rdir / "approved.parquet")
        key = "record_id" if "record_id" in appr.collect_schema().names() else None
        if key:
            hit = appr.filter(pl.col(key) == rec["_record_id"]).collect()
            if hit.height:
                cleaned = hit.row(0, named=True)
    return {
        "row": row, "record_id": rec["_record_id"], "initial_decision": rec["initial_decision"], "decision": rec["decision"],
        "triggered": rec["triggered"], "remediation_status": rec["remediation_status"],
        "remediation_methods": rec["remediation_methods"], "exception_ref": rec["exception_ref"],
        "explanation": explanation, "data": data, "remediated": cleaned,
    }


DOWNLOADS = {
    "approved.csv": "text/csv", "approved.parquet": "application/octet-stream", "evidence.csv": "text/csv",
    "manifest.json": "application/json",
}


@app.get("/api/runs/{rid}/download/{name}")
def download(rid: str, name: str, owner: Owner) -> FileResponse:
    run = _run_or_404(rid, owner)
    if name not in DOWNLOADS:
        raise HTTPException(404, "Unknown file")
    path = store.run_dir(rid) / name
    if not blobs.ensure_local(path):
        raise HTTPException(404, "File not ready")
    store.audit("download", run_id=rid, file=name)
    stem = Path(run["dataset_name"] or "dataset").stem.replace(" ", "_")
    return FileResponse(path, media_type=DOWNLOADS[name], filename=f"{stem}_{name}")


# ---------------------------------------------------------------------------- exceptions
class ExceptionIn(BaseModel):
    record_id: str
    rule_ids: list[str] = ["*"]
    expires_on: str
    approval_ref: str
    note: str = ""


@app.get("/api/exceptions")
def list_exceptions(owner: Owner) -> list[dict]:
    return store.list_exceptions(owner)


@app.post("/api/exceptions")
def add_exception(e: ExceptionIn, owner: Owner) -> dict:
    out = store.add_exception(owner, e.record_id, e.rule_ids or ["*"], e.expires_on, e.approval_ref, e.note)
    store.audit("exception_registered", owner=owner, record_id=e.record_id, rule_ids=e.rule_ids, expires_on=e.expires_on, approval_ref=e.approval_ref)
    return out


@app.post("/api/exceptions/import")
async def import_exceptions(owner: Owner, file: UploadFile = File(...)) -> dict:
    """CSV columns: record_id, rule_ids (semicolon-separated or *), expires_on (YYYY-MM-DD), approval_ref, note"""
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    n = 0
    for row in csv.DictReader(io.StringIO(text)):
        rec = (row.get("record_id") or "").strip()
        if not rec:
            continue
        rules = [x.strip() for x in (row.get("rule_ids") or "*").replace(",", ";").split(";") if x.strip()] or ["*"]
        store.add_exception(owner, rec, rules, (row.get("expires_on") or "").strip(), (row.get("approval_ref") or "").strip(),
                            (row.get("note") or "").strip())
        n += 1
    store.audit("exceptions_imported", owner=owner, count=n, filename=file.filename)
    return {"imported": n}


@app.delete("/api/exceptions/{eid}")
def delete_exception(eid: str, owner: Owner) -> dict:
    if not store.delete_exception(eid, owner):
        raise HTTPException(404, "Not found")
    store.audit("exception_removed", owner=owner, exception_id=eid)
    return {"ok": True}


# ---------------------------------------------------------------------------- audit & samples
@app.get("/api/audit")
def audit(owner: Owner, limit: int = Query(200, le=2000), run_id: str | None = None,
          policy_id: str | None = None) -> list[dict]:
    return store.list_audit(owner, limit, run_id, policy_id)


@app.get("/api/samples")
def samples() -> list[dict]:
    """Real public datasets (no synthetic data) that can be downloaded and scanned."""
    out = []
    for name, spec in datasets.WEB_SAMPLES.items():
        f = datasets.SAMPLES_DIR / f"{name}.csv"
        if f.exists():
            out.append({"name": name, "title": spec.title, "source": spec.source, "licence": spec.licence,
                        "notes": spec.notes, "rows": spec.sample_rows, "url": f"/api/samples/{name}.csv"})
    return out


@app.get("/api/samples/{name}.csv")
def sample_csv(name: str) -> FileResponse:
    f = datasets.SAMPLES_DIR / f"{name}.csv"
    if name not in datasets.WEB_SAMPLES or not f.exists():
        raise HTTPException(404, "unknown sample dataset")
    return FileResponse(f, media_type="text/csv", filename=f"{name}_sample.csv")


# ---------------------------------------------------------------------------- live system view
@app.get("/api/system")
def system(owner: Annotated[str | None, Depends(auth.optional_owner)]) -> dict:
    """What the "How it works" page shows live: stores in use, this workspace's rows per table, its jobs now.
    Without a sign-in it answers only the general part (the keep-awake job calls it), still querying the database."""
    if owner is None:
        return {"database": store.backend_name(), "database_ok": store.ping(),
                "file_storage": "supabase" if blobs.enabled() else "local disk"}
    return {
        "database": store.backend_name(),
        "file_storage": "supabase" if blobs.enabled() else "local disk",
        "bucket": settings.supabase_bucket if blobs.enabled() else None,
        "storage_check": _storage_check(),
        "worker_threads": pipeline.executor._max_workers,
        "tables": store.table_counts(owner),
        "last_audit_seq": store.last_audit_seq(owner),
        "active": store.active_jobs(owner),
    }


def _storage_check() -> dict:
    """Can this server reach its bucket? Uploads that fail are only logged, so this makes a failure visible."""
    if not blobs.enabled():
        return {"ok": None, "error": None}
    try:
        blobs.list_prefix("")
        return {"ok": True, "error": None}
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


def _files(folder: Path) -> dict:
    """Files of one policy or run: size on this server's disk and size in the bucket (None = not there)."""
    local = {f.name: f.stat().st_size for f in folder.iterdir() if f.is_file()} if folder.exists() else {}
    prefix = blobs.key_for(folder)
    remote: dict[str, int] | None = None
    error = None
    if blobs.enabled():
        try:
            remote = blobs.list_prefix(prefix)
        except Exception as e:  # show the reason on the page instead of failing it
            error = str(e)[:300]
    names = sorted(set(local) | set(remote or {}))
    return {
        "prefix": prefix,
        "bucket": settings.supabase_bucket if blobs.enabled() else None,
        "bucket_error": error,
        "files": [{"name": n, "local_bytes": local.get(n), "bucket_bytes": (remote or {}).get(n)} for n in names],
    }


@app.get("/api/runs/{rid}/files")
def run_files(rid: str, owner: Owner) -> dict:
    _run_or_404(rid, owner)
    return _files(store.run_dir(rid))


@app.get("/api/policies/{pid}/files")
def policy_files(pid: str, owner: Owner) -> dict:
    _policy_or_404(pid, owner)
    return _files(store.policy_dir(pid))


# ---------------------------------------------------------------------------- frontend (production build)
_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if settings.frontend_url:
    # The web app is hosted elsewhere (Vercel): send page visits there, so no stale copy is served here.
    @app.get("/{path:path}", include_in_schema=False)
    def to_frontend(path: str) -> RedirectResponse:
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return RedirectResponse(settings.frontend_url + "/", status_code=307)

elif _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        f = _dist / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(_dist / "index.html")
