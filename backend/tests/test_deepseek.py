import json
import pathlib
import re
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.core.config import Settings
from app.llm.deepseek import DeepSeekClient, LLMError
from app.retrieval.reranker import LLMReranker, RerankError, build_reranker


def _resp(text, finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)])


class FakeOpenAI:
    """Mimics client.chat.completions.create; replies come from a list (or raise)."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _client(*replies, **kw):
    fake = FakeOpenAI(*replies)
    return DeepSeekClient("k", "deepseek-flash", client=fake, **kw), fake


# ---------------------------------------------------------------- client


def test_thinking_is_disabled_by_default_and_temperature_sent():
    c, fake = _client(_resp("hello"))
    assert c.complete("sys", "hi") == "hello"
    kw = fake.calls[0]
    assert kw["model"] == "deepseek-flash"
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}
    assert kw["temperature"] == 0.0
    assert kw["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    assert "response_format" not in kw


def test_thinking_mode_omits_temperature_which_the_api_ignores():
    c, fake = _client(_resp("x"))
    c.complete("s", "u", thinking=True)
    assert fake.calls[0]["extra_body"] == {"thinking": {"type": "enabled"}}
    assert "temperature" not in fake.calls[0]


def test_json_mode_sets_response_format():
    c, fake = _client(_resp('{"a": 1}'))
    c.complete("s", "u", json_mode=True)
    assert fake.calls[0]["response_format"] == {"type": "json_object"}


def test_blank_content_is_retried_then_succeeds():
    c, fake = _client(_resp("   "), _resp(""), _resp("ok"))
    assert c.complete("s", "u", json_mode=True) == "ok"
    assert len(fake.calls) == 3


def test_blank_content_gives_up_after_retries():
    c, fake = _client(_resp(" "), _resp(" "), _resp(" "))
    with pytest.raises(LLMError, match="blank"):
        c.complete("s", "u")


def test_truncated_response_is_an_error_not_silent_partial_output():
    c, _ = _client(_resp("partial", finish="length"))
    with pytest.raises(LLMError, match="truncated"):
        c.complete("s", "u")


def test_sdk_errors_are_wrapped():
    err = openai.APIConnectionError(request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"))
    c, _ = _client(err)
    with pytest.raises(LLMError):
        c.complete("s", "u")


def test_missing_key_fails_clearly_without_network():
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        DeepSeekClient("", "deepseek-flash")


def test_defaults_match_documented_values(monkeypatch):
    for k in ("DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert (s.deepseek_model, s.deepseek_base_url) == ("deepseek-flash", "https://api.deepseek.com")


# ---------------------------------------------------------------- reranker


class FakeLLM:
    def __init__(self, out=None, exc=None):
        self.out, self.exc, self.calls = out, exc, []

    def complete(self, system, user, **kw):
        self.calls.append((system, user, kw))
        if self.exc:
            raise self.exc
        return self.out


def test_reranker_parses_scores_and_scales_to_unit_range():
    llm = FakeLLM('{"scores": [10, 0, 5]}')
    assert LLMReranker(llm).score("q", ["a", "b", "c"]) == [1.0, 0.0, 0.5]
    system, user, kw = llm.calls[0]
    assert kw["json_mode"] is True and kw["thinking"] is False
    assert "json" in system.lower()  # DeepSeek JSON mode requires the word "json" in the prompt
    assert "Question: q" in user and "[2]" in user


@pytest.mark.parametrize(
    "bad",
    ["not json", '{"scores": [1, 2]}', '{"other": [1, 2, 3]}', '[1, 2, 3]', '{"scores": [1, "x", 3]}', '{"scores": [true, 1, 2]}'],
)
def test_reranker_rejects_malformed_output(bad):
    with pytest.raises(RerankError):
        LLMReranker(FakeLLM(bad)).score("q", ["a", "b", "c"])


def test_reranker_wraps_llm_failure():
    with pytest.raises(RerankError):
        LLMReranker(FakeLLM(exc=LLMError("quota"))).score("q", ["a"])


def test_reranker_clamps_scores():
    assert LLMReranker(FakeLLM('{"scores": [99, -4]}')).score("q", ["a", "b"]) == [1.0, 0.0]


def test_build_reranker_selects_backend():
    assert build_reranker(Settings(reranker_backend="none")) is None
    assert isinstance(build_reranker(Settings(reranker_backend="deepseek", deepseek_api_key="k")), LLMReranker)
    with pytest.raises(ValueError):
        build_reranker(Settings(reranker_backend="gemini"))  # removed backend
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        build_reranker(Settings(reranker_backend="deepseek", deepseek_api_key=""))


# ---------------------------------------------------------------- key hygiene


def test_deepseek_key_not_committed_and_never_in_frontend():
    root = pathlib.Path(__file__).resolve().parents[2]
    example = (root / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^DEEPSEEK_API_KEY=\s*$", example, re.M)  # blank placeholder only
    assert not re.search(r"sk-[A-Za-z0-9]{16,}", example)
    assert ".env" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    frontend = root / "frontend"
    if frontend.exists():
        for f in frontend.rglob("*"):
            if f.is_file() and f.suffix in {".ts", ".vue", ".js", ".html", ".json", ".env"} and "node_modules" not in f.parts:
                assert "DEEPSEEK" not in f.read_text(encoding="utf-8", errors="ignore"), f
