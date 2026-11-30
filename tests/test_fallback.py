"""Session 10: the fallback model is used when the main model fails, and only then."""

from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest

from nexora.config import Config, load_config
from nexora.llm import ollama_client
from nexora.llm.ollama_client import ModelNotPulledError, OllamaClient, OllamaUnavailableError


def _client(fallback: str | None = "small:1b") -> OllamaClient:
    cfg = Config(copy.deepcopy(dict(load_config())))
    cfg["llm"]["model"] = "big:3b"
    cfg["llm"]["fallback_model"] = fallback
    return OllamaClient(cfg)


def _response(status: int, text: str = "ok") -> httpx.Response:
    request = httpx.Request("POST", "http://x/api/chat")
    return httpx.Response(status, request=request,
                          json={"message": {"content": text}, "prompt_eval_count": 5, "eval_count": 2})


def _fake_post(monkeypatch: pytest.MonkeyPatch, behaviour: dict[str, Any]) -> list[str]:
    """``behaviour`` maps a model name to a status code or an exception; returns the models called, in order."""
    called: list[str] = []

    def post(url: str, json: dict, timeout: float) -> httpx.Response:
        called.append(json["model"])
        outcome = behaviour[json["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        return _response(outcome, f"answer from {json['model']}")

    monkeypatch.setattr(ollama_client._http, "post", post)
    return called


def test_main_model_answers_when_it_works(monkeypatch: pytest.MonkeyPatch) -> None:
    called = _fake_post(monkeypatch, {"big:3b": 200, "small:1b": 200})
    client = _client()
    assert client.chat("s", "u") == "answer from big:3b"
    assert called == ["big:3b"] and client.fallback_calls == 0


@pytest.mark.parametrize("failure", [404, 500, 503, httpx.ReadTimeout("slow")])
def test_fallback_is_used_when_the_main_model_is_missing_slow_or_broken(
        monkeypatch: pytest.MonkeyPatch, failure: Any) -> None:
    called = _fake_post(monkeypatch, {"big:3b": failure, "small:1b": 200})
    client = _client()
    assert client.chat("s", "u") == "answer from small:1b"
    assert called == ["big:3b", "small:1b"] and client.fallback_calls == 1


def test_a_client_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    called = _fake_post(monkeypatch, {"big:3b": 400, "small:1b": 200})
    with pytest.raises(httpx.HTTPStatusError):
        _client().chat("s", "u")
    assert called == ["big:3b"]


def test_ollama_being_down_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    called = _fake_post(monkeypatch, {"big:3b": httpx.ConnectError("down"), "small:1b": 200})
    with pytest.raises(OllamaUnavailableError):
        _client().chat("s", "u")
    assert called == ["big:3b"]


def test_without_a_fallback_the_error_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_post(monkeypatch, {"big:3b": 404})
    with pytest.raises(ModelNotPulledError):
        _client(fallback=None).chat("s", "u")


def test_the_fallback_failing_too_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    called = _fake_post(monkeypatch, {"big:3b": 404, "small:1b": 404})
    with pytest.raises(ModelNotPulledError):
        _client().chat("s", "u")
    assert called == ["big:3b", "small:1b"]


def test_ready_when_only_the_fallback_is_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    monkeypatch.setattr(client, "installed_models", lambda: {"small:1b"})
    assert client.is_ready()
    client2 = _client(fallback=None)
    monkeypatch.setattr(client2, "installed_models", lambda: {"small:1b"})
    assert not client2.is_ready()
