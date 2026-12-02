"""Visitors can compile policies on their own Groq (+ optional Gemini) keys.

The keys are used for that upload only: they lift the daily limit, never count against it, and are never written
to the database, the data folder or the audit log, even when a provider error repeats them. Runs in a fresh
interpreter because settings are read when the app is imported.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
GROQ_KEY = "gsk_TESTKEY_0123456789abcdefghijklmnop"
GEMINI_KEY = "AIzaTESTKEY_0123456789abcdefghijklmnopq"

SCENARIO = r"""
import json, time, os, pathlib
import jwt
from fastapi.testclient import TestClient
import app.main as main
from app import llm as llm_mod
from app.policy.mock_llm import golden_mock

GROQ, GEMINI = os.environ["T_GROQ"], os.environ["T_GEMINI"]
SECRET = "test-secret-at-least-32-bytes-long!!"
tok = jwt.encode({"sub": "carol-uuid", "aud": "authenticated", "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256")
H = {"Authorization": f"Bearer {tok}"}
c = TestClient(main.app)
out = {}

checked, built = [], []
async def fake_check(groq, gemini):   # the real check calls Groq/Gemini; the format rules are tested below
    checked.append((groq == GROQ, gemini == GEMINI))
main._check_own_keys = fake_check
def fake_client(groq, gemini=""):
    built.append((groq == GROQ, gemini == GEMINI))
    return golden_mock()
llm_mod.client_for_keys = fake_client

def wait(pid):
    for _ in range(600):
        r = c.get(f"/api/policies/{pid}", headers=H).json()
        if r["status"] in ("published", "failed"):
            return r
        time.sleep(0.1)
    raise AssertionError(pid)

txt = ("policy_c_conditional.pdf", pathlib.Path("../samples/policies/policy_c_conditional.pdf").read_bytes(), "application/pdf")
own = {**H, "X-Groq-Key": GROQ, "X-Gemini-Key": GEMINI}

# limit is 1 a day: an own-key upload neither needs nor uses it
r = c.post("/api/policies", headers=own, files={"file": txt})
out["own_1"] = r.status_code
out["own_1_llm_at_upload"] = r.json().get("llm")
p = wait(r.json()["id"])
out["own_1_llm"] = p["llm"]
out["shared_1"] = c.post("/api/policies", headers=H, files={"file": txt}).status_code   # still allowed
out["shared_2"] = c.post("/api/policies", headers=H, files={"file": txt}).status_code   # now over the limit
out["own_2"] = c.post("/api/policies", headers=own, files={"file": txt}).status_code    # keys lift the limit
out["checked"], out["built"] = checked, built

# a provider error that repeats the key is scrubbed before it is stored
class Leaky:
    name = "groq"
    def generate_json(self, *a, **k):
        raise llm_mod.LLMError(f"groq error 401: invalid api key {GROQ}")
llm_mod.client_for_keys = lambda g, m="": Leaky()
r = c.post("/api/policies", headers=own, files={"file": txt})
out["leak"] = wait(r.json()["id"])["error"]
print("RESULT" + json.dumps(out))
"""

SCENARIO_CHECKS = r"""
import json, time, jwt
from fastapi.testclient import TestClient
import app.main as main
SECRET = "test-secret-at-least-32-bytes-long!!"
tok = jwt.encode({"sub": "dave-uuid", "aud": "authenticated", "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256")
H = {"Authorization": f"Bearer {tok}"}
c = TestClient(main.app)
txt = ("policy.txt", b"Rules", "text/plain")
def up(extra):
    r = c.post("/api/policies", headers={**H, **extra}, files={"file": txt})
    return r.status_code, r.json().get("detail", "")
out = {"gemini_only": up({"X-Gemini-Key": "AIzaSomething123"}),
       "spaces": up({"X-Groq-Key": "gsk_abc def"}),
       "too_long": up({"X-Groq-Key": "g" * 300}),
       "policies_after": len(c.get("/api/policies", headers=H).json())}
print("RESULT" + json.dumps(out))
"""


def _env(tmp: str) -> dict:
    return {**os.environ, "LLM_PROVIDER": "mock", "DATABASE_URL": "", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
            "DATA_DIR": tmp, "NER_ENABLED": "false", "AUTH": "supabase",
            "SUPABASE_JWT_SECRET": "test-secret-at-least-32-bytes-long!!", "POLICY_UPLOADS_PER_DAY": "1",
            "T_GROQ": GROQ_KEY, "T_GEMINI": GEMINI_KEY}


def _run(script: str, env: dict) -> dict:
    p = subprocess.run([sys.executable, "-c", script], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT")), None)
    assert line, p.stderr[-3000:]
    return json.loads(line[len("RESULT"):]), p.stdout + p.stderr


def test_own_keys_lift_the_limit_and_are_never_stored():
    tmp = tempfile.mkdtemp(prefix="pac-test-")
    out, logs = _run(SCENARIO, _env(tmp))

    assert out["own_1"] == 202 and out["own_1_llm_at_upload"] == "waiting · your key"
    assert out["own_1_llm"].endswith("your key")
    assert (out["shared_1"], out["shared_2"], out["own_2"]) == (202, 429, 202)
    assert out["checked"] and all(g and m for g, m in out["checked"])  # both keys reached the check unchanged
    assert out["built"] and all(g and m for g, m in out["built"])
    assert GROQ_KEY not in out["leak"] and "[your key]" in out["leak"]

    # the keys appear nowhere on disk (database, uploaded files, caches) and not in the server's output
    for f in Path(tmp).rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert GROQ_KEY.encode() not in data and GEMINI_KEY.encode() not in data, f
    assert GROQ_KEY not in logs and GEMINI_KEY not in logs


def test_own_key_format_checks():
    out, _ = _run(SCENARIO_CHECKS, _env(tempfile.mkdtemp(prefix="pac-test-")))
    assert out["gemini_only"][0] == 400 and "Groq key is needed" in out["gemini_only"][1]
    assert out["spaces"][0] == 400 and out["too_long"][0] == 400
    assert out["policies_after"] == 0  # nothing was created for a refused upload
