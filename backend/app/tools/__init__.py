from app.tools import database, health, logs, metrics, remediation, reporting
from app.tools.registry import ToolRegistry


def build_registry() -> ToolRegistry:
    """Register every built-in tool. New tools are added by registering another module here."""
    registry = ToolRegistry()
    for module in (health, logs, metrics, database, remediation, reporting):
        module.register(registry)
    return registry
