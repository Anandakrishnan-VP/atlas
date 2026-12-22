"""
ATLAS — DeskDive Autonomous Bridge MCP Server
Role: Exposes high-level DeskDive task delegation (`deskdive_run_task`) and readiness
      diagnostics (`deskdive_doctor`) cleanly via JSON-RPC stdio alongside DeskDive's
      native `deskdive mcp` server (desktop_observe, desktop_act, overlay_annotate,
      session_status, session_resume, session_stop).
"""

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR))

from orchestrator.deskdive_manager import run_deskdive_doctor, run_deskdive_task


TOOLS_SCHEMA = [
    {
        "name": "deskdive_run_task",
        "description": "Delegates a full live screen-and-mouse desktop task to the DeskDive Rust agent (clicking UI buttons, typing across desktop software, inspecting live open apps). User can stop anytime by moving mouse or pressing Esc twice.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Clear instruction for what DeskDive should do on screen (e.g. 'Inspect the active window and summarize the error')."},
                "text_only": {"type": "boolean", "description": "True to run typed prompt without microphone capture (default true)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "deskdive_doctor",
        "description": "Checks DeskDive display capture, input injection, and model readiness on this PC.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def dispatch_tool(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if tool_name == "deskdive_run_task":
        return run_deskdive_task(
            prompt=str(args.get("prompt", "")),
            text_only=bool(args.get("text_only", True)),
        )
    if tool_name == "deskdive_doctor":
        res = run_deskdive_doctor()
        if res.get("ok"):
            return {"status": "success", "data": res}
        return {"status": "error", "reason": "not_ready", "message": res.get("error", "DeskDive check failed."), "retryable": False}
    return {"status": "error", "reason": "not_found", "message": f"Unknown tool '{tool_name}'.", "retryable": False}


def main() -> None:
    sys.stderr.write("[DESKDIVE_BRIDGE]: DeskDive bridge MCP active\n")
    sys.stderr.flush()
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        s = line.strip()
        if not s:
            continue
        try:
            req = json.loads(s)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "atlas-deskdive-bridge", "version": "1.0.0"},
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "tools/call":
            params = req.get("params", {})
            res = dispatch_tool(params.get("name", ""), params.get("arguments", {}) or {})
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res)}],
                    "isError": res.get("status") == "error",
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
