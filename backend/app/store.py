"""Metadata storage: SQLite locally, Postgres (Supabase) when DATABASE_URL is set.

The rest of the app only uses the functions in this module. The audit table is
append-only: this module has no update or delete for it, and database triggers
reject any attempt.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import settings

log = logging.getLogger(__name__)
_lock = threading.RLock()

SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS policies (
  id TEXT PRIMARY KEY, filename TEXT, policy_code TEXT, name TEXT, version INTEGER,
  status TEXT, progress REAL, message TEXT, error TEXT,
  created_at TEXT, published_at TEXT, rule_count INTEGER, ir_json TEXT, gates_json TEXT, llm TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, seq INTEGER, policy_id TEXT, dataset_name TEXT, filename TEXT,
  status TEXT, progress REAL, message TEXT, error TEXT,
  created_at TEXT, finished_at TEXT, total_rows INTEGER, counts_json TEXT, profile_json TEXT, duration_s REAL
);
CREATE TABLE IF NOT EXISTS exceptions (
  id TEXT PRIMARY KEY, record_id TEXT, rule_ids TEXT, expires_on TEXT, approval_ref TEXT, note TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, event TEXT, policy_id TEXT, run_id TEXT, details_json TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS policies (
  id TEXT PRIMARY KEY, filename TEXT, policy_code TEXT, name TEXT, version INTEGER,
  status TEXT, progress DOUBLE PRECISION, message TEXT, error TEXT,
  created_at TEXT, published_at TEXT, rule_count INTEGER, ir_json TEXT, gates_json TEXT, llm TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, seq INTEGER, policy_id TEXT, dataset_name TEXT, filename TEXT,
  status TEXT, progress DOUBLE PRECISION, message TEXT, error TEXT,
  created_at TEXT, finished_at TEXT, total_rows INTEGER, counts_json TEXT, profile_json TEXT, duration_s DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS exceptions (
  id TEXT PRIMARY KEY, record_id TEXT, rule_ids TEXT, expires_on TEXT, approval_ref TEXT, note TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
  seq BIGSERIAL PRIMARY KEY, ts TEXT, event TEXT, policy_id TEXT, run_id TEXT, details_json TEXT
);
CREATE OR REPLACE FUNCTION pac_audit_append_only() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'audit log is append-only'; END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS audit_no_change ON audit;
CREATE TRIGGER audit_no_change BEFORE UPDATE OR DELETE ON audit FOR EACH ROW EXECUTE FUNCTION pac_audit_append_only();
ALTER TABLE policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE exceptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit ENABLE ROW LEVEL SECURITY;
"""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def data_dir() -> Path:
    d = settings.data_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def policy_dir(pid: str) -> Path:
    p = data_dir() / "policies" / pid
    p.mkdir(parents=True, exist_ok=True)
    return p


def run_dir(rid: str) -> Path:
    p = data_dir() / "runs" / rid
    p.mkdir(parents=True, exist_ok=True)
    return p


# Every row belongs to one workspace (owner_id = the Supabase user id, or "local"); see app/auth.py.
OWNED_TABLES = ("policies", "runs", "exceptions", "audit")
SYSTEM_OWNER = "system"  # events not caused by any user, e.g. jobs cut off by a restart


# ---------------------------------------------------------------------------- connection
class _DB:
    """Tiny adapter so the same SQL (with ? placeholders) runs on SQLite and Postgres."""

    def __init__(self) -> None:
        self.pg = bool(settings.database_url)
        self._conn: Any = None

    def connect(self) -> Any:
        if self._conn is not None:
            return self._conn
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row

            self._conn = psycopg.connect(settings.database_url, row_factory=dict_row, prepare_threshold=None,
                                         connect_timeout=15)
            with self._conn.cursor() as cur:
                cur.execute(SCHEMA_PG)
                for t in OWNED_TABLES:
                    cur.execute(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS owner_id TEXT")
                    cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_owner_idx ON {t} (owner_id)")
            self._conn.commit()
            log.info("connected to Postgres")
        else:
            self._conn = sqlite3.connect(data_dir() / "app.db", check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA_SQLITE)
            for t in OWNED_TABLES:
                cols = {r[1] for r in self._conn.execute(f"PRAGMA table_info({t})")}
                if "owner_id" not in cols:
                    self._conn.execute(f"ALTER TABLE {t} ADD COLUMN owner_id TEXT")
                self._conn.execute(f"CREATE INDEX IF NOT EXISTS {t}_owner_idx ON {t} (owner_id)")
            self._conn.commit()
        return self._conn

    def sql(self, q: str) -> str:
        return q.replace("?", "%s") if self.pg else q

    def execute(self, q: str, args: tuple | list = ()) -> Any:
        c = self.connect()
        if self.pg:
            cur = c.cursor()
            cur.execute(self.sql(q), args)
            return cur
        return c.execute(q, args)

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
        self._conn = None


_db = _DB()


def reset_connection() -> None:
    global _db
    with _lock:
        _db.close()
        _db = _DB()


def _is_conn_error(e: Exception) -> bool:
    try:
        import psycopg

        return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))
    except ImportError:
        return False


@contextmanager
def tx() -> Iterator[_DB]:
    """A transaction. ``c.execute(sql, args)`` inside it; commits on success."""
    with _lock:
        c = _db.connect()
        try:
            yield _db
            c.commit()
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise


def _run(fn):
    """Run a DB function, reconnecting once if the (pooled) connection was dropped."""
    with _lock:
        try:
            return fn()
        except Exception as e:
            if not _is_conn_error(e):
                raise
            log.warning("database connection lost, reconnecting")
            _db.close()
            return fn()


def _fetchone(q: str, args: tuple = ()) -> Any:
    def f():
        r = _db.execute(q, args).fetchone()
        _db.connect().commit()
        return r
    return _run(f)


def _fetchall(q: str, args: tuple | list = ()) -> list:
    def f():
        r = _db.execute(q, args).fetchall()
        _db.connect().commit()
        return r
    return _run(f)


def _write(q: str, args: tuple | list = ()) -> int:
    def f():
        with tx() as c:
            return c.execute(q, args).rowcount
    return _run(f)


def _row(r: Any) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in list(d):
        if k.endswith("_json"):
            v = d.pop(k)
            d[k[:-5]] = json.loads(v) if v else None
    return d


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def backend_name() -> str:
    return "postgres" if _db.pg else "sqlite"


def ping() -> bool:
    """One trivial query: proves the database answers (and counts as activity for a free Supabase project)."""
    return bool(_fetchone("SELECT 1 AS ok"))


def table_counts(owner: str) -> dict[str, int]:
    """This workspace's rows in each table, for the live "How it works" page."""
    return {t: int(_fetchone(f"SELECT COUNT(*) AS n FROM {t} WHERE owner_id = ?", (owner,))["n"]) for t in OWNED_TABLES}


def active_jobs(owner: str) -> dict[str, int]:
    p = _fetchone("SELECT COUNT(*) AS n FROM policies WHERE status = 'processing' AND owner_id = ?", (owner,))["n"]
    r = _fetchone("SELECT COUNT(*) AS n FROM runs WHERE status IN ('queued', 'running') AND owner_id = ?", (owner,))["n"]
    return {"policies_compiling": int(p), "scans_running": int(r)}


def last_audit_seq(owner: str) -> int:
    return int(_fetchone("SELECT MAX(seq) AS m FROM audit WHERE owner_id = ?", (owner,))["m"] or 0)


def policies_created_since(owner: str, since: str, exclude_llm: str = "") -> int:
    """Policies compiled on the shared LLM quota by this workspace since ``since``. Examples (no LLM) and uploads made
    with the visitor's own API keys (their llm ends with "your key") are not counted."""
    return int(_fetchone("SELECT COUNT(*) AS n FROM policies WHERE owner_id = ? AND created_at >= ? "
                         "AND (llm IS NULL OR (llm <> ? AND llm NOT LIKE ?))",
                         (owner, since, exclude_llm, "%your key"))["n"])


# ---------------------------------------------------------------------------- audit
def _owner_of(policy_id: str | None, run_id: str | None) -> str:
    for table, key in (("runs", run_id), ("policies", policy_id)):
        if key:
            r = _fetchone(f"SELECT owner_id FROM {table} WHERE id = ?", (key,))
            if r and r["owner_id"]:
                return r["owner_id"]
    return SYSTEM_OWNER


def audit(event: str, *, owner: str | None = None, policy_id: str | None = None, run_id: str | None = None,
          **details: Any) -> None:
    """Append an event to the owner's audit log (the owner of the run or policy when not given)."""
    owner = owner or _owner_of(policy_id, run_id)
    _write(
        "INSERT INTO audit (ts, event, policy_id, run_id, details_json, owner_id) VALUES (?,?,?,?,?,?)",
        (now(), event, policy_id, run_id, json.dumps(details, default=str), owner),
    )


def list_audit(owner: str, limit: int = 200, run_id: str | None = None, policy_id: str | None = None) -> list[dict]:
    q, args, conds = "SELECT * FROM audit", [owner], ["owner_id = ?"]
    if run_id:
        conds.append("run_id = ?")
        args.append(run_id)
    if policy_id:
        conds.append("policy_id = ?")
        args.append(policy_id)
    q += " WHERE " + " AND ".join(conds)
    q += " ORDER BY seq DESC LIMIT ?"
    args.append(limit)
    return [_row(r) for r in _fetchall(q, args)]


# ---------------------------------------------------------------------------- policies
def create_policy(filename: str, owner: str) -> dict:
    pid = new_id()
    _write(
        "INSERT INTO policies (id, filename, status, progress, message, created_at, owner_id) VALUES (?,?,?,?,?,?,?)",
        (pid, filename, "processing", 0.0, "Queued", now(), owner),
    )
    return get_policy(pid)


def _update(table: str, key: str, json_fields: tuple[str, ...], **fields: Any) -> None:
    if not fields:
        return
    cols, vals = [], []
    for k, v in fields.items():
        if k in json_fields:
            k, v = f"{k}_json", json.dumps(v, default=str)
        cols.append(f"{k} = ?")
        vals.append(v)
    _write(f"UPDATE {table} SET {', '.join(cols)} WHERE id = ?", (*vals, key))


def update_policy(pid: str, **fields: Any) -> None:
    _update("policies", pid, ("ir", "gates"), **fields)


def get_policy(pid: str, owner: str | None = None) -> dict | None:
    """A policy by id; with ``owner``, only if it belongs to that workspace."""
    if owner is None:
        return _row(_fetchone("SELECT * FROM policies WHERE id = ?", (pid,)))
    return _row(_fetchone("SELECT * FROM policies WHERE id = ? AND owner_id = ?", (pid, owner)))


def list_policies(owner: str) -> list[dict]:
    rows = _fetchall(
        "SELECT id, filename, policy_code, name, version, status, progress, message, error, created_at, "
        "published_at, rule_count, llm FROM policies WHERE owner_id = ? ORDER BY created_at DESC", (owner,)
    )
    out = [dict(r) for r in rows]
    active = active_policy_ids(owner)
    for p in out:
        p["active"] = p["id"] in active
    return out


def policy_code_key(code: str | None) -> str:
    """Same policy whatever the model's casing or the document's dash: "policy-c", "POLICY–C" -> "POLICY-C"."""
    return re.sub(r"[\s‐-―_-]+", "-", (code or "").strip()).upper()


def next_policy_version(code: str, owner: str) -> int:
    key = policy_code_key(code)
    rows = _fetchall("SELECT policy_code, version FROM policies WHERE status = 'published' AND owner_id = ?", (owner,))
    return max([r["version"] or 0 for r in rows if policy_code_key(r["policy_code"]) == key], default=0) + 1


def active_policy_ids(owner: str) -> set[str]:
    """Latest published version of each policy code in this workspace."""
    rows = _fetchall("SELECT id, policy_code, version, published_at FROM policies "
                     "WHERE status = 'published' AND owner_id = ?", (owner,))
    rows.sort(key=lambda r: (r["version"] or 0, r["published_at"] or ""), reverse=True)
    seen, out = set(), set()
    for r in rows:
        key = policy_code_key(r["policy_code"])
        if key not in seen:
            seen.add(key)
            out.add(r["id"])
    return out


# ---------------------------------------------------------------------------- runs
def create_run(policy_id: str, dataset_name: str, filename: str, owner: str) -> dict:
    rid = new_id()

    def f():
        with tx() as c:
            seq = (c.execute("SELECT MAX(seq) AS m FROM runs WHERE owner_id = ?", (owner,)).fetchone()["m"] or 0) + 1
            c.execute(
                "INSERT INTO runs (id, seq, policy_id, dataset_name, filename, status, progress, message, created_at, "
                "owner_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rid, seq, policy_id, dataset_name, filename, "queued", 0.0, "Queued", now(), owner),
            )
    _run(f)
    return get_run(rid)


def update_run(rid: str, **fields: Any) -> None:
    _update("runs", rid, ("counts", "profile"), **fields)


def get_run(rid: str, owner: str | None = None) -> dict | None:
    """A scan by id; with ``owner``, only if it belongs to that workspace."""
    if owner is None:
        return _row(_fetchone("SELECT * FROM runs WHERE id = ?", (rid,)))
    return _row(_fetchone("SELECT * FROM runs WHERE id = ? AND owner_id = ?", (rid, owner)))


def list_runs(owner: str) -> list[dict]:
    rows = _fetchall(
        "SELECT r.id, r.seq, r.policy_id, r.dataset_name, r.filename, r.status, r.progress, r.message, r.error, "
        "r.created_at, r.finished_at, r.total_rows, r.counts_json, r.duration_s, p.policy_code, p.name AS policy_name, "
        "p.version AS policy_version FROM runs r LEFT JOIN policies p ON p.id = r.policy_id WHERE r.owner_id = ? "
        "ORDER BY r.seq DESC", (owner,)
    )
    return [_row(r) for r in rows]


def mark_interrupted() -> tuple[int, int]:
    """Jobs run in this process; any left 'processing' or 'running' were cut off by a restart."""
    n1 = _write("UPDATE policies SET status='failed', message='Interrupted by a server restart; upload again', "
                "progress=1.0 WHERE status='processing'")
    n2 = _write("UPDATE runs SET status='failed', message='Interrupted by a server restart', "
                "error='Interrupted by a server restart; start the scan again', progress=1.0 "
                "WHERE status IN ('queued','running')")
    return n1, n2


# ---------------------------------------------------------------------------- exceptions
def add_exception(owner: str, record_id: str, rule_ids: list[str], expires_on: str, approval_ref: str,
                  note: str = "") -> dict:
    eid = new_id()
    _write(
        "INSERT INTO exceptions (id, record_id, rule_ids, expires_on, approval_ref, note, created_at, owner_id) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (eid, str(record_id), ",".join(rule_ids), expires_on, approval_ref, note, now(), owner),
    )
    return {"id": eid, "record_id": record_id, "rule_ids": rule_ids, "expires_on": expires_on, "approval_ref": approval_ref, "note": note}


def list_exceptions(owner: str) -> list[dict]:
    out = []
    for r in _fetchall("SELECT * FROM exceptions WHERE owner_id = ? ORDER BY created_at DESC", (owner,)):
        d = dict(r)
        d["rule_ids"] = [x for x in (d["rule_ids"] or "").split(",") if x]
        out.append(d)
    return out


def delete_exception(eid: str, owner: str) -> bool:
    return _write("DELETE FROM exceptions WHERE id = ? AND owner_id = ?", (eid, owner)) > 0
