"""Shared helpers for simulator-backed tools."""

from collections.abc import Callable
from typing import Any, Literal

from app.simulator.environment import SimulatorError, TelemetryUnavailableError
from app.tools.registry import ToolContext, ToolError, TransientToolError

ServiceName = Literal["orders-api", "payments-api", "checkout-api"]


def call_sim(ctx: ToolContext, tool: str, fn: Callable[[Any], dict[str, Any]], flaky: bool = True) -> dict[str, Any]:
    sim = ctx.simulator
    try:
        if flaky:
            sim.maybe_fail(tool)
        return fn(sim)
    except TelemetryUnavailableError as exc:
        raise TransientToolError(str(exc)) from exc
    except SimulatorError as exc:
        raise ToolError(str(exc)) from exc
