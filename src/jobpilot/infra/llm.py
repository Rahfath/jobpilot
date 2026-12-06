"""One client for any OpenAI-compatible endpoint: Gemini, Groq, OpenAI, OpenRouter or Ollama.
Changing provider means changing base_url and model in config.yaml, nothing else."""

from __future__ import annotations

import json
from typing import Any, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt

from jobpilot.core.config import LLMSettings

T = TypeVar("T", bound=BaseModel)


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


class LLMClient:
    """Thin wrapper over the OpenAI SDK with JSON schema validation and retries."""

    def __init__(self, cfg: LLMSettings) -> None:
        self._cfg = cfg
        self._client = OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key.get_secret_value() if cfg.api_key else "local",
            timeout=cfg.timeout_seconds,
            max_retries=3,  # the SDK backs off on network errors and HTTP 429
        )

    def text(self, *, system: str, user: str) -> str:
        return self._complete(system, user, json_mode=False)

    def structured(self, *, system: str, user: str, schema: type[T]) -> T:
        """Asks for JSON, validates it against `schema`, and retries if the model breaks shape."""
        contract = json.dumps(schema.model_json_schema())
        for attempt in Retrying(
            retry=retry_if_exception_type(ValidationError),
            stop=stop_after_attempt(3),
            reraise=True,
        ):
            with attempt:
                raw = self._complete(
                    f"{system}\n\nReply with JSON only, matching this schema:\n{contract}",
                    user,
                    json_mode=True,
                )
                return schema.model_validate_json(_strip_code_fence(raw))
        raise AssertionError("unreachable")

    def _complete(self, system: str, user: str, *, json_mode: bool) -> str:
        kwargs: dict[str, Any] = {
            "model": self._cfg.model,
            "temperature": self._cfg.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        response = self._client.chat.completions.create(**kwargs)
        return str(response.choices[0].message.content or "")
