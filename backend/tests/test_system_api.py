"""The live system endpoints behind the "How it works" page (offline, local storage only)."""
from __future__ import annotations

import os
import tempfile

os.environ["LLM_PROVIDER"] = "mock"
os.environ["DATABASE_URL"] = ""
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_KEY"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="pac-test-"))

from fastapi.testclient import TestClient  # noqa: E402

from app import store  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def test_system_reports_tables_and_jobs():
    before = client.get("/api/system").json()
    assert before["database"] == "sqlite" and before["file_storage"] == "local disk" and before["bucket"] is None
    assert set(before["tables"]) == {"policies", "runs", "exceptions", "audit"}
    assert before["worker_threads"] == 2
    assert before["storage_check"] == {"ok": None, "error": None}
    assert set(before["active"]) == {"policies_compiling", "scans_running"}
    store.audit("test_event", owner="local")
    after = client.get("/api/system").json()
    assert after["tables"]["audit"] == before["tables"]["audit"] + 1
    assert after["last_audit_seq"] > before["last_audit_seq"]


def test_files_lists_local_copies():
    p = store.create_policy("x.txt", "local")
    (store.policy_dir(p["id"]) / "source.txt").write_text("hello", encoding="utf-8")
    r = client.get(f"/api/policies/{p['id']}/files").json()
    assert r["prefix"] == f"policies/{p['id']}" and r["bucket"] is None
    assert r["files"] == [{"name": "source.txt", "local_bytes": 5, "bucket_bytes": None}]
    assert client.get("/api/policies/nope/files").status_code == 404
    assert client.get("/api/runs/nope/files").status_code == 404


def test_supabase_headers_by_key_type(monkeypatch):
    from types import SimpleNamespace

    from app import blobs

    monkeypatch.setattr(blobs, "settings", SimpleNamespace(supabase_key="sb_secret_abc123"))
    assert blobs._headers() == {"apikey": "sb_secret_abc123"}  # new keys are not JWTs: no Bearer
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.sig"
    monkeypatch.setattr(blobs, "settings", SimpleNamespace(supabase_key=jwt))
    assert blobs._headers({"x-upsert": "true"}) == {"apikey": jwt, "Authorization": f"Bearer {jwt}", "x-upsert": "true"}
