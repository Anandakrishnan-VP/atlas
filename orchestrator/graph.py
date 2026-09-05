# ATLAS — Orchestrator Graph & State Machine
# Phase: 2
# Role: LangGraph orchestration loop managing routing, multi-step planning, tool execution, and retry failure loops
# Depends on: langgraph, langchain_core, orchestrator/state.py, orchestrator/router.py, subprocess, json

import json
import logging
import os
import subprocess
import sys
from typing import Dict, Any, Literal

from langgraph.graph import StateGraph, END
from orchestrator.state import AgentState
from orchestrator.router import classify_request

logger = logging.getLogger(__name__)


# Standard MCP stdio tool execution wrapper
def execute_mcp_tool(tool_name: str, args: dict) -> dict:
    """
    Executes a single tool call against the target MCP server over stdio.
    Returns parsed result dict or ToolError shape.
    """
    cmd = ["npx.cmd", "tsx", "mcp_servers/system/index.ts"] if sys.platform == "win32" else ["npx", "tsx", "mcp_servers/system/index.ts"]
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


def simple_executor_node(state: AgentState) -> dict:
    """Direct fast-path executor for simple queries."""
    # Fast path maps directly to system metrics
    tool_call = {"name": "get_system_metrics", "args": {}}
    res = execute_mcp_tool("get_system_metrics", {})
    
    if res.get("status") == "success":
        return {
            "current_tool_call": tool_call,
            "last_error": None,
            "messages": state["messages"] + [{"role": "assistant", "content": json.dumps(res["data"])}]
        }
    else:
        return {
            "current_tool_call": tool_call,
            "last_error": res,
        }


def planner_node(state: AgentState) -> dict:
    """Planner node for multi-step or retried tool execution."""
    retry_count = state.get("retry_count", 0)
    last_error = state.get("last_error")
    
    if last_error and retry_count > 0:
        logger.info(f"Planner retrying attempt {retry_count}/3 after error: {last_error['message']}")

    # System metrics tool mapping for test state
    tool_call = {"name": "get_system_metrics", "args": {}}
    return {"current_tool_call": tool_call}


def tool_executor_node(state: AgentState) -> dict:
    """Executes the tool call planned by complex planner."""
    tool_call = state.get("current_tool_call", {"name": "get_system_metrics", "args": {}})
    res = execute_mcp_tool(tool_call["name"], tool_call.get("args", {}))

    if res.get("status") == "success":
        return {
            "last_error": None,
            "messages": state["messages"] + [{"role": "assistant", "content": json.dumps(res["data"])}]
        }
    else:
        return {
            "last_error": res,
        }


def respond_node(state: AgentState) -> dict:
    """Final response node for successful executions."""
    last_msg = state["messages"][-1]["content"]
    return {"messages": state["messages"] + [{"role": "assistant", "content": f"Response: {last_msg}"}]}


def respond_with_failure_node(state: AgentState) -> dict:
    """Final failure node on max retries reached. Surfacing human-readable message only."""
    last_error = state.get("last_error", {})
    # MUST surface message (human readable), NEVER surface reason (machine code)
    human_message = last_error.get("message", "An unexpected error occurred while processing your request.")
    failure_text = f"Request failed after maximum retries: {human_message}"
    logger.error(f"Responding with failure: {failure_text}")
    return {"messages": state["messages"] + [{"role": "assistant", "content": failure_text}]}


# --- Conditional Routing Functions ---

def route_decision(state: AgentState) -> str:
    plan = state.get("plan", [])
    if plan and plan[0] == "simple":
        return "simple_executor"
    return "planner"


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
builder.add_node("simple_executor", simple_executor_node)
builder.add_node("planner", planner_node)
builder.add_node("tool_executor", tool_executor_node)
builder.add_node("increment_retry", increment_retry_node)
builder.add_node("respond", respond_node)
builder.add_node("respond_with_failure", respond_with_failure_node)

builder.set_entry_point("router")

builder.add_conditional_edges(
    "router",
    route_decision,
    {
        "simple_executor": "simple_executor",
        "planner": "planner"
    }
)

builder.add_conditional_edges(
    "simple_executor",
    check_result_decision,
    {
        "respond": "respond",
        "retry": "increment_retry",
        "max_retries_reached": "respond_with_failure"
    }
)

builder.add_edge("planner", "tool_executor")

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

graph = builder.compile()


def run_agent(user_prompt: str) -> dict:
    """Executes the ATLAS agent graph for a given user prompt."""
    initial_state: AgentState = {
        "messages": [{"role": "user", "content": user_prompt}],
        "plan": None,
        "current_tool_call": None,
        "retry_count": 0,
        "last_error": None
    }
    return graph.invoke(initial_state)
