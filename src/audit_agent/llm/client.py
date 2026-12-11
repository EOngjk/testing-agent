"""Provider-agnostic enterprise LLM client (Azure OpenAI, AWS Bedrock, Vertex AI)."""

from __future__ import annotations

import base64
import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from audit_agent.schemas import LLMConfig


class BaseLLMClient(ABC):
    """Abstract interface for reasoning + multimodal vision calls."""

    @abstractmethod
    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a chat completion turn returning {'content': str | None, 'tool_calls': list}."""

    @abstractmethod
    def inspect_image(self, image_path: Path, prompt: str) -> str:
        """Analyze an image or rendered PDF page with the enterprise vision model."""


class LiteLLMEnterpriseClient(BaseLLMClient):
    """Routes calls through litellm to Azure OpenAI, AWS Bedrock, or Google Vertex AI."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import litellm

        kwargs: dict[str, Any] = {
            "model": self.config.reasoning_model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "timeout": self.config.timeout_seconds,
            "num_retries": self.config.max_retries,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if response_format:
            kwargs["response_format"] = response_format

        response = litellm.completion(**kwargs)
        msg = response.choices[0].message

        normalized_calls: list[dict[str, Any]] = []
        raw_calls = getattr(msg, "tool_calls", None) or []
        for call in raw_calls:
            args = call.function.arguments
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"raw": args}
            normalized_calls.append(
                {
                    "id": call.id,
                    "name": call.function.name,
                    "arguments": args,
                }
            )

        return {
            "content": getattr(msg, "content", None),
            "tool_calls": normalized_calls,
        }

    def inspect_image(self, image_path: Path, prompt: str) -> str:
        import litellm

        suffix = image_path.suffix.lower().lstrip(".")
        mime = "image/jpeg" if suffix in {"jpg", "jpeg"} else f"image/{suffix or 'png'}"
        b64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    },
                ],
            }
        ]
        response = litellm.completion(
            model=self.config.vision_model,
            messages=messages,
            temperature=0.0,
            max_tokens=2048,
            timeout=self.config.timeout_seconds,
            num_retries=self.config.max_retries,
        )
        return response.choices[0].message.content or ""


def create_llm_client(config: LLMConfig) -> BaseLLMClient:
    if config.provider == "mock":
        from audit_agent.llm.mock_client import MockAuditLLMClient

        return MockAuditLLMClient()
    return LiteLLMEnterpriseClient(config)
