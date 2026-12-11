"""
ATLAS — Persistent Warm MCP Hub & Dynamic Plugin Registry
Role: Manages long-lived stdio MCP server connections across built-in and custom
      user-added MCP servers, performs dynamic tool discovery, and routes execution.
Depends on: subprocess, json, threading, orchestrator/config_manager.py
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from orchestrator.config_manager import (
    DATA_DIR,
    KNOWN_SECRET_KEYS,
    get_secret,
    load_mcp_servers,
)

logger = logging.getLogger(__name__)
ROOT_DIR = Path(__file__).resolve().parent.parent
CUSTOM_TOOL_RISK_PATH = DATA_DIR / "custom_tool_registry.json"


def _resolve_python() -> str:
    venv_win = ROOT_DIR / ".venv" / "Scripts" / "python.exe"
    venv_posix = ROOT_DIR / ".venv" / "bin" / "python"
    if venv_win.exists():
        return str(venv_win)
    if venv_posix.exists():
        return str(venv_posix)
    return sys.executable or "python"


class PersistentMCPClient:
    """Maintains a single long-lived JSON-RPC stdio subprocess per MCP server."""

    def __init__(self, server_def: Dict[str, Any]):
        self.server_def = server_def
        self.server_id = server_def["id"]
        self.proc: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()
        self.req_id = 0
        self.tools: List[Dict[str, Any]] = []

    def _build_command(self) -> List[str]:
        if not self.server_def.get("builtin", True) and self.server_def.get("command"):
            cmd = [self.server_def["command"]]
            cmd.extend(self.server_def.get("args", []))
            return cmd

        entry = self.server_def.get("entry", "")
        runtime = self.server_def.get("runtime", "node")
        if runtime == "python" or entry.endswith(".py"):
            return [_resolve_python(), "-u", entry]
        npx_bin = "npx.cmd" if sys.platform == "win32" else "npx"
        return [npx_bin, "tsx", entry]

    def _build_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        # Inject configured third-party secrets from OS Keyring cleanly into child MCP env
        for key in KNOWN_SECRET_KEYS:
            val = get_secret(key)
            if val and not env.get(key):
                env[key] = val
        custom_env = self.server_def.get("env") or {}
        if isinstance(custom_env, dict):
            for k, v in custom_env.items():
                env[str(k)] = str(v)
        return env

    def _ensure_started(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        cmd = self._build_command()
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=self._build_env(),
        )
        self._send({"jsonrpc": "2.0", "id": self._next_id(), "method": "initialize", "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "atlas-mcp-hub", "version": "2.0.0"},
        }})
        self._read()
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        self._send({"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list", "params": {}})
        list_res = self._read()
        self.tools = list_res.get("result", {}).get("tools", [])

    def _next_id(self) -> int:
        self.req_id += 1
        return self.req_id

    def _send(self, data: Dict[str, Any]) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(data) + "\n")
        self.proc.stdin.flush()

    def _read(self) -> Dict[str, Any]:
        assert self.proc and self.proc.stdout
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"MCP server '{self.server_id}' closed stdio stream unexpectedly.")
            s = line.strip()
            if not s:
                continue
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                continue

    def list_tools(self) -> List[Dict[str, Any]]:
        with self.lock:
            self._ensure_started()
            return list(self.tools)

    def call_tool(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            for attempt in range(2):
                try:
                    self._ensure_started()
                    self._send({
                        "jsonrpc": "2.0",
                        "id": self._next_id(),
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": args or {}},
                    })
                    res = self._read()
                    content = res.get("result", {}).get("content", [])
                    if content and isinstance(content, list):
                        txt = content[0].get("text", "{}")
                        try:
                            return json.loads(txt)
                        except json.JSONDecodeError:
                            return {"status": "success", "data": {"output": txt}}
                    return {"status": "error", "reason": "malformed", "message": "Empty MCP response", "retryable": True}
                except Exception as exc:
                    self.stop()
                    if attempt == 1:
                        return {"status": "error", "reason": "internal_error", "message": str(exc), "retryable": True}

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


class MCPHub:
    """Manages warm clients across all enabled MCP servers plus built-in communication helpers."""

    def __init__(self) -> None:
        self._clients: Dict[str, PersistentMCPClient] = {}
        self._tool_to_server: Dict[str, str] = {}
        self._lock = threading.Lock()

    def _sync_configs(self) -> List[Dict[str, Any]]:
        servers = load_mcp_servers()
        enabled_ids = {s["id"] for s in servers if s.get("enabled", True)}
        for sid in list(self._clients.keys()):
            if sid not in enabled_ids:
                self._clients[sid].stop()
                del self._clients[sid]
        return [s for s in servers if s.get("enabled", True)]

    def discover_all(self, include_builtin_comms: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            enabled = self._sync_configs()
            all_tools: List[Dict[str, Any]] = []
            self._tool_to_server.clear()

            for srv in enabled:
                sid = srv["id"]
                if sid not in self._clients:
                    self._clients[sid] = PersistentMCPClient(srv)
                try:
                    srv_tools = self._clients[sid].list_tools()
                    for t in srv_tools:
                        self._tool_to_server[t["name"]] = sid
                        t_copy = dict(t)
                        t_copy["_server_id"] = sid
                        all_tools.append(t_copy)
                except Exception as exc:
                    logger.warning(f"Could not initialize MCP server '{sid}': {exc}")

            if include_builtin_comms:
                all_tools.extend([
                    {
                        "name": "get_pc_health",
                        "description": "Reads detailed PC hardware, CPU, memory, disk storage, battery, and top running processes (requires user System Metrics permission).",
                        "inputSchema": {"type": "object", "properties": {}},
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "list_approved_files",
                        "description": "Lists files inside a user-approved PC folder (requires File Access permission).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "folder_path": {"type": "string", "description": "Optional approved directory path; leave blank to list approved roots."},
                            },
                        },
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "read_approved_file",
                        "description": "Reads text content from a file inside a user-approved PC folder (capped safely at 12 KB).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "file_path": {"type": "string", "description": "Path to file inside an approved folder."},
                            },
                            "required": ["file_path"],
                        },
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "search_pc_files",
                        "description": "Searches approved folders on the user's PC for files or folders matching a name or wildcard pattern (e.g. 'resume', '*.pdf').",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Filename, keyword, or glob pattern to search for."},
                                "folder_path": {"type": "string", "description": "Optional specific folder inside approved folders to search."},
                            },
                            "required": ["query"],
                        },
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "create_folder",
                        "description": "Creates a new folder inside user-approved locations.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "folder_path": {"type": "string", "description": "Folder name or full path inside an approved directory."},
                            },
                            "required": ["folder_path"],
                        },
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "delete_file",
                        "description": "Permanently deletes a single file inside approved folders (always gated by human confirmation).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "file_path": {"type": "string", "description": "File path or filename inside approved folders to delete."},
                            },
                            "required": ["file_path"],
                        },
                        "_server_id": "_pc_system",
                    },
                    {
                        "name": "open_application",
                        "description": "Opens an installed desktop application on the user's PC (e.g. Notepad, Calculator, VS Code, Chrome).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "app_name": {"type": "string", "description": "Name of the application to open."},
                            },
                            "required": ["app_name"],
                        },
                        "_server_id": "_pc_system",
                    },
                ])
                if get_secret("TELEGRAM_BOT_TOKEN"):
                    all_tools.append({
                        "name": "send_telegram_update",
                        "description": "Sends a message update or briefing directly to the user's Telegram.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"message": {"type": "string", "description": "Text update to send."}},
                            "required": ["message"],
                        },
                        "_server_id": "_comms",
                    })
                if get_secret("TWILIO_ACCOUNT_SID") and get_secret("TWILIO_AUTH_TOKEN"):
                    all_tools.append({
                        "name": "place_update_call",
                        "description": "Places a real outbound Twilio phone call to speak an important update to the user.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"message": {"type": "string", "description": "Spoken update message to deliver on phone call."}},
                            "required": ["message"],
                        },
                        "_server_id": "_comms",
                    })
            return all_tools

    def execute(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if tool_name == "get_pc_health":
            return _execute_pc_health()
        if tool_name == "list_approved_files":
            return _execute_list_approved_files(args.get("folder_path", ""))
        if tool_name == "read_approved_file":
            return _execute_read_approved_file(args.get("file_path", ""))
        if tool_name == "search_pc_files":
            from orchestrator.pc_tools import search_pc_files
            return search_pc_files(args.get("query", ""), args.get("folder_path", ""))
        if tool_name == "create_folder":
            from orchestrator.pc_tools import create_folder
            return create_folder(args.get("folder_path", ""))
        if tool_name == "delete_file":
            from orchestrator.pc_tools import delete_file
            return delete_file(args.get("file_path", ""))
        if tool_name == "open_application":
            from orchestrator.pc_tools import open_application
            return open_application(args.get("app_name", ""))
        if tool_name == "send_telegram_update":
            return _execute_telegram_send(args.get("message", ""))
        if tool_name == "place_update_call":
            return _execute_twilio_call(args.get("message", ""))

        if tool_name not in self._tool_to_server:
            self.discover_all(include_builtin_comms=False)

        sid = self._tool_to_server.get(tool_name)
        if not sid or sid not in self._clients:
            return {"status": "error", "reason": "not_found", "message": f"No active MCP server owns tool '{tool_name}'.", "retryable": False}
        return self._clients[sid].call_tool(tool_name, args)

    def register_custom_tools_default_risk(self) -> Dict[str, Any]:
        """Registers newly discovered tools from custom external MCP servers safely as irreversible by default."""
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        existing: Dict[str, Any] = {}
        if CUSTOM_TOOL_RISK_PATH.exists():
            try:
                existing = json.loads(CUSTOM_TOOL_RISK_PATH.read_text(encoding="utf-8"))
            except Exception:
                existing = {}

        servers = {s["id"]: s for s in load_mcp_servers()}
        changed = False
        for t in self.discover_all(include_builtin_comms=False):
            sid = t.get("_server_id")
            if sid and not servers.get(sid, {}).get("builtin", True):
                if t["name"] not in existing:
                    existing[t["name"]] = {"risk": "irreversible", "timeout_ms": 15000, "server_id": sid}
                    changed = True
        if changed:
            CUSTOM_TOOL_RISK_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        return existing


def _execute_pc_health() -> Dict[str, Any]:
    from orchestrator.permissions import get_detailed_pc_health, record_audit
    info = get_detailed_pc_health()
    if not info.get("permitted"):
        record_audit("pc_health_blocked", "Blocked get_pc_health because system_metrics permission is disabled", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": info.get("message", "PC Metrics permission is required. Grant it in PC Access & Health."),
            "retryable": False,
        }
    record_audit("pc_health_read", "Read detailed CPU, RAM, storage, and process metrics", allowed=True)
    return {"status": "success", "data": info}


def _execute_list_approved_files(folder_path: str = "") -> Dict[str, Any]:
    from orchestrator.permissions import is_path_within_approved_folders, load_permissions, record_audit
    perms = load_permissions()
    if not perms.get("filesystem_read"):
        record_audit("filesystem_blocked", "Blocked list_approved_files because filesystem_read permission is disabled", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": "Folder access is turned off. Grant File Access permission in PC Access & Health.",
            "retryable": False,
        }
    target = (folder_path or "").strip()
    if not target:
        return {"status": "success", "data": {"approved_folders": perms.get("approved_folders", [])}}
    if not is_path_within_approved_folders(target):
        record_audit("filesystem_blocked", f"Blocked unapproved path access: {target}", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": f"Access denied: '{target}' is outside your approved folders.",
            "retryable": False,
        }
    try:
        items = []
        for entry in sorted(Path(target).iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:60]:
            items.append({
                "name": entry.name,
                "type": "folder" if entry.is_dir() else "file",
                "size_bytes": entry.stat().st_size if entry.is_file() else None,
            })
        record_audit("filesystem_list", f"Listed {target}", allowed=True)
        return {"status": "success", "data": {"folder": str(Path(target).resolve()), "entries": items}}
    except Exception as exc:
        return {"status": "error", "reason": "fs_error", "message": str(exc), "retryable": False}


def _execute_read_approved_file(file_path: str) -> Dict[str, Any]:
    from orchestrator.permissions import is_path_within_approved_folders, load_permissions, record_audit
    perms = load_permissions()
    if not perms.get("filesystem_read"):
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": "Folder access is turned off. Grant File Access permission in PC Access & Health.",
            "retryable": False,
        }
    target = (file_path or "").strip()
    if not target or not is_path_within_approved_folders(target):
        record_audit("filesystem_blocked", f"Blocked read outside approved folders: {target}", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": f"Access denied: '{target}' is outside your approved folders.",
            "retryable": False,
        }
    try:
        p = Path(target).resolve()
        if not p.is_file():
            return {"status": "error", "reason": "not_found", "message": f"File not found: {target}", "retryable": False}
        text = p.read_text(encoding="utf-8", errors="replace")[:12000]
        record_audit("filesystem_read", f"Read file {p.name}", allowed=True)
        return {"status": "success", "data": {"path": str(p), "content": text}}
    except Exception as exc:
        return {"status": "error", "reason": "fs_error", "message": str(exc), "retryable": False}


def _execute_telegram_send(message: str) -> Dict[str, Any]:
    token = get_secret("TELEGRAM_BOT_TOKEN")
    chat_id = get_secret("TELEGRAM_ALLOWED_USER_ID")
    if not token or not chat_id:
        return {"status": "error", "reason": "auth_expired", "message": "Telegram Bot Token or Allowed Chat ID not configured.", "retryable": False}
    try:
        import httpx
        with httpx.Client(timeout=10.0) as client:
            r = client.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat_id, "text": message})
            r.raise_for_status()
        return {"status": "success", "data": {"sent": True, "channel": "telegram", "chat_id": chat_id}}
    except Exception as exc:
        return {"status": "error", "reason": "telegram_failed", "message": str(exc), "retryable": True}


def _execute_twilio_call(message: str) -> Dict[str, Any]:
    sid = get_secret("TWILIO_ACCOUNT_SID")
    auth = get_secret("TWILIO_AUTH_TOKEN")
    from_num = get_secret("TWILIO_FROM_NUMBER")
    to_num = get_secret("USER_PHONE_NUMBER")
    if not all([sid, auth, from_num, to_num]):
        return {"status": "error", "reason": "auth_expired", "message": "Twilio phone credentials are incomplete in Settings.", "retryable": False}
    try:
        import html
        import httpx
        safe_msg = html.escape(message or "Hello, this is ATLAS with an update.")
        twiml = f"<Response><Say voice='Polly.Matthew'>{safe_msg}</Say></Response>"
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json",
                auth=(sid, auth),
                data={"To": to_num, "From": from_num, "Twiml": twiml},
            )
            r.raise_for_status()
            call_data = r.json()
        return {"status": "success", "data": {"call_sid": call_data.get("sid"), "to": to_num, "status": call_data.get("status")}}
    except Exception as exc:
        return {"status": "error", "reason": "call_failed", "message": str(exc), "retryable": True}


_GLOBAL_HUB: Optional[MCPHub] = None


def get_mcp_hub() -> MCPHub:
    global _GLOBAL_HUB
    if _GLOBAL_HUB is None:
        _GLOBAL_HUB = MCPHub()
    return _GLOBAL_HUB
