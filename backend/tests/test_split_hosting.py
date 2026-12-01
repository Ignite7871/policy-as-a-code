"""Frontend on Vercel, API elsewhere: CORS for the Vercel origins, and "/" redirecting to the frontend.

Settings are read when the app is first imported, so each case runs in a fresh interpreter with its own env.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

PROBE = r"""
import json
from fastapi.testclient import TestClient
from app.main import app
c = TestClient(app)
out = {}
for origin in ["https://policy-as-a-code.vercel.app", "https://policy-as-a-code-git-x-team.vercel.app", "https://evil.example"]:
    r = c.get("/api/health", headers={"Origin": origin})
    out[origin] = r.headers.get("access-control-allow-origin")
r = c.get("/", follow_redirects=False)
out["root"] = [r.status_code, r.headers.get("location")]
r = c.get("/api/does-not-exist", follow_redirects=False)
out["api_unknown"] = r.status_code
print("RESULT" + json.dumps(out))
"""


def _probe(**env: str) -> dict:
    e = {**os.environ, "LLM_PROVIDER": "mock", "DATABASE_URL": "", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
         "DATA_DIR": tempfile.mkdtemp(prefix="pac-test-"), "NER_ENABLED": "false", **env}
    p = subprocess.run([sys.executable, "-c", PROBE], cwd=BACKEND, env=e, capture_output=True, text=True, timeout=120)
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT")), None)
    assert line, p.stderr[-2000:]
    return json.loads(line[len("RESULT"):])


def test_vercel_origins_allowed_and_root_redirects():
    out = _probe(CORS_ORIGIN_REGEX=r"https://policy-as-(a-)?code[a-z0-9-]*\.vercel\.app",
                 FRONTEND_URL="https://policy-as-a-code.vercel.app/")
    assert out["https://policy-as-a-code.vercel.app"] == "https://policy-as-a-code.vercel.app"
    assert out["https://policy-as-a-code-git-x-team.vercel.app"] == "https://policy-as-a-code-git-x-team.vercel.app"
    assert out["https://evil.example"] is None
    assert out["root"] == [307, "https://policy-as-a-code.vercel.app/"]
    assert out["api_unknown"] == 404  # API paths are never redirected


def test_without_settings_no_cross_origin_and_no_redirect():
    out = _probe(CORS_ORIGIN_REGEX="", FRONTEND_URL="")
    assert out["https://policy-as-a-code.vercel.app"] is None
    assert out["root"][0] != 307
