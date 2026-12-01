"""File storage. Files are always written locally first; with Supabase configured they are
also uploaded to a private Storage bucket and fetched back on demand. A local disk that is
wiped on restart (Render free tier) is then only a cache.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import httpx

from .config import settings

log = logging.getLogger(__name__)
_lock = threading.Lock()
_bucket_ready = False

CONTENT_TYPES = {
    ".csv": "text/csv", ".json": "application/json", ".txt": "text/plain", ".pdf": "application/pdf",
    ".parquet": "application/octet-stream", ".docx": "application/octet-stream", ".md": "text/plain",
}


def enabled() -> bool:
    return bool(settings.supabase_url and settings.supabase_key)


def _headers(extra: dict | None = None) -> dict:
    key = settings.supabase_key or ""
    h = {"apikey": key}
    # Legacy service_role keys are JWTs and also go in Authorization. The newer secret keys
    # (sb_secret_...) are not JWTs: sent as a Bearer token, Storage rejects them with
    # "Invalid Compact JWS", so they go in the apikey header only.
    if key.count(".") == 2 and key.startswith("eyJ"):
        h["Authorization"] = f"Bearer {key}"
    if extra:
        h.update(extra)
    return h


def _ensure_bucket(client: httpx.Client) -> None:
    global _bucket_ready
    if _bucket_ready:
        return
    with _lock:
        if _bucket_ready:
            return
        r = client.get(f"{settings.supabase_url}/storage/v1/bucket/{settings.supabase_bucket}", headers=_headers())
        if r.status_code != 200:
            r = client.post(
                f"{settings.supabase_url}/storage/v1/bucket", headers=_headers(),
                json={"id": settings.supabase_bucket, "name": settings.supabase_bucket, "public": False},
            )
            if r.status_code not in (200, 201) and "already exists" not in r.text:
                raise RuntimeError(f"Could not create Supabase bucket: {r.status_code} {r.text[:200]}")
        _bucket_ready = True


def key_for(path: Path) -> str:
    """Object key = path relative to the data dir, e.g. runs/<id>/results.parquet"""
    return path.resolve().relative_to(settings.data_dir.resolve()).as_posix()


def put(path: Path) -> None:
    if not enabled() or not path.exists():
        return
    with httpx.Client(timeout=300) as c:
        _ensure_bucket(c)
        r = c.post(
            f"{settings.supabase_url}/storage/v1/object/{settings.supabase_bucket}/{key_for(path)}",
            headers=_headers({"x-upsert": "true", "Content-Type": CONTENT_TYPES.get(path.suffix, "application/octet-stream")}),
            content=path.read_bytes(),
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Upload of {path.name} to Supabase failed: {r.status_code} {r.text[:200]}")


def put_many(paths: list[Path]) -> None:
    for p in paths:
        try:
            put(p)
        except Exception as e:  # keep the local copy; report but do not fail the run
            log.error("%s", e)


def ensure_local(path: Path) -> bool:
    """Make sure ``path`` exists locally, downloading it from Supabase if needed."""
    if path.exists():
        return True
    if not enabled():
        return False
    with httpx.Client(timeout=300) as c:
        r = c.get(f"{settings.supabase_url}/storage/v1/object/{settings.supabase_bucket}/{key_for(path)}", headers=_headers())
        if r.status_code != 200:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        return True


def list_prefix(prefix: str) -> dict[str, int]:
    """Files stored under a folder of the bucket, as {name: size in bytes}. Empty when Supabase is off."""
    if not enabled():
        return {}
    with httpx.Client(timeout=30) as c:
        r = c.post(
            f"{settings.supabase_url}/storage/v1/object/list/{settings.supabase_bucket}",
            headers=_headers(), json={"prefix": prefix.strip("/"), "limit": 200},
        )
        if r.status_code != 200:
            raise RuntimeError(f"Listing {prefix} in Supabase failed: {r.status_code} {r.text[:200]}")
        # folders come back without an id; only files have one
        return {o["name"]: int((o.get("metadata") or {}).get("size") or 0) for o in r.json() if o.get("id")}
