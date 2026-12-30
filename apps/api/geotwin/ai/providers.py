"""Language model adapters. The only job of a model is to pick a tool and its arguments."""

import json
from typing import Any, Protocol

from ..config import get_settings


class Provider(Protocol):
    name: str

    def choose(
        self, question: str, tools: list[dict[str, Any]]
    ) -> tuple[str, dict[str, Any]] | None: ...


class OpenAICompatible:
    """Any server with the chat-completions tool API: Ollama, vLLM, llama.cpp or a vendor.

    The address comes from the operator's environment only, never from a request, so users cannot
    make the server call arbitrary hosts. Only the question and tool schemas are sent: no data.
    """

    def __init__(self, base_url: str, model: str, key: str | None) -> None:
        self.name, self._url, self._key = model, base_url.rstrip("/"), key

    def choose(
        self, question: str, tools: list[dict[str, Any]]
    ) -> tuple[str, dict[str, Any]] | None:
        import httpx

        r = httpx.post(
            f"{self._url}/chat/completions",
            headers={"Authorization": f"Bearer {self._key}"} if self._key else {},
            json={
                "model": self.name,
                "temperature": 0,
                "messages": [
                    {
                        "role": "system",
                        "content": "Pick exactly one tool that answers the question. If none fits, answer without a tool.",
                    },
                    {"role": "user", "content": question},
                ],
                "tools": [{"type": "function", "function": t} for t in tools],
            },
            timeout=60,
        )
        r.raise_for_status()
        calls = r.json()["choices"][0]["message"].get("tool_calls") or []
        if not calls:
            return None
        f = calls[0]["function"]
        args = f["arguments"]
        return f["name"], json.loads(args) if isinstance(args, str) else args


def configured_provider() -> Provider | None:
    s = get_settings()
    return (
        OpenAICompatible(s.llm_base_url, s.llm_model, s.llm_api_key)
        if s.llm_base_url and s.llm_model
        else None
    )
