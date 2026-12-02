"""LLM clients. The LLM only ever receives policy text, never dataset records."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter
from typing import Callable, Protocol

from .config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    """No model in the chain can answer right now (quota used up or overloaded)."""


class LLMClient(Protocol):
    name: str

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        ...


def _parse_json(text: str) -> object:
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        if start < 0:
            raise LLMError(f"LLM did not return JSON: {text[:200]}")
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start : end + 1])


class GeminiClient:
    """Gemini with a fallback chain of models.

    The free tier gives each model its own small daily quota (about 20 requests), so when one
    model's daily quota is used up, or it is overloaded, the next model in the chain is used.
    """

    name = "gemini"

    def __init__(self, api_key: str, models: list[str]):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set. Add it to backend/.env")
        from google import genai
        from google.genai import types

        # a hung request must not stall the pipeline: 3-minute timeout per call
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=180_000))
        self.models = [m for m in dict.fromkeys(models) if m]
        self.exhausted: dict[str, float] = {}  # model -> time its daily quota ran out
        self.last_model: str | None = None
        self.used: dict[str, int] = {}  # successful calls per model since start

    @property
    def model(self) -> str:
        return self.models[0]

    def available(self) -> list[str]:
        day = 20 * 3600
        return [m for m in self.models if time.time() - self.exhausted.get(m, -day) >= day]

    def status(self) -> dict:
        return {"models": self.models, "exhausted_today": sorted(self.exhausted), "last_model": self.last_model}

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        from google.genai import errors, types

        cfg = types.GenerateContentConfig(
            system_instruction=system, temperature=temperature, response_mime_type="application/json",
        )
        exact = model == "verifier"  # the check model is never swapped for another one
        if model == "verifier":
            model = settings.gemini_verifier_model
        chain = self.available()
        if exact:
            chain = [m for m in chain if m == model]
        elif model and model in chain:  # preferred model first, then the rest of the chain
            chain = [model] + [m for m in chain if m != model]
        if not chain:
            raise LLMUnavailable(
                "Every configured Gemini model has used its free daily quota. It resets within 24 hours; "
                "add more models to GEMINI_MODELS, use a paid key, or set LLM_PROVIDER=mock for the sample policies."
            )
        problems: list[str] = []
        for m in chain:
            bad_json = 0
            for attempt in range(4):
                t0 = time.time()
                try:
                    resp = self._client.models.generate_content(model=m, contents=prompt, config=cfg)
                    text = resp.text or ""
                    log.info("Gemini %s answered in %.1fs (%s chars)", m, time.time() - t0, len(text))
                    self.last_model = m
                    self.used[m] = self.used.get(m, 0) + 1
                    return _parse_json(text)
                except errors.APIError as e:
                    code = getattr(e, "code", None)
                    msg = str(e)
                    if code == 429 and re.search(r"per ?day|PerDay|requests_per_day", msg, re.I):
                        log.warning("Gemini %s: daily free quota used up, switching model", m)
                        self.exhausted[m] = time.time()
                        problems.append(f"{m}: daily quota used up")
                        break
                    if code == 429:  # per-minute limit: wait as long as the API asks (capped)
                        wait = re.search(r"retry in ([\d.]+)s", msg)
                        delay = min(float(wait.group(1)) + 1, 65) if wait else 20.0
                        log.warning("Gemini %s rate-limited, waiting %.0fs", m, delay)
                        time.sleep(delay)
                        continue
                    if code in (500, 502, 503, 504):
                        log.warning("Gemini %s unavailable (%s)", m, code)
                        problems.append(f"{m}: unavailable ({code})")
                        if attempt == 0:
                            time.sleep(5)
                            continue
                        break
                    raise LLMError(f"Gemini {m} error: {msg[:400]}") from e
                except (json.JSONDecodeError, LLMError) as e:
                    bad_json += 1
                    problems.append(f"{m}: invalid JSON")
                    if bad_json < 2:
                        continue
                    break
                except Exception as e:  # network errors and timeouts
                    log.warning("Gemini %s call failed after %.0fs (%s)", m, time.time() - t0, type(e).__name__)
                    problems.append(f"{m}: {type(e).__name__}")
                    if attempt == 0:
                        time.sleep(5)
                        continue
                    break
        raise LLMUnavailable("No Gemini model could answer: " + "; ".join(problems[-6:]))


class ScriptedClient:
    """Deterministic stand-in used by tests and by LLM_PROVIDER=mock.

    ``handler(system, prompt, temperature)`` returns the JSON object to reply with.
    """

    name = "mock"
    verifier_model = "mock"
    last_model = "mock"

    def __init__(self, handler: Callable[[str, str, float], object]):
        self._handler = handler
        self.calls: list[tuple[str, str]] = []

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        self.calls.append((system, prompt))
        return self._handler(system, prompt, temperature)


class OllamaClient:
    """Local open-weight models (e.g. Llama 3.1 8B) served by Ollama. Free, private, no daily limit."""

    name = "ollama"

    def __init__(self, base_url: str, models: list[str], num_ctx: int):
        import httpx

        self.base = base_url.rstrip("/")
        self.models = [m for m in dict.fromkeys(models) if m]
        self.num_ctx = num_ctx
        self._http = httpx.Client(timeout=httpx.Timeout(900.0, connect=5.0))
        self.used: dict[str, int] = {}
        self.last_model: str | None = None

    def status(self) -> dict:
        try:
            tags = self._http.get(f"{self.base}/api/tags", timeout=3).json()
            installed = [m["name"] for m in tags.get("models", [])]
            return {"reachable": True, "installed": installed, "models": self.models}
        except Exception:
            return {"reachable": False, "installed": [], "models": self.models}

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        import httpx

        if model == "verifier":
            model = settings.ollama_verifier_model or None
        m = model if model in self.models else self.models[0]
        body = {
            "model": m,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "format": "json",
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": self.num_ctx},
        }
        last = ""
        for _ in range(2):
            t0 = time.time()
            try:
                r = self._http.post(f"{self.base}/api/chat", json=body)
            except httpx.TransportError as e:
                raise LLMUnavailable(f"Ollama is not reachable at {self.base} ({type(e).__name__}). Is it running?") from e
            if r.status_code == 404:
                raise LLMUnavailable(f"Ollama model {m!r} is not installed. Run: ollama pull {m}")
            if r.status_code >= 400:
                raise LLMError(f"Ollama error {r.status_code}: {r.text[:300]}")
            text = r.json().get("message", {}).get("content", "")
            log.info("Ollama %s answered in %.1fs (%s chars)", m, time.time() - t0, len(text))
            try:
                out = _parse_json(text)
                self.used[m] = self.used.get(m, 0) + 1
                self.last_model = m
                return out
            except (json.JSONDecodeError, LLMError) as e:
                last = str(e)
        raise LLMError(f"Ollama {m} returned invalid JSON: {last[:200]}")


class OpenAICompatClient:
    """Any OpenAI-compatible chat API serving open-weight models, e.g. Groq or Cerebras.

    ``tpm`` is the provider's tokens-per-minute limit: prompt + maximum answer must fit inside it.
    """

    def __init__(self, name: str, base_url: str, api_key: str, models: list[str], *, verifier_model: str = "",
                 tpm: int = 8000):
        import httpx

        if not api_key:
            raise LLMError(f"{name.upper()}_API_KEY is not set")
        self.name = name
        self.base = base_url.rstrip("/")
        self.models = [m for m in dict.fromkeys(models) if m]
        self.verifier_model = verifier_model
        self.tpm = tpm
        self._http = httpx.Client(timeout=180.0, headers={"Authorization": f"Bearer {api_key}"})
        self.used: dict[str, int] = {}
        self.last_model: str | None = None

    def status(self) -> dict:
        return {"models": self.models}

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        import httpx

        if model == "verifier":
            if not self.verifier_model:
                raise LLMUnavailable(f"{self.name}: no check model configured")
            model = self.verifier_model
        m = model if model in self.models else self.models[0]
        # Free tier: prompt + max output must fit the tokens-per-minute budget (8k for gpt-oss-120b on Groq).
        prompt_tokens = (len(system) + len(prompt)) // 3 + 50
        budget = self.tpm - prompt_tokens - 200
        if budget < 1500:
            raise LLMUnavailable(f"{self.name}: request too large for the free tier ({prompt_tokens} prompt tokens)")
        body = {
            "model": m,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": min(budget, 16384),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        if "gpt-oss" in m:
            body["reasoning_effort"] = "low"  # leaves the token budget for the JSON answer
        for attempt in range(4):
            t0 = time.time()
            try:
                r = self._http.post(f"{self.base}/chat/completions", json=body)
            except httpx.TransportError as e:
                if attempt < 1:
                    time.sleep(3)
                    continue
                raise LLMUnavailable(f"{self.name} unreachable: {type(e).__name__}") from e
            if r.status_code == 429:
                wait = float(r.headers.get("retry-after", "20") or 20)
                if wait > 120 or attempt == 3:
                    raise LLMUnavailable(f"{self.name} rate limit reached (retry after {wait:.0f}s)")
                time.sleep(min(wait + 1, 65))
                continue
            if r.status_code >= 500:
                if attempt < 2:
                    time.sleep(5)
                    continue
                raise LLMUnavailable(f"{self.name} unavailable ({r.status_code})")
            if r.status_code == 413:
                raise LLMUnavailable(f"{self.name} {m}: request too large for the free tier")
            if r.status_code == 400 and "json" in r.text.lower() and attempt < 1:
                continue  # "Failed to generate JSON": usually the answer was cut off; try once more
            if r.status_code >= 400:
                raise LLMError(f"{self.name} error {r.status_code}: {r.text[:300]}")
            choice = r.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                raise LLMError(f"{self.name} {m}: answer cut off at the token limit")
            text = choice["message"]["content"] or ""
            log.info("%s %s answered in %.1fs (%s chars)", self.name, m, time.time() - t0, len(text))
            out = _parse_json(text)
            self.used[m] = self.used.get(m, 0) + 1
            self.last_model = m
            return out
        raise LLMUnavailable(f"{self.name} failed after retries")


class ChainClient:
    """Tries providers in order; moves on when one is unavailable (not running, out of quota)."""

    def __init__(self, clients: list):
        self.clients = clients
        self.name = "+".join(c.name for c in clients)
        self._last: str | None = None

    @property
    def used(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for c in self.clients:
            for m, n in getattr(c, "used", {}).items():
                out[f"{c.name}:{m}"] = n
        return out

    def status(self) -> dict:
        return {c.name: (c.status() if hasattr(c, "status") else {}) for c in self.clients}

    @property
    def last_model(self) -> str | None:
        return self._last

    def generate_json(self, system: str, prompt: str, *, temperature: float = 0.0, model: str | None = None) -> object:
        problems = []
        clients = self.clients
        if model == "verifier":  # only trusted check models; never a silent fallback to a weaker one
            allowed = set(settings.check_models)
            clients = [c for c in clients if f"{c.name}:{verifier_model_of(c)}" in allowed]
            if not clients:
                raise LLMUnavailable("no trusted check model is configured (CHECK_MODELS: "
                                     + ", ".join(settings.check_models) + ")")
        for c in clients:
            try:
                out = c.generate_json(system, prompt, temperature=temperature, model=model)
                self._last = f"{c.name}:{getattr(c, 'last_model', None)}"
                return out
            except LLMUnavailable as e:
                log.warning("%s unavailable: %s", c.name, str(e)[:200])
                problems.append(f"{c.name}: {e}")
        raise LLMUnavailable(" | ".join(problems)[:1500])


def verifier_model_of(client) -> str:
    """The model a provider uses for the independent check."""
    name = getattr(client, "name", "")
    if name == "gemini":
        return settings.gemini_verifier_model
    if name == "ollama":
        return settings.ollama_verifier_model
    if name == "groq":
        return settings.groq_verifier_model
    if name == "cerebras":
        return settings.cerebras_verifier_model
    return getattr(client, "verifier_model", "") or ""


def _make(provider: str):
    if provider == "gemini":
        return GeminiClient(settings.gemini_api_key, settings.gemini_models)
    if provider == "ollama":
        return OllamaClient(settings.ollama_url, settings.ollama_models, settings.ollama_num_ctx)
    if provider == "groq":
        return OpenAICompatClient("groq", "https://api.groq.com/openai/v1", settings.groq_api_key, settings.groq_models,
                                  verifier_model=settings.groq_verifier_model, tpm=settings.groq_tpm)
    if provider == "cerebras":
        return OpenAICompatClient("cerebras", "https://api.cerebras.ai/v1", settings.cerebras_api_key,
                                  settings.cerebras_models, verifier_model=settings.cerebras_verifier_model,
                                  tpm=settings.cerebras_tpm)
    if provider == "mock":
        from .policy.mock_llm import golden_mock

        return golden_mock()
    raise LLMError(f"Unknown LLM provider {provider!r}")


_secrets: Counter[str] = Counter()  # visitors' keys in use right now (by job count); the log filter blanks them out
_secrets_lock = threading.Lock()


def scrub(text: str) -> str:
    with _secrets_lock:
        for s in _secrets:
            text = text.replace(s, "[your key]")
    return text


class _ScrubFilter(logging.Filter):
    """Removes any visitor's key from log lines (provider errors can echo the key back)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not _secrets:
            return True
        record.msg, record.args = scrub(record.getMessage()), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


def install_log_scrubber() -> None:
    """Attach the filter to every handler that writes server logs (root and uvicorn)."""
    f = _ScrubFilter()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        for h in logging.getLogger(name).handlers:
            if not any(isinstance(x, _ScrubFilter) for x in h.filters):
                h.addFilter(f)


class own_keys_in_use:
    """``with own_keys_in_use(keys):`` while a visitor's keys are used, so the log filter can blank them out."""

    def __init__(self, keys: tuple[str, ...]):
        self.keys = {k for k in keys if k}

    def __enter__(self):
        with _secrets_lock:
            _secrets.update(self.keys)  # Counter: the same key in two jobs stays until both end
        return self

    def __exit__(self, *exc):
        with _secrets_lock:
            _secrets.subtract(self.keys)
            for k in [k for k, n in _secrets.items() if n <= 0]:
                del _secrets[k]
        return False


def client_for_keys(groq_key: str, gemini_key: str = "") -> LLMClient:
    """A client that runs on a visitor's own API keys, for one upload only (never the shared server client).

    Groq is required: the independent check (Gate 3) only trusts Qwen on Groq. Gemini is an optional backup for the
    main extraction. The keys live only in this client object; they are never stored, logged or put in the audit log.
    """
    clients: list = [OpenAICompatClient("groq", "https://api.groq.com/openai/v1", groq_key, settings.groq_models,
                                        verifier_model=settings.groq_verifier_model, tpm=settings.groq_tpm)]
    if gemini_key:
        clients.append(GeminiClient(gemini_key, settings.gemini_models))
    return clients[0] if len(clients) == 1 else ChainClient(clients)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    """LLM_PROVIDER may be a comma-separated fallback chain, e.g. "ollama,gemini"."""
    global _client
    if _client is None:
        names = [p.strip() for p in settings.llm_provider.split(",") if p.strip()]
        clients, problems = [], []
        for n in names:
            try:
                clients.append(_make(n))
            except LLMError as e:  # e.g. a missing key: skip that provider
                problems.append(str(e))
        if not clients:
            raise LLMError("No LLM provider could be set up: " + "; ".join(problems))
        _client = clients[0] if len(clients) == 1 else ChainClient(clients)
    return _client


def set_llm(client: LLMClient | None) -> None:
    global _client
    _client = client
