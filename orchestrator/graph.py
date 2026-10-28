# ATLAS — Orchestrator Graph & State Machine
# Phase: 3
# Role: LangGraph orchestration loop with routing, mandatory confirmation gate, planner, retries, and tool execution
# Depends on: langgraph, langchain_core, orchestrator/state.py, orchestrator/router.py, orchestrator/confirmation_gate.py

import json
import logging
import os
import subprocess
import sys
from typing import Dict, Any, Literal, Optional

from langgraph.graph import StateGraph, END
from orchestrator.state import AgentState
from orchestrator.router import classify_request
from orchestrator.confirmation_gate import check_gate, load_tool_registry

logger = logging.getLogger(__name__)


TOOL_SERVER_MAP = {
    "get_system_metrics": "mcp_servers/system/index.ts",
    "execute_terminal_command": "mcp_servers/terminal/index.ts",
    "web_search": "mcp_servers/web/index.ts",
    "web_fetch": "mcp_servers/web/index.ts",
    "search_and_play_video": "mcp_servers/browser/index.ts",
    "draft_email": "mcp_servers/gmail/index.ts",
    "send_email": "mcp_servers/gmail/index.ts",
    "store_memory": "mcp_servers/memory/server.py",
    "query_memory": "mcp_servers/memory/server.py",
}


# Standard MCP stdio tool execution wrapper
def execute_mcp_tool(tool_name: str, args: dict) -> dict:
    """
    Executes a single tool call against the target MCP server over stdio.
    Returns parsed result dict or ToolError shape.
    """
    server_script = TOOL_SERVER_MAP.get(tool_name, "mcp_servers/system/index.ts")
    if server_script.endswith(".py"):
        cmd = ["python", "-u", server_script]
    else:
        cmd = ["npx.cmd", "tsx", server_script] if sys.platform == "win32" else ["npx", "tsx", server_script]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=os.environ.copy()
        )

        def send_line(data: dict):
            proc.stdin.write(json.dumps(data) + "\n")
            proc.stdin.flush()

        def read_json_line() -> dict:
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("MCP server closed stdio stream unexpectedly")
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    return json.loads(line_str)
                except json.JSONDecodeError:
                    continue

        # 1. Initialize
        send_line({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "atlas-graph-orchestrator", "version": "1.0.0"}
            }
        })
        read_json_line()

        # 2. Initialized Notification
        send_line({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {}
        })

        # 3. Call Tool
        send_line({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": args
            }
        })
        call_res = read_json_line()
        proc.terminate()
        proc.wait()

        if call_res.get("isError"):
            text_content = call_res["result"]["content"][0]["text"]
            return json.loads(text_content)

        text_content = call_res["result"]["content"][0]["text"]
        return json.loads(text_content)

    except Exception as e:
        return {
            "status": "error",
            "reason": "internal_error",
            "message": str(e),
            "retryable": True
        }


# --- LangGraph Nodes ---

def router_node(state: AgentState) -> dict:
    """Classifies user request into simple or complex branch."""
    user_input = state["messages"][-1].get("content", "")
    route = classify_request(user_input)
    logger.info(f"Router classified request as: '{route}'")
    return {"plan": [route]}


def simple_planner_node(state: AgentState) -> dict:
    """Selects target tool for fast-path query before routing into mandatory gate."""
    if state.get("current_tool_call"):
        return {"current_tool_call": state["current_tool_call"]}

    user_input = state["messages"][-1].get("content", "").lower()
    
    if "test" in user_input and "irreversible" in user_input:
        tool_call = {"name": "_test_irreversible_action", "args": {"action": "test_fast_path"}}
    elif "unregistered" in user_input or "unknown" in user_input:
        tool_call = {"name": "nonexistent_tool_123", "args": {}}
    else:
        tool_call = {"name": "get_system_metrics", "args": {}}
        
    return {"current_tool_call": tool_call}


def planner_node(state: AgentState) -> dict:
    """Selects target tool for complex/multi-step requests before routing into mandatory gate."""
    retry_count = state.get("retry_count", 0)
    last_error = state.get("last_error")
    user_input = state["messages"][-1].get("content", "").lower()

    if last_error and retry_count > 0:
        logger.info(f"Planner retrying attempt {retry_count}/3 after error: {last_error.get('message')}")

    if state.get("current_tool_call"):
        return {"current_tool_call": state["current_tool_call"]}

    if "force_send_email" in user_input:
        tool_call = {"name": "send_email", "args": {"draft_id": "draft_bypass_attempt"}}
    elif "test" in user_input and "irreversible" in user_input:
        tool_call = {"name": "_test_irreversible_action", "args": {"action": "test_complex_path"}}
    elif "unregistered" in user_input or "unknown" in user_input:
        tool_call = {"name": "unregistered_fake_tool", "args": {}}
    elif "terminal" in user_input or "command" in user_input or "run" in user_input:
        tool_call = {"name": "execute_terminal_command", "args": {"command": "echo Hello from ATLAS secure sandbox"}}
    elif "youtube" in user_input or "play" in user_input:
        tool_call = {"name": "search_and_play_video", "args": {"query": "lofi hip hop"}}
    elif "search" in user_input or "web" in user_input:
        tool_call = {"name": "web_search", "args": {"query": "model context protocol architecture"}}
    elif "store" in user_input or "remember" in user_input:
        tool_call = {"name": "store_memory", "args": {"text": "the user preferred code editor is VS Code", "metadata": {"category": "preferences"}}}
    elif "recall" in user_input or "query memory" in user_input:
        tool_call = {"name": "query_memory", "args": {"text": "what editor does the user prefer"}}
    elif "email" in user_input or "mail" in user_input:
        current_draft = state.get("current_draft")
        if current_draft and current_draft.get("draft_id"):
            # A draft already exists -> propose send_email with ONLY draft_id
            tool_call = {"name": "send_email", "args": {"draft_id": current_draft["draft_id"]}}
        else:
            # Structurally require draft_email first
            to = "test@example.com"
            subject = "ATLAS Automated Notification"
            body = "This is a summary generated by ATLAS."
            tool_call = {"name": "draft_email", "args": {"to": to, "subject": subject, "body": body}}
    else:
        tool_call = {"name": "get_system_metrics", "args": {}}

    return {"current_tool_call": tool_call}


def gate_node(state: AgentState) -> dict:
    """
    Mandatory safety node executed before tool_executor on BOTH simple and complex paths.
    Enforces fail-closed validation against config/tool_registry.json.
    """
    tool_call = state.get("current_tool_call", {"name": "get_system_metrics", "args": {}})
    registry = load_tool_registry()

    # Structural sequence guard: send_email requires pre-existing draft
    if tool_call["name"] == "send_email":
        current_draft = state.get("current_draft")
        if not current_draft or not current_draft.get("draft_id"):
            logger.error("Structural violation: Attempted to call send_email without prior draft_email.")
            return {"gate_result": {"approved": False, "requires_user_action": False, "reason": "draft_required"}}

    result = check_gate(tool_call["name"], tool_call.get("args", {}), registry)
    return {"gate_result": result}


def approval_gate_node(state: AgentState) -> dict:
    """Evaluates human authorization for irreversible tools."""
    user_approval = state.get("user_approval")
    tool_call = state.get("current_tool_call", {})
    
    if user_approval == "approved":
        logger.info(f"Human authorization GRANTED for '{tool_call.get('name')}'. Proceeding to execute.")
        return {"gate_result": {"approved": True, "requires_user_action": False}}
    elif user_approval == "denied":
        logger.info(f"Human authorization DENIED for '{tool_call.get('name')}'. Action cancelled.")
        return {"gate_result": {"approved": False, "requires_user_action": False}}
    else:
        logger.info(f"Awaiting human approval for irreversible tool '{tool_call.get('name')}'. Execution paused.")
        return {"gate_result": {"approved": False, "requires_user_action": True}}


def tool_executor_node(state: AgentState) -> dict:
    """Executes verified tool calls and updates draft state."""
    tool_call = state.get("current_tool_call", {"name": "get_system_metrics", "args": {}})
    res = execute_mcp_tool(tool_call["name"], tool_call.get("args", {}))

    if res.get("status") == "success":
        updated_state = {
            "last_error": None,
            "messages": state["messages"] + [{"role": "assistant", "content": json.dumps(res["data"])}]
        }
        if tool_call["name"] == "draft_email":
            updated_state["current_draft"] = res["data"]
        elif tool_call["name"] == "send_email":
            updated_state["current_draft"] = None
        return updated_state
    else:
        return {
            "last_error": res,
        }


def respond_node(state: AgentState) -> dict:
    """Final response node for successful executions."""
    last_msg = state["messages"][-1]["content"]
    return {"messages": state["messages"] + [{"role": "assistant", "content": f"Response: {last_msg}"}]}


def respond_with_failure_node(state: AgentState) -> dict:
    """Final failure node on max retries reached. Surfaces human-readable message only."""
    last_error = state.get("last_error", {})
    human_message = last_error.get("message", "An unexpected error occurred while processing your request.")
    failure_text = f"Request failed after maximum retries: {human_message}"
    logger.error(f"Responding with failure: {failure_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": failure_text}]}


def respond_with_cancellation_node(state: AgentState) -> dict:
    """Returns clean cancellation message when user denies an irreversible action."""
    tool_name = state.get("current_tool_call", {}).get("name", "action")
    cancel_text = f"Action '{tool_name}' was cancelled by user. No changes were made."
    logger.info(f"Responding with cancellation: {cancel_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": cancel_text}]}


def respond_with_config_error_node(state: AgentState) -> dict:
    """Returns clean security block message when an unregistered tool or structural sequence violation occurs."""
    gate_res = state.get("gate_result", {})
    if gate_res.get("reason") == "draft_required":
        block_text = "Structural sequence violation: Cannot execute 'send_email' without an active draft. Please compose a draft via 'draft_email' first."
    else:
        tool_name = state.get("current_tool_call", {}).get("name", "unknown")
        block_text = f"Execution blocked: Tool '{tool_name}' is not registered in the system allowlist."
    logger.error(f"Configuration security block: {block_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": block_text}]}


def wait_for_approval_node(state: AgentState) -> dict:
    """Halts execution and returns waiting prompt state to UI with draft details."""
    tool_call = state.get("current_tool_call", {})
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
    plan = state.get("plan", [])
    if plan and plan[0] == "simple":
        return "simple_planner"
    return "planner"


def gate_decision(state: AgentState) -> str:
    gate_res = state.get("gate_result", {})
    
    if gate_res.get("approved"):
        return "tool_executor"
    elif gate_res.get("requires_user_action"):
        return "approval_gate"
    else:
        # Unregistered tool -> fail closed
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
        return "respond"

    if retry_count < 3:
        return "retry"
    else:
        return "max_retries_reached"


def increment_retry_node(state: AgentState) -> dict:
    current_retries = state.get("retry_count", 0)
    return {"retry_count": current_retries + 1}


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

builder.set_entry_point("router")

# Router splits to simple or complex planner
builder.add_conditional_edges(
    "router",
    route_decision,
    {
        "simple_planner": "simple_planner",
        "planner": "planner"
    }
)

# BOTH simple and complex paths MUST pass through the gate!
builder.add_edge("simple_planner", "gate")
builder.add_edge("planner", "gate")

# Gate decides whether to execute, require human approval, or block unregistered tools
builder.add_conditional_edges(
    "gate",
    gate_decision,
    {
        "tool_executor": "tool_executor",
        "approval_gate": "approval_gate",
        "config_error": "respond_with_config_error"
    }
)

# Approval gate handles user decision
builder.add_conditional_edges(
    "approval_gate",
    approval_decision,
    {
        "tool_executor": "tool_executor",
        "cancelled": "respond_with_cancellation",
        "wait_for_approval": "wait_for_approval"
    }
)

# Tool execution result check
builder.add_conditional_edges(
    "tool_executor",
    check_result_decision,
    {
        "respond": "respond",
        "retry": "increment_retry",
        "max_retries_reached": "respond_with_failure"
    }
)

builder.add_edge("increment_retry", "planner")
builder.add_edge("respond", END)
builder.add_edge("respond_with_failure", END)
builder.add_edge("respond_with_cancellation", END)
builder.add_edge("respond_with_config_error", END)
builder.add_edge("wait_for_approval", END)

graph = builder.compile()


def run_agent(
    user_prompt: str,
    user_approval: Optional[Literal["approved", "denied"]] = None,
    current_tool_call: Optional[Dict[str, Any]] = None,
    current_draft: Optional[Dict[str, Any]] = None
) -> dict:
    """Executes the ATLAS agent graph for a given user prompt and approval status."""
    initial_state: AgentState = {
        "messages": [{"role": "user", "content": user_prompt}],
        "plan": None,
        "current_tool_call": current_tool_call,
        "retry_count": 0,
        "last_error": None,
        "gate_result": None,
        "user_approval": user_approval,
        "current_draft": current_draft
    }
    return graph.invoke(initial_state)

