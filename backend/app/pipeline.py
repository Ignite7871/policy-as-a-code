"""Background jobs: compile a policy, and scan a dataset end to end."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl

from . import blobs, store
from .config import settings
from .detect.detector import DatasetProfile, detect, profile_dataset
from .engine.evaluate import ExceptionEntry, evaluate, exception_for
from .engine.remediate import Remediator
from .llm import LLMError, get_llm
from .policy.compile import compile_policy
from .policy.gates import GATE3_METHOD
from .policy.parse import IMAGE_SUFFIXES, parse_policy
from .policy.schema import PolicyIR

log = logging.getLogger(__name__)
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")


# ---------------------------------------------------------------------------- policies
def _scrub(text: str, secrets: tuple[str, ...]) -> str:
    """Remove a visitor's API keys from any text before it is stored (errors can echo request details)."""
    for s in secrets:
        if s:
            text = text.replace(s, "[your key]")
    return text


def compile_policy_job(pid: str, filename: str, data: bytes, llm=None, own_keys: tuple[str, ...] = ()) -> None:
    """``llm`` is a client built from the visitor's own keys (``own_keys``), or None for the shared server client."""
    from .llm import own_keys_in_use

    with own_keys_in_use(own_keys):  # server logs blank the keys out while this job runs
        _compile_policy_job(pid, filename, data, llm, own_keys)


def _compile_policy_job(pid: str, filename: str, data: bytes, llm, own_keys: tuple[str, ...]) -> None:
    try:
        store.update_policy(pid, message="Reading document (photos and scans are read with OCR, which takes longer)" if filename.lower().endswith(IMAGE_SUFFIXES) else "Reading document", progress=0.02)
        parsed = parse_policy(filename, data)
        src = store.policy_dir(pid) / "source.txt"
        src.write_text(parsed.text, encoding="utf-8")
        blobs.put_many([src])
        own = llm is not None
        if llm is None:
            llm = get_llm()
        label = " · your key" if own else ""
        store.update_policy(pid, llm=llm.name + label)
        before = dict(getattr(llm, "used", {}))
        res = compile_policy(parsed, llm, progress=lambda p, m: store.update_policy(pid, progress=round(p, 3), message=m))
        used = {m: n - before.get(m, 0) for m, n in getattr(llm, "used", {}).items() if n - before.get(m, 0) > 0}
        if used:
            store.update_policy(pid, llm=", ".join(f"{m} ×{n}" for m, n in used.items()) + label)
        gates = [g.to_dict() for g in res.gates]
        code = store.policy_code_key(res.ir.policy_id if res.ir and res.ir.policy_id else Path(filename).stem)[:80]
        name = (res.ir.policy_name if res.ir and res.ir.policy_name else Path(filename).stem)[:200]
        if res.published and res.ir:
            version = store.next_policy_version(code, (store.get_policy(pid) or {}).get("owner_id") or "")
            store.update_policy(
                pid, status="published", policy_code=code, name=name, version=version, ir=json.loads(res.ir.model_dump_json()),
                gates=gates, rule_count=len(res.ir.rules), published_at=store.now(), progress=1.0,
                message=f"Published as version {version}", error=None,
            )
            store.audit("policy_published", policy_id=pid, policy_code=code, version=version, rules=len(res.ir.rules),
                        gates={g["gate"]: g["passed"] for g in gates}, vote=res.vote, attempts=res.attempts, llm=llm.name, own_key=own,
                        gate3_method=GATE3_METHOD, judgements=[j["text"] for j in res.judgements])
        else:
            store.update_policy(
                pid, status="failed", policy_code=code, name=name, gates=gates,
                ir=json.loads(res.ir.model_dump_json()) if res.ir else None,
                rule_count=len(res.ir.rules) if res.ir else 0, progress=1.0,
                message="Not published: a gate failed. The previous version stays active.",
                error=_scrub(res.error or "", own_keys) or None,
            )
            store.audit("policy_rejected", policy_id=pid, policy_code=code, error=_scrub(res.error or "", own_keys) or None,
                        gates={g["gate"]: g["passed"] for g in gates}, attempts=res.attempts)
    except (LLMError, ValueError) as e:
        msg = _scrub(str(e), own_keys)
        store.update_policy(pid, status="failed", progress=1.0, message="Failed", error=msg)
        store.audit("policy_failed", policy_id=pid, error=msg)
    except Exception as e:  # pragma: no cover - defensive
        log.error("policy job crashed: %s", _scrub(f"{type(e).__name__}: {e}", own_keys))
        msg = _scrub(f"{e}\n{traceback.format_exc()[-1500:]}", own_keys)
        store.update_policy(pid, status="failed", progress=1.0, message="Crashed", error=msg)
        store.audit("policy_failed", policy_id=pid, error=_scrub(str(e), own_keys))


def policy_verification(policy: dict) -> dict:
    """How a published rule set was verified, and the ambiguities resolved automatically when it was published."""
    if is_example(policy):
        return {"gate3_method": "hand-checked", "current": True, "judgements": [],
                "note": "Example rule set, written and checked by hand for this example policy. It was added without "
                        "an LLM, so the automated gates did not run; upload the PDF yourself to see them work."}
    g3 = next((g for g in policy.get("gates") or [] if str(g.get("gate", "")).startswith("3")), {}) or {}
    details = g3.get("details") or {}
    method = details.get("method") or "llm-judge-v1"
    return {
        "gate3_method": method,
        "current": method == GATE3_METHOD,
        "note": "" if method == GATE3_METHOD else
        "Published under the earlier Gate 3 (an LLM judge compared restated rules). Recompile the policy to verify it "
        "with the exact check.",
        "judgements": [j.get("text", "") for j in details.get("judgements", [])],
    }


EXAMPLE_LLM = "none (hand-checked example)"


def is_example(policy: dict) -> bool:
    return policy.get("llm") == EXAMPLE_LLM


def add_example_policy(key: str, owner: str) -> dict:
    """Publish one of the example policies with its hand-checked rule set, without an LLM, so a new workspace can
    scan straight away (the free LLM tier allows only a few compiles a day). Recorded as an example, not a compile."""
    from .policy.golden import GOLDEN

    ir = PolicyIR.model_validate(GOLDEN[key])
    pdf = EXAMPLE_PDFS[key]
    p = store.create_policy(pdf.name, owner)
    pid = p["id"]
    src = store.policy_dir(pid) / "source.pdf"
    src.write_bytes(pdf.read_bytes())
    blobs.put_many([src])
    code = store.policy_code_key(ir.policy_id or ir.policy_name)[:80]
    version = store.next_policy_version(code, owner)
    gates = [{"gate": "Hand-checked example", "passed": True, "problems": [], "warnings": [], "details": {},
              "summary": "Rule set written and checked by hand for this example policy; no LLM was used."}]
    store.update_policy(pid, status="published", policy_code=code, name=ir.policy_name, version=version,
                        ir=json.loads(ir.model_dump_json()), gates=gates, rule_count=len(ir.rules),
                        published_at=store.now(), progress=1.0, llm=EXAMPLE_LLM,
                        message=f"Example added as version {version}", error=None)
    store.audit("example_policy_added", policy_id=pid, example=key, policy_code=code, version=version, rules=len(ir.rules))
    return store.get_policy(pid)


EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "samples" / "policies"
EXAMPLE_PDFS = {"A": EXAMPLES_DIR / "policy_a_table.pdf", "B": EXAMPLES_DIR / "policy_b_prose.pdf",
                "C": EXAMPLES_DIR / "policy_c_conditional.pdf"}
EXAMPLE_INFO = {
    "A": ("Training Data Privacy Standard", "Rules in tables, based on UK GDPR"),
    "B": ("Health Research Data Release Policy", "Rules written as paragraphs, based on HIPAA Safe Harbor"),
    "C": ("Customer Analytics Data Rules", "Numbered IF/THEN conditions with different priorities"),
}


def load_ir(policy: dict) -> PolicyIR:
    return PolicyIR.model_validate(policy["ir"])


# ---------------------------------------------------------------------------- datasets
def read_dataset(path: Path) -> pl.DataFrame:
    """Read everything as text: phone numbers and IDs keep their leading zeros."""
    name = path.name.lower()
    if name.endswith(".csv"):
        return pl.read_csv(path, infer_schema=False, encoding="utf8-lossy")
    if name.endswith((".xlsx", ".xls")):
        df = pl.read_excel(path, infer_schema_length=0)
        return df.with_columns(pl.all().cast(pl.Utf8))
    if name.endswith(".parquet"):
        return pl.read_parquet(path).with_columns(pl.all().cast(pl.Utf8))
    if name.endswith((".json", ".jsonl")):
        df = pl.read_ndjson(path) if name.endswith(".jsonl") else pl.read_json(path)
        return df.with_columns(pl.all().cast(pl.Utf8))
    raise ValueError("Unsupported dataset format. Use CSV, XLSX, Parquet or JSON.")


def _set(rid: str, p: float, msg: str) -> None:
    store.update_run(rid, progress=round(p, 3), message=msg)


def scan_dataset_job(rid: str, upload: Path) -> None:
    t0 = time.time()
    run = store.get_run(rid)
    try:
        policy = store.get_policy(run["policy_id"])
        if not policy or policy["status"] != "published":
            raise ValueError("The selected policy has no published rule set")
        ir = load_ir(policy)
        rdir = store.run_dir(rid)
        store.update_run(rid, status="running")
        store.audit("run_started", run_id=rid, policy_id=policy["id"], dataset=run["dataset_name"],
                    policy_code=policy["policy_code"], policy_version=policy["version"])

        _set(rid, 0.02, "Reading dataset")
        df = read_dataset(upload)
        if df.height == 0:
            raise ValueError("The dataset has no rows")
        df = df.with_row_index("_row")
        profile = profile_dataset(df.drop("_row").head(5000), ir)
        idc = profile.id_column
        df = df.with_columns(
            (pl.col(idc).cast(pl.Utf8) if idc else pl.format("REC-{}", (pl.col("_row") + 1).cast(pl.Utf8).str.pad_start(6, "0")))
            .alias("_record_id")
        )
        df.write_parquet(rdir / "input.parquet")
        store.update_run(rid, total_rows=df.height, profile=profile.to_dict())

        # ---- detect + decide, chunk by chunk
        n = df.height
        chunk = max(1000, settings.chunk_rows)
        parts = []
        for start in range(0, n, chunk):
            part = df.slice(start, chunk)
            _set(rid, 0.05 + 0.55 * start / n, f"Scanning rows {start + 1:,}–{min(start + chunk, n):,} of {n:,}")
            data = part.drop("_row", "_record_id")
            flags = detect(data, profile, ir, use_ner=settings.ner_enabled)
            res = evaluate(data, flags, profile, ir)
            parts.append(pl.concat([part.select("_row", "_record_id"), res], how="horizontal"))
        results = pl.concat(parts).rename({"decision": "initial_decision"})

        # ---- exceptions for BLOCK records (granted outside the product, recorded in the register, checked here)
        _set(rid, 0.62, "Checking exception register")
        entries: dict[str, list[ExceptionEntry]] = {}
        for e in store.list_exceptions(run["owner_id"]):
            entries.setdefault(str(e["record_id"]), []).append(
                ExceptionEntry(str(e["record_id"]), e["rule_ids"] or ["*"], e["expires_on"], e["approval_ref"]))
        block_rules = {r.rule_id for r in ir.rules if r.decision == "BLOCK"}
        today = dt.date.today()
        exc_ref: list[str | None] = []
        for rec_id, trig, dec in results.select("_record_id", "triggered", "initial_decision").iter_rows():
            ref = None
            if dec == "BLOCK" and entries:
                e = exception_for(rec_id, [t for t in trig if t in block_rules], entries, today)
                ref = e.approval_ref if e else None
            exc_ref.append(ref)
        results = results.with_columns(pl.Series("exception_ref", exc_ref, dtype=pl.Utf8))

        # ---- remediate FLAG records, then re-scan them
        flag_rows = results.filter(pl.col("initial_decision") == "FLAG")
        remediated = None
        status_map: dict[int, tuple[str, str]] = {}
        if flag_rows.height:
            rem = Remediator(settings.token_secret(), settings.ner_enabled)
            fixed_parts = []
            rows = flag_rows["_row"].to_list()
            for i in range(0, len(rows), chunk):
                _set(rid, 0.65 + 0.25 * i / len(rows), f"Remediating flagged records ({i + 1:,} of {len(rows):,})")
                idx = rows[i : i + chunk]
                orig = df.filter(pl.col("_row").is_in(idx)).sort("_row")
                trig = flag_rows.filter(pl.col("_row").is_in(idx)).sort("_row")["triggered"].to_list()
                fixed, methods = rem.remediate(orig.drop("_row", "_record_id"), trig, profile, ir)
                # re-scan the remediated rows with the same rules
                flags2 = detect(fixed, profile, ir, use_ner=settings.ner_enabled)
                res2 = evaluate(fixed, flags2, profile, ir)
                for r_, m_, d_, t_ in zip(orig["_row"].to_list(), methods, res2["decision"].to_list(), res2["triggered"].to_list()):
                    if d_ == "PASS":
                        status_map[r_] = ("completed", m_)
                    else:
                        status_map[r_] = ("removed", f"{m_}; still matched {', '.join(t_)} after remediation")
                fixed_parts.append(pl.concat([orig.select("_row", "_record_id"), fixed], how="horizontal"))
            remediated = pl.concat(fixed_parts)

        # ---- final decision and status per record
        _set(rid, 0.92, "Writing approved dataset and evidence")
        rows_ = results["_row"].to_list()
        init = results["initial_decision"].to_list()
        refs = results["exception_ref"].to_list()
        final, status, methods = [], [], []
        for r_, d_, ref in zip(rows_, init, refs):
            if d_ == "PASS":
                final.append("PASS"); status.append("not required"); methods.append("")
            elif d_ == "FLAG":
                st, m_ = status_map.get(r_, ("removed", "remediation failed"))
                final.append("FLAG"); status.append(st); methods.append(m_)
            elif ref:
                final.append(ir.exception_decision); status.append("exception approved"); methods.append(f"exception {ref}")
            else:
                final.append("BLOCK"); status.append("removed"); methods.append("record excluded")
        results = results.with_columns(
            pl.Series("decision", final), pl.Series("remediation_status", status), pl.Series("remediation_methods", methods),
        )
        results.write_parquet(rdir / "results.parquet")

        # approved = untouched PASS + remediated FLAG that re-scanned clean + exception-approved
        data_cols = [c for c in df.columns if c not in ("_row",)]
        keep_pass = df.join(results.filter(pl.col("decision") == "PASS").select("_row"), on="_row")
        keep_exc = df.join(results.filter(pl.col("remediation_status") == "exception approved").select("_row"), on="_row")
        frames = [keep_pass, keep_exc]
        if remediated is not None:
            ok_rows = [r for r, (s, _) in status_map.items() if s == "completed"]
            frames.append(remediated.filter(pl.col("_row").is_in(ok_rows)))
        approved = pl.concat([f.select(["_row", *data_cols]) for f in frames], how="diagonal_relaxed").sort("_row").drop("_row")
        approved = approved.rename({"_record_id": "record_id"}) if "record_id" not in approved.columns else approved.drop("_record_id")
        approved.write_parquet(rdir / "approved.parquet")
        approved.write_csv(rdir / "approved.csv")

        counts = {
            "total": n,
            "PASS": int((results["initial_decision"] == "PASS").sum()),
            "FLAG": int((results["initial_decision"] == "FLAG").sum()),
            "BLOCK": int((results["initial_decision"] == "BLOCK").sum()),
            "EXCEPTION": int((results["remediation_status"] == "exception approved").sum()),
            "remediated": int((results["remediation_status"] == "completed").sum()),
            "removed": int((results["remediation_status"] == "removed").sum()),
            "approved_rows": approved.height,
        }
        rule_counts = (
            results.select(pl.col("triggered").explode().alias("rule")).drop_nulls().group_by("rule").len()
            .sort("len", descending=True)
        )
        counts["by_rule"] = {r: int(c) for r, c in rule_counts.iter_rows()}

        verification = policy_verification(policy)
        approver = (f"automated: {policy['policy_code']} v{policy['version']} (4 gates passed"
                    + ("" if verification["current"] else ", under the earlier Gate 3") + ")")
        evidence = results.select(
            pl.lit(run["dataset_name"]).alias("dataset_name"),
            pl.lit(dt.datetime.now().strftime("%Y-%m-%d")).alias("scan_date"),
            pl.col("_record_id").alias("record_id"),
            pl.col("triggered").list.join("; ").alias("triggered_rule_ids"),
            pl.col("initial_decision"),
            pl.col("decision"),
            pl.col("remediation_status"),
            pl.col("remediation_methods"),
            pl.when(pl.col("exception_ref").is_not_null()).then(pl.col("exception_ref")).otherwise(pl.lit(approver)).alias("approver"),
        )
        evidence.write_csv(rdir / "evidence.csv")

        sha = hashlib.sha256((rdir / "approved.parquet").read_bytes()).hexdigest()
        manifest = {
            "run_id": rid, "dataset_name": run["dataset_name"], "source_file": run["filename"],
            "scanned_at": store.now(), "rule_set": {"policy_id": policy["id"], "policy_code": policy["policy_code"],
            "version": policy["version"], "rules": policy["rule_count"], "verification": verification},
            "counts": counts, "approved_sha256": sha, "ner_enabled": settings.ner_enabled,
            "remediation_methods_used": sorted({m.split(":")[0] for ms in methods for m in ms.split("; ") if m}),
        }
        (rdir / "manifest.json").write_text(json.dumps(manifest, indent=2))
        if blobs.enabled():
            _set(rid, 0.97, "Saving results to storage")
            blobs.put_many([rdir / f for f in ("input.parquet", "results.parquet", "approved.parquet", "approved.csv",
                                               "evidence.csv", "manifest.json")])
        dur = round(time.time() - t0, 2)
        store.update_run(rid, status="done", progress=1.0, message="Complete", counts=counts, finished_at=store.now(), duration_s=dur)
        store.audit("run_completed", run_id=rid, policy_id=policy["id"], counts={k: v for k, v in counts.items() if k != "by_rule"},
                    approved_sha256=sha, duration_s=dur)
    except Exception as e:
        log.exception("run failed")
        store.update_run(rid, status="failed", progress=1.0, message="Failed", error=str(e)[:2000], finished_at=store.now())
        store.audit("run_failed", run_id=rid, error=str(e)[:500])
    finally:
        try:
            upload.unlink(missing_ok=True)
        except OSError:
            pass


def run_profile(run: dict) -> DatasetProfile:
    return DatasetProfile.from_dict(run["profile"])
