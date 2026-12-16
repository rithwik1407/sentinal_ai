"""Model provider interface. Sentinel talks to models only through this interface, so another
provider can be added without touching the agent runtime."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class LLMError(Exception):
    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class FunctionCall:
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    text: str | None = None
    function_calls: list[FunctionCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    raw: dict[str, Any] | None = None


class LLMProvider(ABC):
    name: str = "base"
    model: str = ""

    @abstractmethod
    def generate(self, *, system: str, prompt: str, functions: list[dict[str, Any]] | None = None,
                 allowed_functions: list[str] | None = None, response_schema: dict[str, Any] | None = None,
                 temperature: float = 0.1) -> LLMResponse:
        """Single model call. Either returns function calls (structured tool calling) or text/JSON."""
