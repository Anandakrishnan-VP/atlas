# ATLAS — Confirmation Gate
# Phase: 3
# Role: Evaluates tool risk tiers against tool_registry.json to enforce human authorization for irreversible actions
# Depends on: typing, json, logging, os

import json
import logging
import os
from typing import TypedDict, Dict, Any, Optional

logger = logging.getLogger(__name__)


class GateResult(TypedDict):
    approved: bool
    requires_user_action: bool


def load_tool_registry(registry_path: Optional[str] = None) -> Dict[str, Any]:
    """Loads tool definitions and risk levels from config/tool_registry.json and optional custom MCP registry."""
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    explicit = registry_path is not None
    if registry_path is None:
        registry_path = os.path.join(base_dir, "config", "tool_registry.json")
    merged: Dict[str, Any] = {}
    try:
        with open(registry_path, "r", encoding="utf-8") as f:
            merged = json.load(f)
    except Exception as e:
        logger.error(f"Failed to load tool registry from '{registry_path}': {e}")
        return {}

    if not explicit:
        custom_path = os.path.join(base_dir, "data", "custom_tool_registry.json")
        if os.path.exists(custom_path):
            try:
                with open(custom_path, "r", encoding="utf-8") as cf:
                    custom_reg = json.load(cf)
                    if isinstance(custom_reg, dict):
                        # Custom tools cannot override core built-in tool policies
                        for k, v in custom_reg.items():
                            if k not in merged:
                                merged[k] = v
            except Exception as ce:
                logger.warning(f"Failed to load custom tool registry: {ce}")
    return merged


def check_gate(tool_name: str, args: dict, registry: Optional[dict] = None) -> GateResult:
    """
    Look up tool_name in registry.
    If missing entirely, return {"approved": False, "requires_user_action": False}
    and log a configuration error — an unregistered tool must never silently execute (Fail-Closed).
    "read_only" or "reversible" -> {"approved": True, "requires_user_action": False}.
    "irreversible" -> {"approved": False, "requires_user_action": True},
    and signals requirement for human approval.
    """
    if registry is None:
        registry = load_tool_registry()

    if tool_name not in registry:
        logger.error(
            f"CONFIGURATION ERROR: Tool '{tool_name}' is not registered in tool_registry.json! "
            f"Execution blocked under fail-closed security policy."
        )
        return {"approved": False, "requires_user_action": False}

    tool_meta = registry[tool_name]
    risk = tool_meta.get("risk", "irreversible")  # Default to irreversible if risk omitted

    if risk in ("read_only", "reversible"):
        logger.info(f"Gate check PASSED for tool '{tool_name}' (risk tier: '{risk}').")
        return {"approved": True, "requires_user_action": False}
    elif risk == "irreversible":
        logger.warning(
            f"Gate check INTERCEPTED for tool '{tool_name}' (risk tier: 'irreversible'). "
            f"Requires explicit user approval."
        )
        return {"approved": False, "requires_user_action": True}
    else:
        logger.error(f"Unknown risk tier '{risk}' for tool '{tool_name}'. Defaulting to blocked.")
        return {"approved": False, "requires_user_action": False}
