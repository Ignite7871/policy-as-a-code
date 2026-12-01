"""Each visitor sees only their own policies, scans, exceptions and audit log (AUTH=supabase).

Tokens are signed here with a test secret, the way Supabase signs them with a legacy shared secret, so the real
verification path runs. Settings are read when the app is imported, so the scenario runs in a fresh interpreter.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SCENARIO = r"""
import json, time
import jwt
import polars as pl
from fastapi.testclient import TestClient
from app.main import app

SECRET = "test-secret-at-least-32-bytes-long!!"
def token(sub, secret=SECRET, exp_in=3600, aud="authenticated"):
    return jwt.encode({"sub": sub, "aud": aud, "role": "authenticated", "is_anonymous": True,
                       "exp": int(time.time()) + exp_in}, secret, algorithm="HS256")
H = lambda sub: {"Authorization": f"Bearer {token(sub)}"}
alice, bob = H("alice-uuid"), H("bob-uuid")
c = TestClient(app)
out = {}

def wait(url, h):
    for _ in range(600):
        r = c.get(url, headers=h).json()
        if r["status"] in ("done", "failed", "published"):
            return r
        time.sleep(0.1)
    raise AssertionError(url)

# public endpoints need no sign-in; data endpoints do
out["health"] = c.get("/api/health").status_code
out["examples"] = [e["key"] for e in c.get("/api/examples").json()]
out["example_pdf"] = c.get("/api/examples/A.pdf").status_code
out["no_token"] = c.get("/api/policies").status_code
out["system_anonymous"] = c.get("/api/system").json()
out["bad_signature"] = c.get("/api/policies", headers={"Authorization": f"Bearer {token('x', secret='another-secret-that-is-long-enough')}"}).status_code
out["expired"] = c.get("/api/policies", headers={"Authorization": f"Bearer {token('x', exp_in=-60)}"}).status_code
out["wrong_audience"] = c.get("/api/policies", headers={"Authorization": f"Bearer {token('x', aud='anon')}"}).status_code

# alice: an example policy, a scan, an exception
pol = c.post("/api/examples/A", headers=alice).json()
csv = pl.DataFrame({"record_id": ["1", "2"], "full_name": ["Priya Shah", "Tom Lee"], "ni_number": ["QQ123456C", ""]}).write_csv()
run = c.post("/api/runs", headers=alice, data={"policy_id": pol["id"]}, files={"file": ("d.csv", csv.encode(), "text/csv")}).json()
run = wait(f"/api/runs/{run['id']}", alice)
exc = c.post("/api/exceptions", headers=alice, json={"record_id": "1", "rule_ids": ["DI-05"], "expires_on": "2099-01-01", "approval_ref": "A-1"}).json()
out["alice"] = {"policy_status": pol["status"], "policy_llm": pol["llm"], "run_status": run["status"],
                "policies": len(c.get("/api/policies", headers=alice).json()), "runs": len(c.get("/api/runs", headers=alice).json()),
                "exceptions": len(c.get("/api/exceptions", headers=alice).json()),
                "audit_events": sorted({a["event"] for a in c.get("/api/audit", headers=alice).json()}),
                "tables": c.get("/api/system", headers=alice).json()["tables"],
                "download": c.get(f"/api/runs/{run['id']}/download/approved.csv", headers=alice).status_code}

# bob sees none of it and cannot reach it by id
out["bob"] = {"policies": c.get("/api/policies", headers=bob).json(), "runs": c.get("/api/runs", headers=bob).json(),
              "exceptions": c.get("/api/exceptions", headers=bob).json(), "audit": c.get("/api/audit", headers=bob).json(),
              "tables": c.get("/api/system", headers=bob).json()["tables"],
              "get_policy": c.get(f"/api/policies/{pol['id']}", headers=bob).status_code,
              "policy_source": c.get(f"/api/policies/{pol['id']}/source", headers=bob).status_code,
              "get_run": c.get(f"/api/runs/{run['id']}", headers=bob).status_code,
              "records": c.get(f"/api/runs/{run['id']}/records", headers=bob).status_code,
              "record": c.get(f"/api/runs/{run['id']}/records/0", headers=bob).status_code,
              "download": c.get(f"/api/runs/{run['id']}/download/approved.csv", headers=bob).status_code,
              "run_files": c.get(f"/api/runs/{run['id']}/files", headers=bob).status_code,
              "scan_with_alices_policy": c.post("/api/runs", headers=bob, data={"policy_id": pol["id"]},
                                                files={"file": ("d.csv", csv.encode(), "text/csv")}).status_code,
              "delete_alices_exception": c.delete(f"/api/exceptions/{exc['id']}", headers=bob).status_code}
out["alice_exception_still_there"] = len(c.get("/api/exceptions", headers=alice).json())

# per-workspace upload limit (POLICY_UPLOADS_PER_DAY=1 in this scenario); the limit is per user
txt = ("policy.txt", b"Training Data Privacy Standard\nDI-01 Full name FLAG", "text/plain")
out["upload_1"] = c.post("/api/policies", headers=alice, files={"file": txt}).status_code
out["upload_2"] = c.post("/api/policies", headers=alice, files={"file": txt}).status_code
out["upload_other_user"] = c.post("/api/policies", headers=bob, files={"file": txt}).status_code
print("RESULT" + json.dumps(out))
"""


def test_each_visitor_sees_only_their_own_data():
    env = {**os.environ, "LLM_PROVIDER": "mock", "DATABASE_URL": "", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
           "DATA_DIR": tempfile.mkdtemp(prefix="pac-test-"), "NER_ENABLED": "false", "AUTH": "supabase",
           "SUPABASE_JWT_SECRET": "test-secret-at-least-32-bytes-long!!", "POLICY_UPLOADS_PER_DAY": "1"}
    p = subprocess.run([sys.executable, "-c", SCENARIO], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT")), None)
    assert line, p.stderr[-3000:]
    out = json.loads(line[len("RESULT"):])

    assert out["health"] == 200 and out["examples"] == ["A", "B", "C"] and out["example_pdf"] == 200
    assert out["system_anonymous"] == {"database": "sqlite", "database_ok": True, "file_storage": "local disk"}  # no workspace data
    assert out["no_token"] == out["bad_signature"] == out["expired"] == out["wrong_audience"] == 401

    a = out["alice"]
    assert a["policy_status"] == "published" and a["policy_llm"].startswith("none") and a["run_status"] == "done"
    assert (a["policies"], a["runs"], a["exceptions"]) == (1, 1, 1) and a["download"] == 200
    assert {"example_policy_added", "dataset_uploaded", "run_completed", "exception_registered"} <= set(a["audit_events"])
    assert a["tables"]["policies"] == 1 and a["tables"]["audit"] >= 4

    b = out["bob"]
    assert b["policies"] == b["runs"] == b["exceptions"] == b["audit"] == []
    assert b["tables"] == {"policies": 0, "runs": 0, "exceptions": 0, "audit": 0}
    for k in ("get_policy", "policy_source", "get_run", "records", "record", "download", "run_files", "delete_alices_exception"):
        assert b[k] == 404, (k, b[k])
    assert b["scan_with_alices_policy"] == 400
    assert out["alice_exception_still_there"] == 1

    assert (out["upload_1"], out["upload_2"], out["upload_other_user"]) == (202, 429, 202)
