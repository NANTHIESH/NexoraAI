"""Tracing for the agent (Sessions 6-7): every model call, tool call, token count and duration.

Two layers, so the numbers exist even when Langfuse is not configured:

* ``RunStats``: an in-process tally for one agent run (model calls, tool calls, tokens, seconds). Always on.
  ``python -m scripts.trace_requests`` uses it to write TRACES.md.
* Langfuse: when ``LANGFUSE_PUBLIC_KEY`` and ``LANGFUSE_SECRET_KEY`` are set (in ``.env``, never committed),
  the same events are sent as one trace per run with a span per graph step, a span per tool and a
  generation per model call (model, input, output, token usage).

Nothing here raises: a tracing problem must never break an answer.
"""

from __future__ import annotations

import contextvars
import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from dotenv import load_dotenv

from nexora.config import PROJECT_ROOT

log = logging.getLogger("nexora.observability")
MAX_LOGGED_CHARS = 4000  # prompts and answers are cut before they are sent to a trace


@dataclass
class RunStats:
    """What one agent run cost."""

    model_calls: int = 0
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model_seconds: float = 0.0
    tool_seconds: float = 0.0
    started: float = field(default_factory=time.perf_counter)
    events: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def seconds(self) -> float:
        return time.perf_counter() - self.started

    def summary(self) -> dict[str, Any]:
        return {"model_calls": self.model_calls, "tool_calls": self.tool_calls,
                "prompt_tokens": self.prompt_tokens, "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens, "model_seconds": round(self.model_seconds, 2),
                "tool_seconds": round(self.tool_seconds, 2), "total_seconds": round(self.seconds, 2)}


_current: contextvars.ContextVar[RunStats | None] = contextvars.ContextVar("nexora_run_stats", default=None)


@lru_cache(maxsize=1)
def _client():
    """The Langfuse client, or ``None`` when keys are missing or the library is not installed."""
    load_dotenv(PROJECT_ROOT / ".env")
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse import get_client
        return get_client()
    except Exception:  # noqa: BLE001 - tracing is optional
        log.warning("Langfuse is configured but could not start; continuing without it", exc_info=True)
        return None


def langfuse_enabled() -> bool:
    """True when traces are being sent to Langfuse."""
    return _client() is not None


def flush() -> None:
    """Send pending traces (call before a short script exits)."""
    client = _client()
    if client is not None:
        try:
            client.flush()
        except Exception:  # noqa: BLE001
            log.warning("Langfuse flush failed", exc_info=True)


def _cut(value: Any) -> Any:
    return value[:MAX_LOGGED_CHARS] if isinstance(value, str) else value


class _Observation:
    """Handle to the open Langfuse span or generation (does nothing when tracing is off)."""

    def __init__(self, obs: Any = None) -> None:
        self._obs = obs

    def update(self, **fields: Any) -> None:
        if self._obs is not None:
            try:
                self._obs.update(**{k: _cut(v) for k, v in fields.items()})
            except Exception:  # noqa: BLE001
                log.debug("Langfuse update failed", exc_info=True)


@contextmanager
def _langfuse_observation(kind: str, **fields: Any) -> Iterator[_Observation]:
    client = _client()
    if client is None:
        yield _Observation()
        return
    try:
        manager = client.start_as_current_observation(as_type=kind, **{k: _cut(v) for k, v in fields.items()})
        obs = manager.__enter__()
    except Exception:  # noqa: BLE001
        log.debug("Langfuse could not open %s", kind, exc_info=True)
        yield _Observation()
        return
    try:
        yield _Observation(obs)
    except BaseException as exc:
        try:
            manager.__exit__(type(exc), exc, exc.__traceback__)
        except Exception:  # noqa: BLE001
            pass
        raise
    else:
        try:
            manager.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


@contextmanager
def run(name: str, request: str) -> Iterator[tuple[RunStats, _Observation]]:
    """One agent run: the Langfuse trace root and the stats every nested call adds to."""
    stats = RunStats()
    token = _current.set(stats)
    try:
        with _langfuse_observation("span", name=name, input=request) as root:
            yield stats, root
    finally:
        _current.reset(token)


@contextmanager
def step(name: str, **info: Any) -> Iterator[_Observation]:
    """A graph step (planner, executor, writer) as a span."""
    started = time.perf_counter()
    with _langfuse_observation("span", name=name, input=info or None) as obs:
        try:
            yield obs
        finally:
            stats = _current.get()
            if stats is not None:
                stats.events.append({"type": "step", "name": name, "seconds": round(time.perf_counter() - started, 3)})


@contextmanager
def tool_call(name: str, args: dict[str, Any]) -> Iterator[_Observation]:
    """A tool call as a span; counted in the run stats."""
    started = time.perf_counter()
    stats = _current.get()
    with _langfuse_observation("span", name=f"tool:{name}", input=args) as obs:
        try:
            yield obs
        finally:
            seconds = time.perf_counter() - started
            if stats is not None:
                stats.tool_calls += 1
                stats.tool_seconds += seconds
                stats.events.append({"type": "tool", "name": name, "seconds": round(seconds, 3), "args": args})


@contextmanager
def model_call(model: str, system: str, user: str) -> Iterator[Any]:
    """A model call as a generation. Call the yielded function with ``(output, prompt_tokens, completion_tokens)``."""
    started = time.perf_counter()
    stats = _current.get()
    result: dict[str, Any] = {}

    def done(output: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        result.update(output=output, prompt=prompt_tokens, completion=completion_tokens)

    with _langfuse_observation("generation", name="ollama.chat", model=model,
                               input=[{"role": "system", "content": system}, {"role": "user", "content": user}]) as obs:
        try:
            yield done
        finally:
            seconds = time.perf_counter() - started
            if stats is not None:
                stats.model_calls += 1
                stats.model_seconds += seconds
                stats.prompt_tokens += result.get("prompt", 0)
                stats.completion_tokens += result.get("completion", 0)
                stats.events.append({"type": "model", "seconds": round(seconds, 3),
                                     "prompt_tokens": result.get("prompt", 0),
                                     "completion_tokens": result.get("completion", 0)})
            if result:
                obs.update(output=result["output"], usage_details={"input": result["prompt"],
                                                                   "output": result["completion"]})
