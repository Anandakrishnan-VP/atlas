# ATLAS — Orchestrator Graph & State Machine
# Role: LangGraph orchestration loop with <1ms fast-path router, multi-step LLM planner,
#       mandatory fail-closed confirmation gate, retries, and warm MCP execution.
# Depends on: langgraph, orchestrator/state.py, orchestrator/router.py,
#             orchestrator/confirmation_gate.py, orchestrator/mcp_hub.py, orchestrator/llm_client.py

import json
import logging
import os
import re
from typing import Any, Dict, List, Literal, Optional

from langgraph.graph import StateGraph, END
from orchestrator.state import AgentState
from orchestrator.router import classify_request
from orchestrator.confirmation_gate import check_gate, load_tool_registry
from orchestrator.config_manager import resolve_active_llm
from orchestrator.llm_client import plan_with_llm
from orchestrator.mcp_hub import get_mcp_hub

logger = logging.getLogger(__name__)

MAX_PLAN_STEPS = 8


def execute_mcp_tool(tool_name: str, args: dict) -> dict:
    """Executes a tool call via the persistent warm MCPHub."""
    try:
        return get_mcp_hub().execute(tool_name, args or {})
    except Exception as e:
        return {
            "status": "error",
            "reason": "internal_error",
            "message": str(e),
            "retryable": True,
        }


def _should_use_deterministic_mode(state: AgentState) -> bool:
    """Preserves deterministic behavior for acceptance suites or when selected LLM is not connected."""
    if os.environ.get("ATLAS_SIMULATE_GMAIL") == "true":
        return True
    if os.environ.get("ATLAS_PLANNER_MODE") == "deterministic":
        return True
    if os.environ.get("ATLAS_DEBUG_FAIL"):
        return True
    if state.get("plan_mode") == "deterministic":
        return True
    active = resolve_active_llm(override_mode=state.get("llm_mode_override"))
    return not active.get("ready", False)


def _last_user_prompt(state: AgentState) -> str:
    for m in reversed(state.get("messages", [])):
        if m.get("role") == "user":
            return str(m.get("content", ""))
    return ""


def _deterministic_tool_choice(state: AgentState) -> Dict[str, Any]:
    """Fallback keyword tool router when operating offline without any LLM configured."""
    user_input = _last_user_prompt(state).lower()

    if "force_send_email" in user_input:
        return {"name": "send_email", "args": {"draft_id": "draft_bypass_attempt"}}
    if "test" in user_input and "irreversible" in user_input:
        return {"name": "_test_irreversible_action", "args": {"action": "test_complex_path"}}
    if "unregistered" in user_input or "unknown" in user_input:
        return {"name": "unregistered_fake_tool", "args": {}}
    if "terminal" in user_input or "command" in user_input or "run " in user_input:
        cmd = "dir" if "dir" in user_input else "echo Hello from ATLAS secure sandbox"
        return {"name": "execute_terminal_command", "args": {"command": cmd}}

    raw_prompt = _last_user_prompt(state).strip()
    # Deterministic PC folder/file/app helpers when operating offline without LLM
    m_folder = re.search(r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder|directory)(?:\s+(?:called|named))?\s+(.+)$", raw_prompt, re.I)
    if m_folder:
        return {"name": "create_folder", "args": {"folder_path": m_folder.group(1).strip()}}

    m_delete = re.search(r"(?:delete|remove)\s+(?:the\s+)?(?:file\s+)?(.+)$", raw_prompt, re.I)
    if m_delete and not any(w in user_input for w in ("task", "memory", "event", "meeting", "appointment", "calendar")):
        return {"name": "delete_file", "args": {"file_path": m_delete.group(1).strip()}}

    m_find = re.search(r"(?:where\s+is|find\s+(?:the\s+)?file|locate\s+(?:file\s+)?|search\s+(?:for\s+)?(?:the\s+)?file(?:s)?(?:\s+named|\s+called)?|search\s+pc\s+for)\s+(.+)$", raw_prompt, re.I)
    if m_find:
        q_clean = re.sub(r"\s+(?:on\s+my\s+pc|on\s+pc|in\s+my\s+pc|exists)$", "", m_find.group(1).strip(), flags=re.I).strip()
        return {"name": "search_pc_files", "args": {"query": q_clean}}

    if "stop deskdive" in user_input or "cancel deskdive" in user_input:
        return {"name": "session_stop", "args": {}}
    if any(k in user_input for k in ("observe screen", "take screenshot", "take a screenshot", "look at my screen", "what is on my screen", "what's on my screen")):
        return {"name": "desktop_observe", "args": {}}
    if any(k in user_input for k in ("using deskdive", "use deskdive", "deskdive ", "automate on screen", "click on screen")):
        return {"name": "deskdive_run_task", "args": {"prompt": raw_prompt, "text_only": True}}

    m_open = re.search(r"^(?:open|launch|start)\s+(.+)$", raw_prompt, re.I)
    if m_open and "youtube" not in user_input and "http" not in user_input:
        return {"name": "open_application", "args": {"app_name": m_open.group(1).strip()}}

    # Deterministic Smart Home control (bulbs, fans, switches/plugs)
    if "smart home" in user_input or "smart device" in user_input or ("list" in user_input and any(w in user_input for w in ("bulb", "light", "fan", "plug"))):
        return {"name": "list_smart_devices", "args": {}}

    is_turn_off = any(w in user_input for w in ("turn off", "switch off", "shut off", "power off", "off "))
    desired_state = "off" if is_turn_off else "on"
    m_pct = re.search(r"(\d{1,3})\s*%?", user_input)
    pct_val = max(1, min(100, int(m_pct.group(1)))) if (m_pct and any(k in user_input for k in ("dim", "bright", "%", "speed", "level", "to "))) else None

    if ("turn off all" in user_input or "turn off everything" in user_input or "all lights off" in user_input or "all devices" in user_input):
        return {"name": "control_smart_switch", "args": {"device_name": "all", "state": desired_state}}

    if any(w in user_input for w in ("bulb", "light", "lamp", "havells", "glamax")):
        color_val = ""
        for cname in ("warm white", "cool white", "daylight", "red", "green", "blue", "purple", "cyan", "yellow", "orange", "pink", "white"):
            if cname in user_input:
                color_val = cname
                break
        if "dim" in user_input and pct_val is None:
            pct_val = 40
        args_l: Dict[str, Any] = {"device_name": raw_prompt, "state": desired_state}
        if pct_val is not None:
            args_l["brightness"] = pct_val
        if color_val:
            args_l["color"] = color_val
        return {"name": "control_smart_light", "args": args_l}

    if "fan" in user_input and any(w in user_input for w in ("turn ", "switch ", "set ", "speed", "on", "off")):
        args_f: Dict[str, Any] = {"device_name": raw_prompt, "state": desired_state}
        if pct_val is not None:
            args_f["speed"] = pct_val
        return {"name": "control_smart_fan", "args": args_f}

    if any(w in user_input for w in ("plug", "switch")) and any(w in user_input for w in ("turn ", "switch ", "toggle ")):
        return {"name": "control_smart_switch", "args": {"device_name": raw_prompt, "state": desired_state}}

    if "pc health" in user_input or "storage" in user_input or "disk" in user_input or "battery" in user_input or "processes" in user_input:
        return {"name": "get_pc_health", "args": {}}
    if "list files" in user_input or "approved folder" in user_input or "my files" in user_input:
        return {"name": "list_approved_files", "args": {"folder_path": ""}}
    if "youtube" in user_input or "play" in user_input:
        return {"name": "search_and_play_video", "args": {"query": "lofi hip hop"}}
    if "briefing" in user_input or "morning" in user_input or "summary today" in user_input:
        return {"name": "get_daily_briefing", "args": {}}
    m_sched_del = re.search(r"(?:cancel|delete|remove)\s+(?:the\s+)?(?:event|meeting|appointment)\s+(.+)$", raw_prompt, re.I)
    if m_sched_del:
        return {"name": "delete_calendar_event", "args": {"event_id": m_sched_del.group(1).strip()}}
    m_sched_add = re.search(r"(?:schedule|book|add\s+event|add\s+meeting)\s+(.+?)\s+(?:at|for|on)\s+(.+)$", raw_prompt, re.I)
    if m_sched_add:
        return {"name": "create_calendar_event", "args": {"title": m_sched_add.group(1).strip(), "start_time": m_sched_add.group(2).strip()}}
    if "calendar" in user_input or "my schedule" in user_input or "today's events" in user_input or "meetings today" in user_input or "events today" in user_input:
        return {"name": "list_calendar_events", "args": {"date": "tomorrow" if "tomorrow" in user_input else "today", "days": 7}}
    if "list task" in user_input or "my task" in user_input or "to-do" in user_input or "todo" in user_input:
        return {"name": "list_tasks", "args": {"status": "pending"}}
    if "add task" in user_input or "create task" in user_input:
        title = _last_user_prompt(state).split(":", 1)[-1].strip() if ":" in _last_user_prompt(state) else _last_user_prompt(state)
        return {"name": "add_task", "args": {"title": title}}
    if "remind" in user_input:
        return {"name": "schedule_reminder", "args": {"message": _last_user_prompt(state), "remind_at": "in 15 minutes"}}
    if "list reminder" in user_input or "my reminder" in user_input:
        return {"name": "list_reminders", "args": {}}
    if "note" in user_input and ("list" in user_input or "search" in user_input or "show" in user_input):
        return {"name": "search_notes", "args": {"query": ""}}
    if "inbox" in user_input or "unread" in user_input or "check email" in user_input:
        return {"name": "list_emails", "args": {"query": "is:unread", "max_results": 5}}
    if "search" in user_input or "web" in user_input:
        return {"name": "web_search", "args": {"query": _last_user_prompt(state)}}
    if "store" in user_input or "remember" in user_input:
        return {"name": "store_memory", "args": {"text": _last_user_prompt(state), "metadata": {"category": "preferences"}}}
    if "recall" in user_input or "query memory" in user_input:
        return {"name": "query_memory", "args": {"text": _last_user_prompt(state)}}
    if "email" in user_input or "mail" in user_input:
        current_draft = state.get("current_draft")
        if current_draft and current_draft.get("draft_id"):
            return {"name": "send_email", "args": {"draft_id": current_draft["draft_id"]}}
        return {
            "name": "draft_email",
            "args": {
                "to": "test@example.com",
                "subject": "ATLAS Automated Notification",
                "body": "This is a summary generated by ATLAS.",
            },
        }
    return {"name": "get_system_metrics", "args": {}}


# --- LangGraph Nodes ---

def router_node(state: AgentState) -> dict:
    """Classifies user request into simple or complex branch."""
    user_input = _last_user_prompt(state)
    route = classify_request(user_input)
    mode = "deterministic" if _should_use_deterministic_mode(state) else "llm"
    logger.info(f"Router classified request as: '{route}' (mode={mode})")
    return {"plan": [route], "plan_mode": mode}


def simple_planner_node(state: AgentState) -> dict:
    """Selects target tool for fast-path query before routing into mandatory gate."""
    if state.get("current_tool_call"):
        return {"current_tool_call": state["current_tool_call"]}

    user_input = _last_user_prompt(state).lower()
    if "test" in user_input and "irreversible" in user_input:
        tool_call = {"name": "_test_irreversible_action", "args": {"action": "test_fast_path"}}
    elif "unregistered" in user_input or "unknown" in user_input:
        tool_call = {"name": "nonexistent_tool_123", "args": {}}
    else:
        tool_call = {"name": "get_system_metrics", "args": {}}

    return {"current_tool_call": tool_call}


def planner_node(state: AgentState) -> dict:
    """Multi-step LLM planner (or deterministic fallback) selecting next tool or final answer."""
    retry_count = state.get("retry_count", 0)
    last_error = state.get("last_error")
    step_count = state.get("step_count", 0) or 0

    if last_error and retry_count > 0:
        logger.info(f"Planner retrying attempt {retry_count}/3 after error: {last_error.get('message')}")

    # Preserve pre-supplied tool call (e.g. Gate resumption after user Approval/Denial)
    if state.get("current_tool_call") and not last_error:
        return {"current_tool_call": state["current_tool_call"]}

    if state.get("plan_mode") == "deterministic" or _should_use_deterministic_mode(state):
        return {"current_tool_call": _deterministic_tool_choice(state), "plan_mode": "deterministic"}

    # Live LLM multi-step planning
    hub = get_mcp_hub()
    tools = hub.discover_all(include_builtin_comms=True)
    decision = plan_with_llm(
        messages=state.get("messages", []),
        tools=tools,
        current_draft=state.get("current_draft"),
        llm_mode_override=state.get("llm_mode_override"),
    )

    if decision.get("type") == "tool_call" and decision.get("name"):
        return {
            "current_tool_call": {"name": decision["name"], "args": decision.get("args") or {}},
            "final_response": None,
            "step_count": step_count + 1,
            "llm_meta": {"provider": decision.get("provider"), "model": decision.get("model")},
        }

    if decision.get("type") == "final":
        return {
            "current_tool_call": None,
            "final_response": decision.get("content", "Done."),
            "llm_meta": {"provider": decision.get("provider"), "model": decision.get("model")},
        }

    # If LLM encountered an error (e.g. Ollama stopped or invalid key), report notice clearly alongside deterministic fallback
    err_msg = decision.get("message", "Selected AI model failed to respond.")
    logger.warning(f"LLM unavailable ({err_msg}); falling back cleanly.")
    return {
        "current_tool_call": _deterministic_tool_choice(state),
        "plan_mode": "deterministic",
        "llm_meta": {"warning": err_msg},
    }


def gate_node(state: AgentState) -> dict:
    """Mandatory fail-closed safety & permission gate executed before EVERY tool invocation."""
    from orchestrator.permissions import check_tool_permission, get_tool_risk_override, record_audit
    from orchestrator.pc_tools import inspect_delete_target, resolve_application_target

    tool_call = state.get("current_tool_call") or {"name": "get_system_metrics", "args": {}}
    tool_name = tool_call["name"]
    tool_args = tool_call.get("args", {}) or {}
    registry = load_tool_registry()

    if tool_name == "send_email":
        current_draft = state.get("current_draft")
        if not current_draft or not current_draft.get("draft_id"):
            logger.error("Structural violation: Attempted to call send_email without prior draft_email.")
            return {"gate_result": {"approved": False, "requires_user_action": False, "reason": "draft_required"}}

    # 1. Check granular OS PC permission first
    perm_check = check_tool_permission(tool_name)
    if not perm_check.get("permitted"):
        req_meta = perm_check.get("permission_request", {})
        record_audit("permission_prompted", f"Tool '{tool_name}' requested missing permission '{req_meta.get('key')}'", allowed=False)
        return {
            "gate_result": {
                "approved": False,
                "requires_user_action": False,
                "requires_permission": True,
                "permission_request": req_meta,
            }
        }

    # 2. Check fail-closed tool registry + user risk gate overrides
    result = dict(check_gate(tool_name, tool_args, registry))
    if tool_name in registry:
        base_risk = registry[tool_name].get("risk", "irreversible")
        effective_risk = get_tool_risk_override(tool_name, base_risk)
        result["risk_tier"] = effective_risk

        preview_info: Dict[str, Any] = {}
        if tool_name == "delete_file":
            inspect = inspect_delete_target(tool_args.get("file_path", ""))
            if not inspect.get("ok"):
                return {
                    "gate_result": {
                        "approved": False,
                        "requires_user_action": False,
                        "reason": "invalid_target",
                        "message": inspect.get("error", "Invalid delete target."),
                    }
                }
            preview_info = {
                "resolved_path": inspect["resolved_path"],
                "size_bytes": inspect["size_bytes"],
                "risk_level": "Irreversible — Permanent File Deletion",
            }
        elif tool_name == "open_application":
            app_res = resolve_application_target(tool_args.get("app_name", ""))
            if not app_res.get("ok"):
                return {
                    "gate_result": {
                        "approved": False,
                        "requires_user_action": False,
                        "reason": "invalid_target",
                        "message": app_res.get("error", "Application not found."),
                    }
                }
            preview_info = {
                "app": app_res["display_name"],
                "target": app_res["target"],
                "risk_level": "Application Launch Gate",
            }
        elif tool_name == "create_folder":
            preview_info = {
                "folder": tool_args.get("folder_path", ""),
                "risk_level": "Folder Creation Gate",
            }
        elif tool_name == "control_smart_switch" and str(tool_args.get("device_name", "")).strip().lower() in ("all", "everything", "all devices"):
            effective_risk = "irreversible"
            result["risk_tier"] = "irreversible"
            preview_info = {
                "device": "All Smart Home Devices",
                "state": tool_args.get("state", "off"),
                "risk_level": "Bulk Smart Home Switch Gate",
            }

        if preview_info:
            result["preview"] = preview_info

        if effective_risk == "irreversible":
            result["approved"] = False
            result["requires_user_action"] = True
        elif effective_risk in ("read_only", "reversible") and base_risk != "irreversible":
            result["approved"] = True
            result["requires_user_action"] = False

    return {"gate_result": result}


def approval_gate_node(state: AgentState) -> dict:
    """Evaluates human authorization for irreversible tools."""
    user_approval = state.get("user_approval")
    tool_call = state.get("current_tool_call") or {}
    prev_gate = state.get("gate_result") or {}

    if user_approval == "approved":
        logger.info(f"Human authorization GRANTED for '{tool_call.get('name')}'.")
        return {"gate_result": {**prev_gate, "approved": True, "requires_user_action": False}}
    elif user_approval == "denied":
        logger.info(f"Human authorization DENIED for '{tool_call.get('name')}'.")
        return {"gate_result": {**prev_gate, "approved": False, "requires_user_action": False}}
    else:
        logger.info(f"Awaiting human approval for irreversible tool '{tool_call.get('name')}'.")
        return {"gate_result": {**prev_gate, "approved": False, "requires_user_action": True}}


def tool_executor_node(state: AgentState) -> dict:
    """Executes verified tool calls via MCPHub and updates state cleanly."""
    tool_call = state.get("current_tool_call") or {"name": "get_system_metrics", "args": {}}
    tool_name = tool_call["name"]
    res = execute_mcp_tool(tool_name, tool_call.get("args", {}))
    used = list(state.get("tools_used") or [])
    if tool_name not in used:
        used.append(tool_name)
    outputs = list(state.get("tool_outputs") or [])

    if res.get("status") == "success":
        raw_data = res.get("data", {})
        data_clean = dict(raw_data) if isinstance(raw_data, dict) else raw_data
        images = []
        if isinstance(data_clean, dict) and "_images" in data_clean:
            images = data_clean.pop("_images") or []
            if images and isinstance(images[0], dict) and images[0].get("data"):
                mime = images[0].get("mimeType") or "image/png"
                data_clean["preview_image"] = f"data:{mime};base64,{images[0]['data']}"
        outputs.append({"name": tool_name, "data": data_clean})

        # Keep raw JSON string passed to LLM lightweight by stripping base64 thumbnail URI
        llm_data = dict(data_clean) if isinstance(data_clean, dict) else data_clean
        if isinstance(llm_data, dict):
            llm_data.pop("preview_image", None)
        tool_msg: Dict[str, Any] = {
            "role": "tool",
            "tool_name": tool_name,
            "content": json.dumps(llm_data),
        }
        if images:
            tool_msg["images"] = images

        updated_state: Dict[str, Any] = {
            "last_error": None,
            "tools_used": used,
            "tool_outputs": outputs,
            "user_approval": None,  # Never carry single approval token to subsequent tools
            "messages": state["messages"] + [tool_msg],
        }
        if tool_name == "draft_email":
            updated_state["current_draft"] = res["data"]
        elif tool_name == "send_email":
            updated_state["current_draft"] = None
        if state.get("plan_mode") == "llm":
            updated_state["current_tool_call"] = None
        return updated_state

    return {"last_error": res, "tools_used": used, "tool_outputs": outputs}


def respond_node(state: AgentState) -> dict:
    """Produces final assistant message (natural LLM synthesis or deterministic payload)."""
    if state.get("final_response"):
        text = state["final_response"]
    else:
        last_msg = state["messages"][-1]["content"]
        text = f"Response: {last_msg}"
    return {"messages": state["messages"] + [{"role": "assistant", "content": text}]}


def respond_with_failure_node(state: AgentState) -> dict:
    last_error = state.get("last_error", {})
    human_message = last_error.get("message", "An unexpected error occurred while processing your request.")
    failure_text = f"Request failed after maximum retries: {human_message}"
    logger.error(f"Responding with failure: {failure_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": failure_text}]}


def respond_with_cancellation_node(state: AgentState) -> dict:
    tool_name = (state.get("current_tool_call") or {}).get("name", "action")
    cancel_text = f"Action '{tool_name}' was cancelled by user. No changes were made."
    logger.info(f"Responding with cancellation: {cancel_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": cancel_text}]}


def respond_with_config_error_node(state: AgentState) -> dict:
    gate_res = state.get("gate_result", {})
    if gate_res.get("reason") == "draft_required":
        block_text = (
            "Structural sequence violation: Cannot execute 'send_email' without an active draft. "
            "Please compose a draft via 'draft_email' first."
        )
    elif gate_res.get("reason") == "invalid_target":
        block_text = gate_res.get("message", "Target path or application was blocked or not found.")
    else:
        tool_name = (state.get("current_tool_call") or {}).get("name", "unknown")
        block_text = f"Execution blocked: Tool '{tool_name}' is not registered in the system allowlist."
    logger.error(f"Configuration security block: {block_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": block_text}]}


def wait_for_permission_node(state: AgentState) -> dict:
    """Halts execution cleanly when a required PC permission is disabled and requests user opt-in."""
    gate_res = state.get("gate_result", {})
    perm_req = gate_res.get("permission_request") or {}
    label = perm_req.get("label", perm_req.get("key", "PC Permission"))
    pause_text = f"Permission needed: Enable '{label}' to allow ATLAS to continue this task."
    return {"messages": state["messages"] + [{"role": "assistant", "content": pause_text}]}


def wait_for_approval_node(state: AgentState) -> dict:
    tool_call = state.get("current_tool_call") or {}
    draft = state.get("current_draft")
    if tool_call.get("name") == "send_email" and draft:
        pause_text = (
            f"Execution paused: Awaiting approval for 'send_email'. "
            f"Draft recipient: {draft.get('to')}, Subject: '{draft.get('subject')}', "
            f"Preview: '{draft.get('body_preview')}'"
        )
    else:
        pause_text = f"Execution paused: Awaiting approval for '{tool_call.get('name')}'."
    return {"messages": state["messages"] + [{"role": "assistant", "content": pause_text}]}


# --- Conditional Routing Functions ---

def route_decision(state: AgentState) -> str:
    # If resuming an explicit pending tool call from approval, go straight to planner -> gate
    if state.get("current_tool_call") and state.get("user_approval"):
        return "planner"
    plan = state.get("plan", [])
    if plan and plan[0] == "simple":
        return "simple_planner"
    return "planner"


def planner_decision(state: AgentState) -> str:
    if state.get("final_response") and not state.get("current_tool_call"):
        return "respond"
    return "gate"


def gate_decision(state: AgentState) -> str:
    gate_res = state.get("gate_result", {})
    if gate_res.get("requires_permission"):
        return "permission_needed"
    if gate_res.get("approved"):
        return "tool_executor"
    elif gate_res.get("requires_user_action"):
        return "approval_gate"
    else:
        return "config_error"


def approval_decision(state: AgentState) -> str:
    user_approval = state.get("user_approval")
    if user_approval == "approved":
        return "tool_executor"
    elif user_approval == "denied":
        return "cancelled"
    else:
        return "wait_for_approval"


def check_result_decision(state: AgentState) -> str:
    last_error = state.get("last_error")
    retry_count = state.get("retry_count", 0)

    if not last_error or last_error.get("status") == "success":
        tools_used = state.get("tools_used") or []
        step_cap = 16 if any(t in tools_used for t in ("desktop_observe", "desktop_smart_click", "desktop_act", "overlay_annotate")) else MAX_PLAN_STEPS
        if (
            state.get("plan_mode") == "llm"
            and (state.get("step_count") or 0) < step_cap
            and state.get("plan") != ["simple"]
        ):
            return "continue"
        return "respond"

    if last_error.get("retryable") is False:
        return "max_retries_reached"
    if retry_count < 3:
        return "retry"
    return "max_retries_reached"


def increment_retry_node(state: AgentState) -> dict:
    return {"retry_count": state.get("retry_count", 0) + 1}


# --- Build Graph ---

builder = StateGraph(AgentState)

builder.add_node("router", router_node)
builder.add_node("simple_planner", simple_planner_node)
builder.add_node("planner", planner_node)
builder.add_node("gate", gate_node)
builder.add_node("approval_gate", approval_gate_node)
builder.add_node("tool_executor", tool_executor_node)
builder.add_node("increment_retry", increment_retry_node)
builder.add_node("respond", respond_node)
builder.add_node("respond_with_failure", respond_with_failure_node)
builder.add_node("respond_with_cancellation", respond_with_cancellation_node)
builder.add_node("respond_with_config_error", respond_with_config_error_node)
builder.add_node("wait_for_approval", wait_for_approval_node)
builder.add_node("wait_for_permission", wait_for_permission_node)

builder.set_entry_point("router")

builder.add_conditional_edges(
    "router",
    route_decision,
    {"simple_planner": "simple_planner", "planner": "planner"},
)

# Simple fast-path ALWAYS passes through the mandatory gate
builder.add_edge("simple_planner", "gate")

# Planner either finishes with direct synthesis or routes EVERY tool call through the mandatory gate
builder.add_conditional_edges(
    "planner",
    planner_decision,
    {"respond": "respond", "gate": "gate"},
)

builder.add_conditional_edges(
    "gate",
    gate_decision,
    {
        "tool_executor": "tool_executor",
        "approval_gate": "approval_gate",
        "permission_needed": "wait_for_permission",
        "config_error": "respond_with_config_error",
    },
)

builder.add_conditional_edges(
    "approval_gate",
    approval_decision,
    {
        "tool_executor": "tool_executor",
        "cancelled": "respond_with_cancellation",
        "wait_for_approval": "wait_for_approval",
    },
)

builder.add_conditional_edges(
    "tool_executor",
    check_result_decision,
    {
        "respond": "respond",
        "continue": "planner",
        "retry": "increment_retry",
        "max_retries_reached": "respond_with_failure",
    },
)

builder.add_edge("increment_retry", "planner")
builder.add_edge("respond", END)
builder.add_edge("respond_with_failure", END)
builder.add_edge("respond_with_cancellation", END)
builder.add_edge("respond_with_config_error", END)
builder.add_edge("wait_for_approval", END)
builder.add_edge("wait_for_permission", END)

graph = builder.compile()


def run_agent(
    user_prompt: str,
    user_approval: Optional[Literal["approved", "denied"]] = None,
    current_tool_call: Optional[Dict[str, Any]] = None,
    current_draft: Optional[Dict[str, Any]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    llm_mode_override: Optional[str] = None,
) -> dict:
    """Executes the ATLAS agent graph for a given user prompt and approval status."""
    msgs: List[Dict[str, Any]] = []
    if isinstance(history, list):
        for item in history[-10:]:
            if isinstance(item, dict) and item.get("role") in ("user", "assistant") and item.get("content"):
                msgs.append({"role": item["role"], "content": str(item["content"])})
    msgs.append({"role": "user", "content": user_prompt})

    initial_state: AgentState = {
        "messages": msgs,
        "plan": None,
        "current_tool_call": current_tool_call,
        "retry_count": 0,
        "last_error": None,
        "gate_result": None,
        "user_approval": user_approval,
        "current_draft": current_draft,
        "step_count": 0,
        "final_response": None,
        "plan_mode": None,
        "tools_used": [],
        "tool_outputs": [],
        "llm_meta": None,
        "llm_mode_override": llm_mode_override,
    }
    return graph.invoke(initial_state)
