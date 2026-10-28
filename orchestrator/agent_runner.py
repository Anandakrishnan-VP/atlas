"""
ATLAS — Agent Runner Script
Phase: Web UI Bridge
Role: Reads JSON query payload from stdin, runs LangGraph agent, and writes JSON response to stdout.
"""

import sys
import json
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from orchestrator.graph import run_agent

def main():
    try:
        raw_input = sys.stdin.read().strip()
        if not raw_input:
            print(json.dumps({"error": "Empty input payload"}))
            return

        payload = json.loads(raw_input)
        prompt = payload.get("prompt", "")
        approval = payload.get("approval")
        tool_call = payload.get("current_tool_call")
        draft = payload.get("current_draft")

        res = run_agent(
            prompt,
            user_approval=approval,
            current_tool_call=tool_call,
            current_draft=draft
        )

        gate_res = res.get("gate_result") or {}
        last_msg = res["messages"][-1]["content"] if res.get("messages") else ""
        from orchestrator.router import classify_request
        route = classify_request(prompt) if prompt else "simple"

        out = {
            "requires_approval": bool(gate_res.get("requires_user_action")),
            "tool_name": res.get("current_tool_call", {}).get("name") if res.get("current_tool_call") else None,
            "args": res.get("current_tool_call", {}).get("args", {}) if res.get("current_tool_call") else {},
            "current_tool_call": res.get("current_tool_call"),
            "current_draft": res.get("current_draft"),
            "response": last_msg,
            "gate_result": gate_res,
            "route": route
        }
        print(json.dumps(out))

    except Exception as e:
        print(json.dumps({"error": str(e)}))

if __name__ == "__main__":
    main()
