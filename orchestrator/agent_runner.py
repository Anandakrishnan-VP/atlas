"""
ATLAS — Agent Runner & Persistent IPC Worker
Role: Executes LangGraph queries cleanly from Node/Electron/Web UIs over stdio.
      Supports both single-shot JSON input and line-delimited persistent daemon mode
      so MCPHub keeps warm child servers alive across requests!
Depends on: orchestrator/graph.py, orchestrator/router.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from orchestrator.graph import run_agent
from orchestrator.router import classify_request


def _process_payload(payload: dict) -> dict:
    prompt = payload.get("prompt", "")
    approval = payload.get("approval")
    tool_call = payload.get("current_tool_call")
    draft = payload.get("current_draft")
    history = payload.get("history")
    llm_mode = payload.get("llm_mode")  # "local" | "api" | None

    res = run_agent(
        prompt,
        user_approval=approval,
        current_tool_call=tool_call,
        current_draft=draft,
        history=history,
        llm_mode_override=llm_mode,
    )

    gate_res = res.get("gate_result") or {}
    last_msg = res["messages"][-1]["content"] if res.get("messages") else ""
    route = classify_request(prompt) if prompt else "simple"
    tools_used = res.get("tools_used") or []
    tool_outputs = res.get("tool_outputs") or []
    last_err = res.get("last_error") or {}
    active_tool = res.get("current_tool_call")

    return {
        "id": payload.get("id"),
        "requires_approval": bool(gate_res.get("requires_user_action")),
        "requires_permission": bool(gate_res.get("requires_permission")),
        "permission_request": gate_res.get("permission_request"),
        "risk_tier": gate_res.get("risk_tier"),
        "gate_preview": gate_res.get("preview"),
        "permission_denied": last_err.get("reason") == "permission_denied",
        "tool_name": active_tool.get("name") if active_tool else (tools_used[-1] if tools_used else None),
        "args": active_tool.get("args", {}) if active_tool else {},
        "tools_used": tools_used,
        "tool_outputs": tool_outputs,
        "current_tool_call": active_tool,
        "current_draft": res.get("current_draft"),
        "response": last_msg,
        "gate_result": gate_res,
        "route": route,
        "plan_mode": res.get("plan_mode"),
        "llm_meta": res.get("llm_meta"),
    }


def main():
    daemon_mode = "--daemon" in sys.argv
    if daemon_mode:
        sys.stderr.write("[AGENT_RUNNER]: Warm persistent orchestrator daemon started.\n")
        sys.stderr.flush()
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
                out = _process_payload(payload)
            except Exception as e:
                out = {"error": str(e)}
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
        return

    try:
        raw_input = sys.stdin.read().strip()
        if not raw_input:
            print(json.dumps({"error": "Empty input payload"}))
            return
        payload = json.loads(raw_input)
        print(json.dumps(_process_payload(payload)))
    except Exception as e:
        print(json.dumps({"error": str(e)}))


if __name__ == "__main__":
    main()
