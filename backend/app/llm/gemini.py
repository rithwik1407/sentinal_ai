"""Google Gemini provider (REST generateContent, structured function calling).

Built to fail fast and degrade gracefully:
* thinking is kept short (`thinkingLevel: low` on Gemini 3, a small `thinkingBudget` on 2.5),
  which is the main driver of latency;
* Gemini 3 runs at its default temperature (Google advises against lowering it);
* each attempt has a short timeout, timeouts are not retried on the same model, and an optional
  list of fallback models is tried next;
* if a model rejects the thinking settings, the request is repeated once without them;
* errors are classified into clear, actionable messages.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import httpx

from app.llm.base import FunctionCall, LLMError, LLMProvider, LLMResponse

log = logging.getLogger("sentinel.gemini")

THINKING_LEVELS = ("minimal", "low", "medium", "high")
THINKING_BUDGETS = {"minimal": 0, "low": 512, "medium": 2048, "high": 8192}  # Gemini 2.5 equivalent


def is_gemini3(model: str) -> bool:
    return model.startswith("gemini-3") or model.startswith("gemini-4")


def quota_info(body: str) -> tuple[str | None, float | None]:
    """From a 429 body: ('per-day' | 'per-minute' | None, seconds Google asks us to wait or None)."""
    try:
        err = json.loads(body).get("error", {})
    except (ValueError, AttributeError):
        err = {}
    text = json.dumps(err)
    kind = "per-day" if ("PerDay" in text or "per day" in text.lower()) else \
        "per-minute" if ("PerMinute" in text or "per minute" in text.lower()) else None
    retry = None
    for d in err.get("details", []) if isinstance(err, dict) else []:
        if isinstance(d, dict) and str(d.get("retryDelay", "")).endswith("s"):
            try:
                retry = float(str(d["retryDelay"])[:-1])
            except ValueError:
                pass
    return kind, retry


class _Pacer:
    """Spaces requests per model so a free-tier key stays under its requests-per-minute limit."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}

    def wait(self, model: str, rpm: int, sleep) -> None:
        if rpm <= 0:
            return
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next.get(model, 0.0))
            self._next[model] = at + 60.0 / rpm
        if at > now:
            sleep(at - now)


PACER = _Pacer()


def explain_http_error(status: int, body: str, model: str) -> tuple[str, bool]:
    """Turn a Gemini error response into (message, retryable)."""
    text = body.lower()
    if status == 400 and ("api key not valid" in text or "api_key_invalid" in text):
        return "Gemini API key is invalid. Create a new key at https://aistudio.google.com/apikey and update GEMINI_API_KEY.", False
    if status in (401, 403):
        return f"Gemini refused the request (HTTP {status}): the key has no access to this API or model.", False
    if status == 404:
        return f"Gemini model '{model}' was not found or is not available to this key. Check GEMINI_MODEL.", False
    if status == 429:
        return "Gemini rate limit or quota exceeded for this key. Wait a minute or use a lower-traffic model.", True
    if status >= 500:
        return f"Gemini service error (HTTP {status}). Usually temporary.", True
    return f"Gemini HTTP {status}: {body[:240]}", False


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-3.8-flash",
                 base_url: str = "https://generativelanguage.googleapis.com/v1beta",
                 timeout: float = 25.0, max_retries: int = 1, client: httpx.Client | None = None,
                 thinking_level: str | None = "low", fallback_models: list[str] | None = None,
                 sleep=time.sleep, max_rpm: int = 0, max_quota_wait: float = 20.0) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for the Gemini provider")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.thinking_level = thinking_level if thinking_level in THINKING_LEVELS else None
        self.fallback_models = [m.strip() for m in (fallback_models or []) if m.strip() and m.strip() != self.model]
        self._sleep = sleep
        self.max_rpm = max_rpm
        self.max_quota_wait = max_quota_wait
        self._client = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)))
        self._no_thinking: set[str] = set()  # models that rejected the thinking settings
        self.last_model_used: str | None = None

    # ------------------------------------------------------------------ public
    def generate(self, *, system: str, prompt: str, functions: list[dict[str, Any]] | None = None,
                 allowed_functions: list[str] | None = None, response_schema: dict[str, Any] | None = None,
                 temperature: float = 0.1) -> LLMResponse:
        errors: list[str] = []
        for model in [self.model, *self.fallback_models]:
            try:
                resp = self._generate_with(model, system, prompt, functions, allowed_functions, response_schema,
                                           temperature)
                if model != self.model:
                    log.warning("Gemini answered with fallback model %s", model)
                self.last_model_used = model
                return resp
            except LLMError as exc:
                errors.append(f"{model}: {exc}")
                if not exc.retryable and "not found" not in str(exc):
                    # invalid key / permission problems affect every model: do not try the others
                    raise LLMError(str(exc), retryable=False) from exc
        raise LLMError(" | ".join(errors), retryable=True)

    def ping(self) -> dict[str, Any]:
        """Small real request used by the connection test."""
        started = time.perf_counter()
        resp = self.generate(system="Reply with the single word OK.", prompt="Say OK.")
        return {"ok": True, "model": self.last_model_used, "latency_ms": round((time.perf_counter() - started) * 1000),
                "reply": (resp.text or "").strip()[:40], "prompt_tokens": resp.prompt_tokens,
                "completion_tokens": resp.completion_tokens}

    # ----------------------------------------------------------------- request
    def _body(self, model: str, system: str, prompt: str, functions, allowed, schema, temperature,
              with_thinking: bool) -> dict[str, Any]:
        gen: dict[str, Any] = {}
        if not is_gemini3(model):
            gen["temperature"] = temperature  # Gemini 3: keep the default (1.0), as Google recommends
        if with_thinking and self.thinking_level:
            if is_gemini3(model):
                gen["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
            elif model.startswith("gemini-2.5"):
                gen["thinkingConfig"] = {"thinkingBudget": THINKING_BUDGETS[self.thinking_level]}
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen,
        }
        if functions:
            body["tools"] = [{"functionDeclarations": functions}]
            cfg: dict[str, Any] = {"mode": "ANY"}
            if allowed:
                cfg["allowedFunctionNames"] = allowed
            body["toolConfig"] = {"functionCallingConfig": cfg}
        if schema:
            gen["responseMimeType"] = "application/json"
            gen["responseSchema"] = schema
        return body

    def _generate_with(self, model, system, prompt, functions, allowed, schema, temperature) -> LLMResponse:
        url = f"{self.base_url}/models/{model}:generateContent"
        last: LLMError | None = None
        quota_waits = 0
        attempt = 0
        while attempt <= self.max_retries:
            with_thinking = model not in self._no_thinking
            PACER.wait(model, self.max_rpm, self._sleep)
            body = self._body(model, system, prompt, functions, allowed, schema, temperature, with_thinking)
            started = time.perf_counter()
            try:
                resp = self._client.post(url, json=body, headers={"x-goog-api-key": self.api_key})
            except httpx.TimeoutException:
                # A slow model will usually be slow again: move on to the fallback model instead of retrying.
                raise LLMError(f"Gemini did not answer within {self._client.timeout.read:.0f}s", retryable=True) from None
            except httpx.HTTPError as exc:
                last = LLMError(f"could not reach Gemini: {exc}", retryable=True)
            else:
                latency = (time.perf_counter() - started) * 1000
                if resp.status_code == 200:
                    return self._parse(resp.json(), latency)
                if resp.status_code == 400 and with_thinking and "thinking" in resp.text.lower():
                    log.warning("model %s rejected thinking settings; retrying without them", model)
                    self._no_thinking.add(model)
                    continue
                if resp.status_code == 429:
                    kind, retry_after = quota_info(resp.text)
                    if kind == "per-day":
                        raise LLMError(f"daily free quota for {model} is used up (resets at midnight Pacific time)",
                                       retryable=True)
                    wait = retry_after if retry_after is not None else 2.0 * (quota_waits + 1)
                    if wait <= self.max_quota_wait and quota_waits < 2:
                        log.info("rate limited on %s; waiting %.1fs as Google asks", model, wait)
                        quota_waits += 1
                        self._sleep(wait)
                        continue  # a rate-limit wait does not use up a normal retry
                    raise LLMError(f"rate limit reached for {model}"
                                   + (f" (Google asks to wait {wait:.0f}s)" if retry_after else ""), retryable=True)
                msg, retryable = explain_http_error(resp.status_code, resp.text, model)
                last = LLMError(msg, retryable=retryable)
                if not retryable:
                    raise last
            if attempt < self.max_retries:
                self._sleep(min(4.0, 1.0 * 2 ** attempt))
            attempt += 1
        assert last is not None
        raise last

    @staticmethod
    def _parse(data: dict[str, Any], latency_ms: float) -> LLMResponse:
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise LLMError(f"Gemini returned no answer ({reason})", retryable=True)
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
