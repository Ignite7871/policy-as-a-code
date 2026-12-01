"""Runtime settings, read from environment variables (and backend/.env)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # LLM used only for reading policy documents (never sees dataset records)
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "gemini"))
    gemini_api_key: str = field(repr=False, default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash"))
    gemini_verifier_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_VERIFIER_MODEL", "") or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    )
    # Fallback chain: each free-tier model has its own small daily quota.
    gemini_fallbacks: str = field(
        default_factory=lambda: os.getenv(
            "GEMINI_MODELS", "gemini-3.8-flash,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
        )
    )
    extraction_runs: int = field(default_factory=lambda: int(os.getenv("EXTRACTION_RUNS", "3")))

    # Local Llama via Ollama (free, private, no daily limit)
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "llama3.1:8b"))
    ollama_verifier_model: str = field(default_factory=lambda: os.getenv("OLLAMA_VERIFIER_MODEL", ""))
    ollama_num_ctx: int = field(default_factory=lambda: int(os.getenv("OLLAMA_NUM_CTX", "16384")))

    # Hosted open-weight models via Groq (free tier, needs a key)
    groq_api_key: str = field(repr=False, default_factory=lambda: os.getenv("GROQ_API_KEY", ""))
    groq_model: str = field(default_factory=lambda: os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
    groq_tpm: int = field(default_factory=lambda: int(os.getenv("GROQ_TPM", "8000")))
    groq_verifier_model: str = field(default_factory=lambda: os.getenv("GROQ_VERIFIER_MODEL", "qwen/qwen3.8-27b"))

    # The same open-weight models hosted by Cerebras (OpenAI-compatible API, needs a key). Skipped when no key is set.
    cerebras_api_key: str = field(repr=False, default_factory=lambda: os.getenv("CEREBRAS_API_KEY", ""))
    cerebras_model: str = field(default_factory=lambda: os.getenv("CEREBRAS_MODEL", "gpt-oss-120b"))
    cerebras_tpm: int = field(default_factory=lambda: int(os.getenv("CEREBRAS_TPM", "30000")))
    cerebras_verifier_model: str = field(default_factory=lambda: os.getenv("CEREBRAS_VERIFIER_MODEL", "qwen-3.8-27b"))

    # Models trusted to run the independent check (gate 3), as "provider:model". A weaker model that repeats the
    # main extractor's mistake would agree with it, which is worse than no check, so there is no silent fallback:
    # when none of these is available, gate 3 fails and nothing is published. Empty = the Groq and Ollama verifiers.
    check_models_env: str = field(default_factory=lambda: os.getenv("CHECK_MODELS", ""))
    # Reuse a completed check batch for the same document, batch and models (saves free-tier quota on retries).
    check_cache: bool = field(default_factory=lambda: os.getenv("CHECK_CACHE", "true").lower() != "false")
    # Reuse a valid main-extraction answer for the same document, prompt, temperature and models, so a retry after a
    # rate limit or a failed gate does not spend quota on runs that already succeeded. Off for stability measurements.
    extract_cache: bool = field(default_factory=lambda: _bool("EXTRACT_CACHE", True))

    @property
    def check_models(self) -> list[str]:
        if self.check_models_env.strip():
            return [m.strip() for m in self.check_models_env.split(",") if m.strip()]
        out = [f"groq:{self.groq_verifier_model}"] if self.groq_verifier_model else []
        if self.cerebras_api_key and self.cerebras_verifier_model:  # the same Qwen checker at a second host
            out.append(f"cerebras:{self.cerebras_verifier_model}")
        if self.ollama_verifier_model:
            out.append(f"ollama:{self.ollama_verifier_model}")
        return out + ["mock:mock"]

    @property
    def ollama_models(self) -> list[str]:
        return [m for m in (self.ollama_model, self.ollama_verifier_model) if m]

    @property
    def groq_models(self) -> list[str]:
        return [m for m in (self.groq_model, self.groq_verifier_model) if m]

    @property
    def cerebras_models(self) -> list[str]:
        return [m for m in (self.cerebras_model, self.cerebras_verifier_model) if m]

    def main_models(self) -> list[str]:
        """The main (non-check) model of each configured provider, in chain order: part of the extraction cache key."""
        own = {"groq": self.groq_model, "cerebras": self.cerebras_model, "ollama": self.ollama_model,
               "gemini": ",".join(self.gemini_models)}
        return [f"{p}:{own.get(p, '')}" for p in (x.strip() for x in self.llm_provider.split(",")) if p]

    @property
    def verifier_models(self) -> list[str]:
        """Second model for gate 3; each provider uses the one it owns."""
        return [m for m in (self.ollama_verifier_model, self.groq_verifier_model, self.gemini_verifier_model) if m]

    @property
    def gemini_models(self) -> list[str]:
        chain = [self.gemini_model] + [m.strip() for m in self.gemini_fallbacks.split(",")]
        return [m for m in dict.fromkeys(chain) if m]

    # Storage: local SQLite + files by default. On Render: Supabase Postgres + Supabase Storage.
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", str(BACKEND_DIR / "data"))))
    database_url: str = field(repr=False, default_factory=lambda: os.getenv("DATABASE_URL", ""))
    supabase_url: str = field(default_factory=lambda: os.getenv("SUPABASE_URL", "").rstrip("/"))
    supabase_key: str = field(repr=False, default_factory=lambda: os.getenv("SUPABASE_SERVICE_KEY", ""))
    supabase_bucket: str = field(default_factory=lambda: os.getenv("SUPABASE_BUCKET", "pac-files"))
    # Workspaces: "supabase" = each visitor signs in (anonymously) and sees only their own data; "none" = one shared
    # local workspace. Default: supabase when SUPABASE_URL is set.
    auth_mode: str = field(default_factory=lambda: (os.getenv("AUTH") or ("supabase" if os.getenv("SUPABASE_URL") else "none")).lower())
    # only for Supabase projects still signing tokens with the legacy shared secret (newer ones publish JWKS keys)
    supabase_jwt_secret: str = field(repr=False, default_factory=lambda: os.getenv("SUPABASE_JWT_SECRET", ""))
    # LLM capacity is shared and small: how many policies one workspace may upload per 24 hours (0 = no limit)
    policy_uploads_per_day: int = field(default_factory=lambda: int(os.getenv("POLICY_UPLOADS_PER_DAY", "3")))

    # Detection
    ner_enabled: bool = field(default_factory=lambda: _bool("NER_ENABLED", True))
    chunk_rows: int = field(default_factory=lambda: int(os.getenv("CHUNK_ROWS", "50000")))

    # CORS: the dev frontend, plus the separately hosted frontend (Vercel) in production
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()
        )
    )
    # e.g. https://policy-as-code[a-z0-9-]*\.vercel\.app (production and preview deployments)
    cors_origin_regex: str | None = field(default_factory=lambda: os.getenv("CORS_ORIGIN_REGEX") or None)
    # Where the web app is hosted when it isn't served by this backend; "/" then redirects there.
    frontend_url: str = field(default_factory=lambda: os.getenv("FRONTEND_URL", "").rstrip("/"))

    def token_secret(self) -> bytes:
        """Secret for HMAC tokenisation. From env, else generated once and kept in the data dir."""
        env = os.getenv("TOKEN_SECRET")
        if env:
            return env.encode()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        p = self.data_dir / ".token_secret"
        if not p.exists():
            p.write_text(secrets.token_hex(32))
        return p.read_text().strip().encode()


settings = Settings()
