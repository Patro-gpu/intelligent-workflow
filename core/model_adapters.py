"""Model catalog and the transport for OpenAI-compatible chat completions."""

from __future__ import annotations

import json
import os
from typing import Annotated, Any, Dict, List, Optional, Tuple

from openai import OpenAI
from pydantic import Field, StringConstraints, field_validator

from core.schema import StrictModel


EnvName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]


class ProviderConfig(StrictModel):
    adapter: str
    base_url: str = Field(min_length=1)
    base_url_env: Optional[EnvName] = None
    api_key_env: EnvName
    timeout_seconds: float = Field(gt=0, allow_inf_nan=False)
    max_retries: int = Field(ge=0, strict=True)

    def api_key(self) -> str:
        value = os.getenv(self.api_key_env, "").strip()
        return "" if value.lower().startswith("your_") else value


class ModelConfig(StrictModel):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    model_env: Optional[EnvName] = None
    temperature: float = Field(allow_inf_nan=False)
    response_format: Optional[Dict[str, Any]]
    provider_options: Dict[str, Any]

    @field_validator("provider_options")
    @classmethod
    def protect_request_contract(cls, options: Dict[str, Any]) -> Dict[str, Any]:
        # Options are flat JSON body extensions. Protect routing, usage bounds
        # and the single, non-streamed completion that the router accounts for.
        reserved = {
            "model", "messages", "max_tokens", "max_completion_tokens", "n", "stream",
            "temperature", "response_format", "tools", "functions", "extra_body", "best_of",
            "api_key", "base_url", "extra_headers", "timeout", "max_retries",
        }
        if reserved.intersection(options):
            raise ValueError("provider_options conflicts with gateway-controlled fields")
        json.dumps(options, allow_nan=False)
        return options

    def model_id(self) -> str:
        return (os.getenv(self.model_env, "").strip() if self.model_env else "") or self.model


class OpenAICompatibleAdapter:
    """Send a single request. The router reserves and charges each retry separately."""

    @staticmethod
    def complete(
        provider: ProviderConfig,
        model: ModelConfig,
        messages: List[Dict[str, str]],
        expect_json: bool,
        max_tokens: int,
        temperature: Optional[float],
        timeout_seconds: Optional[float],
    ) -> Tuple[str, Optional[Dict[str, Any]], Optional[int], Optional[int], str]:
        base_url = os.getenv(provider.base_url_env, "").strip() if provider.base_url_env else ""
        model_id = model.model_id()
        kwargs: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": model.temperature if temperature is None else temperature,
        }
        if expect_json and model.response_format is not None:
            kwargs["response_format"] = model.response_format
        if model.provider_options:
            kwargs["extra_body"] = model.provider_options
        with OpenAI(
            api_key=provider.api_key(),
            base_url=base_url or provider.base_url,
            timeout=provider.timeout_seconds if timeout_seconds is None else timeout_seconds,
            max_retries=0,
        ) as client:
            response = client.chat.completions.create(**kwargs)
        content = response.choices[0].message.content or ""
        parsed = json.loads(content) if expect_json else None
        if expect_json and not isinstance(parsed, dict):
            raise ValueError("Expected one JSON object")
        usage = response.usage
        return content, parsed, getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None), model_id


ADAPTERS = {"openai_compatible": OpenAICompatibleAdapter}
