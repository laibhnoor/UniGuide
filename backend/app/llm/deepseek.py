"""DeepSeek chat client (OpenAI-compatible API at https://api.deepseek.com).

Facts taken from the official docs (api-docs.deepseek.com):
- Model id `deepseek-flash`; endpoint is `/chat/completions` (no /v1).
- Thinking mode is ON by default, which is slow and costs extra output tokens. We turn it off
  unless a caller asks for it: `extra_body={"thinking": {"type": "disabled"}}`.
- `temperature` has no effect in thinking mode, so it is only sent when thinking is off.
- JSON mode (`response_format={"type": "json_object"}`) requires the word "json" in the prompt
  and may occasionally return blank content, so blank replies are retried.

The API key comes from backend environment variables and is never logged.
"""
from __future__ import annotations

import logging
from typing import Protocol

import openai
from openai import OpenAI

from app.core.config import Settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """The LLM call failed or returned unusable output."""


class LLMClient(Protocol):
    def complete(
        self,
        system: str,
        user: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
        thinking: bool = False,
        temperature: float = 0.0,
    ) -> str: ...


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.deepseek.com",
        *,
        client: OpenAI | None = None,
        blank_retries: int = 2,
        timeout: float = 90.0,
    ):
        if client is None:
            if not api_key:
                raise RuntimeError("DEEPSEEK_API_KEY is not set. Add it to the backend .env file.")
            # The SDK itself retries 429/5xx and connection errors with backoff.
            client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=4)
        self._client = client
        self.model = model
        self._blank_retries = blank_retries

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_mode: bool = False,
        max_tokens: int = 1024,
        thinking: bool = False,
        temperature: float = 0.0,
    ) -> str:
        kwargs: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}},
        }
        if not thinking:
            kwargs["temperature"] = temperature
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        for attempt in range(self._blank_retries + 1):
            try:
                resp = self._client.chat.completions.create(**kwargs)
            except openai.OpenAIError as exc:
                raise LLMError(f"{type(exc).__name__}: {exc}") from exc
            choice = resp.choices[0]
            text = (choice.message.content or "").strip()
            if choice.finish_reason == "length":
                raise LLMError("response truncated (max_tokens too small)")
            if text:
                return text
            logger.warning("DeepSeek returned blank content (attempt %d)", attempt + 1)
        raise LLMError("model returned blank content")


def build_llm(settings: Settings) -> DeepSeekClient:
    return DeepSeekClient(settings.deepseek_api_key, settings.deepseek_model, settings.deepseek_base_url)
