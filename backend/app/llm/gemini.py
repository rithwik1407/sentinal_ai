"""Google Gemini provider (REST API, structured function calling)."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.llm.base import FunctionCall, LLMError, LLMProvider, LLMResponse


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash",
                 base_url: str = "https://generativelanguage.googleapis.com/v1beta",
                 timeout: float = 45.0, max_retries: int = 2, client: httpx.Client | None = None) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for the Gemini provider")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self._client = client or httpx.Client(timeout=timeout)

    def generate(self, *, system: str, prompt: str, functions: list[dict[str, Any]] | None = None,
                 allowed_functions: list[str] | None = None, response_schema: dict[str, Any] | None = None,
                 temperature: float = 0.1) -> LLMResponse:
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if functions:
            body["tools"] = [{"functionDeclarations": functions}]
            cfg: dict[str, Any] = {"mode": "ANY"}
            if allowed_functions:
                cfg["allowedFunctionNames"] = allowed_functions
            body["toolConfig"] = {"functionCallingConfig": cfg}
        if response_schema:
            body["generationConfig"]["responseMimeType"] = "application/json"
            body["generationConfig"]["responseSchema"] = response_schema

        url = f"{self.base_url}/models/{self.model}:generateContent"
        last_error: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            try:
                resp = self._client.post(url, json=body, headers={"x-goog-api-key": self.api_key})
            except httpx.HTTPError as exc:
                last_error = LLMError(f"Gemini request failed: {exc}", retryable=True)
            else:
                latency = (time.perf_counter() - started) * 1000
                if resp.status_code == 200:
                    return self._parse(resp.json(), latency)
                retryable = resp.status_code in (429, 500, 502, 503, 504)
                detail = resp.text[:300]
                last_error = LLMError(f"Gemini HTTP {resp.status_code}: {detail}", retryable=retryable)
                if not retryable:
                    raise last_error
            if attempt < self.max_retries:
                time.sleep(min(8.0, 1.0 * 2 ** attempt))
        assert last_error is not None
        raise last_error

    @staticmethod
    def _parse(data: dict[str, Any], latency_ms: float) -> LLMResponse:
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise LLMError(f"Gemini returned no candidates ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        texts, calls = [], []
        for part in parts:
            if "functionCall" in part:
                fc = part["functionCall"]
                args = fc.get("args") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                calls.append(FunctionCall(fc.get("name", ""), args))
            elif part.get("text") and not part.get("thought"):
                texts.append(part["text"])
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            text="\n".join(texts) or None, function_calls=calls,
            prompt_tokens=int(usage.get("promptTokenCount", 0)),
            completion_tokens=int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0)),
            latency_ms=round(latency_ms, 1), raw=data,
        )
