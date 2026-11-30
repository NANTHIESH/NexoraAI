"""Minimal Ollama chat client with clear errors for the two common failure modes."""

from __future__ import annotations

import logging
import time

import httpx

from nexora.config import Config, load_config
from nexora.observability import model_call


class OllamaUnavailableError(RuntimeError):
    """Ollama is not installed or not running."""

    def __init__(self, url: str) -> None:
        super().__init__(f"Ollama is not running at {url}. Install it from https://ollama.com, "
                         "start it, then run `make setup`. Until then Nexora answers in "
                         "extractive mode (best passage with its citation).")


class ModelNotPulledError(RuntimeError):
    """The configured model has not been downloaded."""

    def __init__(self, model: str) -> None:
        super().__init__(f"Model '{model}' is not available in Ollama. "
                         f"Run `ollama pull {model}` (or `make setup`).")


log = logging.getLogger("nexora.llm")
READY_CACHE_SECONDS = 10.0
KEEP_ALIVE = "30m"  # keep the model in memory between questions (Ollama default is 5 minutes)
_http = httpx.Client(limits=httpx.Limits(max_keepalive_connections=4))  # reuse connections


class OllamaClient:
    """Chat with a local Ollama model (temperature 0 and a fixed seed by default)."""

    def __init__(self, cfg: Config | None = None) -> None:
        cfg = cfg or load_config()
        self.base_url: str = cfg.llm.base_url
        self.model: str = cfg.llm.model
        self.temperature: float = cfg.llm.temperature
        self.timeout: float = cfg.llm.timeout_seconds
        self.seed: int = cfg.seed
        self.fallback_model: str | None = cfg.llm.get("fallback_model") or None  # used when the main model fails
        self.fallback_calls = 0
        self._ready: tuple[float, bool] | None = None

    def installed_models(self) -> set[str]:
        """Names of pulled models; raises :class:`OllamaUnavailableError` if not reachable."""
        try:
            resp = _http.get(f"{self.base_url}/api/tags", timeout=3)
            resp.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            raise OllamaUnavailableError(self.base_url) from exc
        return {m["name"] for m in resp.json().get("models", [])}

    def is_ready(self) -> bool:
        """True if Ollama runs and the configured model is pulled (result cached for a few seconds)."""
        now = time.monotonic()
        if self._ready and now - self._ready[0] < READY_CACHE_SECONDS:
            return self._ready[1]
        ready = self._check_ready()
        self._ready = (now, ready)
        return ready

    def _check_ready(self) -> bool:
        try:
            installed = self.installed_models()
        except OllamaUnavailableError:
            return False
        def has(name: str) -> bool:
            return name in installed or (":" not in name and f"{name}:latest" in installed)

        return has(self.model) or bool(self.fallback_model and has(self.fallback_model))

    def chat(self, system: str, user: str, json_mode: bool = False) -> str:
        """Single-turn chat; returns the assistant text (valid JSON when ``json_mode``).

        If the configured model is missing, times out or fails with a server error, the call is repeated once on
        ``llm.fallback_model`` (when set). Ollama being unreachable is not retried: no model can answer then.
        """
        try:
            text = self._chat_once(self.model, system, user, json_mode)
        except (ModelNotPulledError, httpx.TimeoutException, httpx.HTTPStatusError) as exc:
            server_error = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500
            if not self.fallback_model or self.fallback_model == self.model or server_error:
                raise
            log.warning("Model %s failed (%s); retrying on fallback %s", self.model, type(exc).__name__,
                        self.fallback_model)
            text = self._chat_once(self.fallback_model, system, user, json_mode)
            self.fallback_calls += 1
            return text
        return text

    def _chat_once(self, model: str, system: str, user: str, json_mode: bool) -> str:
        payload = {"model": model, "stream": False, "keep_alive": KEEP_ALIVE,
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user}],
                   "options": {"temperature": self.temperature, "seed": self.seed}}
        if json_mode:
            payload["format"] = "json"
        if model.startswith("qwen3"):
            payload["think"] = False  # qwen3 reasons first by default (much slower); we compare plain answers
        with model_call(model, system, user) as done:
            try:
                resp = _http.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                raise OllamaUnavailableError(self.base_url) from exc
            if resp.status_code == 404:
                raise ModelNotPulledError(model)
            resp.raise_for_status()
            body = resp.json()
            text = body["message"]["content"].strip()
            done(text, int(body.get("prompt_eval_count") or 0), int(body.get("eval_count") or 0))
        return text
