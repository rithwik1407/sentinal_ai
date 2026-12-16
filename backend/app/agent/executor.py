"""Tool execution engine.

Every tool call, whoever asked for it, goes through `ToolExecutor.execute`, which enforces:
registration, enablement, phase permissions, input validation, approval for sensitive tools,
idempotency for write actions, timeouts, retries with exponential backoff and output validation.
The model can only *propose* a call; it can never reach a tool function directly.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from app.tools.registry import (
    Permission,
    ToolCategory,
    ToolContext,
    ToolError,
    ToolRegistry,
    TransientToolError,
    UnknownToolError,
)

log = logging.getLogger("sentinel.executor")

MAX_RESULT_BYTES = 60_000


@dataclass
class ExecutionResult:
    tool: str
    args: dict[str, Any]
    status: str  # success | error | invalid_arguments | invalid_output | denied | unknown_tool | timeout
    attempts: int = 0
    duration_ms: float = 0.0
    result: dict[str, Any] | None = None
    error: str | None = None
    idempotent_replay: bool = False
    retry_errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "success"

    @property
    def retries(self) -> int:
        return max(0, self.attempts - 1)


class IdempotencyStore(Protocol):
    def get_action(self, key: str) -> dict[str, Any] | None: ...
    def save_action(self, key: str, incident_id: str | None, tool: str, args: dict[str, Any],
                    result: dict[str, Any]) -> None: ...


class ApprovalGate(Protocol):
    def is_approved(self, approval_id: str, tool: str, args: dict[str, Any]) -> bool: ...


@dataclass
class RetryPolicy:
    max_retries: int = 2
    base_delay: float = 0.2
    max_delay: float = 2.0

    def delay(self, attempt: int) -> float:
        return min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, *, retry: RetryPolicy | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 idempotency: IdempotencyStore | None = None, approvals: ApprovalGate | None = None,
                 on_result: Callable[[ExecutionResult], None] | None = None, max_workers: int = 8) -> None:
        self.registry = registry
        self.retry = retry or RetryPolicy()
        self.sleep = sleep
        self.idempotency = idempotency
        self.approvals = approvals
        self.on_result = on_result
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tool")

    def execute(self, name: str, raw_args: dict[str, Any] | None, ctx: ToolContext, *,
                allowed_categories: set[ToolCategory] | None = None, approval_id: str | None = None,
                idempotency_key: str | None = None) -> ExecutionResult:
        started = time.perf_counter()
        res = self._execute(name, raw_args or {}, ctx, allowed_categories, approval_id, idempotency_key)
        res.duration_ms = round((time.perf_counter() - started) * 1000, 2)
        if self.on_result:
            try:
                self.on_result(res)
            except Exception:  # metrics must never break execution
                log.exception("on_result hook failed")
        return res

    def _execute(self, name: str, raw_args: dict[str, Any], ctx: ToolContext,
                 allowed: set[ToolCategory] | None, approval_id: str | None,
                 idem_key: str | None) -> ExecutionResult:
        if not isinstance(raw_args, dict):
            return ExecutionResult(name, {}, "invalid_arguments", error="arguments must be an object")
        try:
            spec = self.registry.get(name)
        except UnknownToolError:
            return ExecutionResult(name, raw_args, "unknown_tool", error=f"tool '{name}' is not registered")
        if not spec.enabled:
            return ExecutionResult(name, raw_args, "denied", error=f"tool '{name}' is disabled by configuration")
        if allowed is not None and spec.category not in allowed:
            return ExecutionResult(name, raw_args, "denied",
                                   error=f"{spec.category.value} tool '{name}' is not permitted at this stage")
        try:
            parsed = spec.input_model.model_validate(raw_args)
        except ValidationError as exc:
            msg = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'args'}: {e['msg']}" for e in exc.errors())
            return ExecutionResult(name, raw_args, "invalid_arguments", error=msg[:500])
        args = parsed.model_dump(mode="json")

        if spec.requires_approval:
            if not approval_id or self.approvals is None or not self.approvals.is_approved(approval_id, name, args):
                return ExecutionResult(name, args, "denied",
                                       error=f"'{name}' requires an approved approval request for these exact arguments")

        if spec.permission == Permission.WRITE:
            if not idem_key:
                return ExecutionResult(name, args, "denied", error="write tools require an idempotency key")
            if self.idempotency is not None:
                previous = self.idempotency.get_action(idem_key)
                if previous is not None:
                    return ExecutionResult(name, args, "success", attempts=0, result=previous,
                                           idempotent_replay=True)

        res = ExecutionResult(name, args, "error")
        max_attempts = 1 + self.retry.max_retries
        for attempt in range(1, max_attempts + 1):
            res.attempts = attempt
            try:
                future = self._pool.submit(spec.func, parsed, ctx)
                output = future.result(timeout=spec.timeout_seconds)
            except FutureTimeout:
                err, transient, status = f"timed out after {spec.timeout_seconds}s", True, "timeout"
            except TransientToolError as exc:
                err, transient, status = str(exc), True, "error"
            except ToolError as exc:
                res.status, res.error = "error", str(exc)
                return res
            except Exception as exc:  # a bug in a tool must not crash the agent
                log.exception("tool %s raised", name)
                res.status, res.error = "error", f"internal tool error: {type(exc).__name__}: {exc}"
                return res
            else:
                checked = self._validate_output(spec, output)
                if isinstance(checked, str):
                    res.status, res.error = "invalid_output", checked
                    return res
                res.status, res.result, res.error = "success", checked, None
                if spec.permission == Permission.WRITE and self.idempotency is not None and idem_key:
                    self.idempotency.save_action(idem_key, ctx.incident_id, name, args, checked)
                return res
            res.retry_errors.append(err)
            res.status, res.error = status, err
            if transient and attempt < max_attempts:
                self.sleep(self.retry.delay(attempt))
        return res

    @staticmethod
    def _validate_output(spec, output: Any) -> dict[str, Any] | str:
        if not isinstance(output, dict):
            return f"tool returned {type(output).__name__}, expected an object"
        try:
            encoded = json.dumps(output, allow_nan=False, default=str)
        except (TypeError, ValueError) as exc:
            return f"tool output is not valid JSON: {exc}"
        if spec.output_model is not None:
            try:
                spec.output_model.model_validate(output)
            except ValidationError as exc:
                return f"tool output failed schema validation: {exc.errors()[0]['msg']}"
        if len(encoded) > MAX_RESULT_BYTES:
            return {"truncated": True, "preview": encoded[:MAX_RESULT_BYTES]}
        return json.loads(encoded)
