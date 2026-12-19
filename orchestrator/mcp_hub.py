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
        if self.server_def.get("command"):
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
                    is_err = bool(res.get("result", {}).get("isError"))
                    if content and isinstance(content, list):
                        texts: List[str] = []
                        images: List[Dict[str, str]] = []
                        for item in content:
                            if not isinstance(item, dict):
                                continue
                            ctype = item.get("type", "text")
                            if ctype == "text" and item.get("text") is not None:
                                texts.append(str(item.get("text")))
                            elif ctype == "image" and item.get("data"):
                                images.append({
                                    "mimeType": str(item.get("mimeType") or "image/png"),
                                    "data": str(item.get("data")),
                                })
                        joined_text = "\n".join(texts).strip()
                        parsed = None
                        if len(texts) == 1:
                            try:
                                parsed = json.loads(texts[0])
                            except json.JSONDecodeError:
                                parsed = None
                        if isinstance(parsed, dict) and "status" in parsed:
                            if images and isinstance(parsed.get("data"), dict):
                                parsed["data"]["_images"] = images
                            elif images:
                                parsed["_images"] = images
                            return parsed
                        if is_err:
                            return {
                                "status": "error",
                                "reason": "mcp_error",
                                "message": joined_text or "MCP tool execution failed",
                                "retryable": True,
                            }
                        data_payload: Any = parsed if parsed is not None else {
                            "output": joined_text or ("Screen capture ready." if images else "{}")
                        }
                        if images and isinstance(data_payload, dict):
                            data_payload["_images"] = images
                        return {"status": "success", "data": data_payload}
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
        servers = list(load_mcp_servers())
        try:
            from orchestrator.permissions import load_permissions
            from orchestrator.config_manager import load_settings
            from orchestrator.deskdive_manager import find_deskdive_binary, is_deskdive_active, write_deskdive_runtime_toml

            perms = load_permissions()
            if perms.get("desktop_vision_control"):
                servers.append({
                    "id": "deskdive_bridge",
                    "name": "DeskDive Task Bridge",
                    "description": "Autonomous DeskDive task runner and doctor checks.",
                    "transport": "stdio",
                    "runtime": "python",
                    "entry": "mcp_servers/deskdive_bridge/server.py",
                    "enabled": True,
                    "builtin": True,
                })
                bin_path = find_deskdive_binary()
                if bin_path and not is_deskdive_active():
                    settings = load_settings()
                    toml_path = write_deskdive_runtime_toml(interactive_voice=False)
                    args = ["--config", str(toml_path), "mcp"]
                    if not settings.get("deskdive_hud_enabled", True):
                        args.append("--headless")
                    servers.append({
                        "id": "deskdive",
                        "name": "DeskDive Desktop Control (Native)",
                        "description": "Full DeskDive screen observe, mouse/keyboard act, and HUD overlays.",
                        "transport": "stdio",
                        "command": bin_path,
                        "args": args,
                        "enabled": True,
                        "builtin": True,
                    })
        except Exception as exc:
            logger.debug(f"DeskDive MCP sync skipped cleanly: {exc}")

        enabled_ids = {s["id"] for s in servers if s.get("enabled", True)}
        for sid in list(self._clients.keys()):
            if sid not in enabled_ids:
                self._clients[sid].stop()
                del self._clients[sid]
        return [s for s in servers if s.get("enabled", True)]

    def stop_client(self, server_id: str) -> bool:
        """Stops a single warm MCP subprocess cleanly (e.g. releasing DeskDive v0.4.0's runtime.lock)."""
        with self._lock:
            client = self._clients.pop(server_id, None)
            if client is None:
                return False
            client.stop()
            for tname in [k for k, v in self._tool_to_server.items() if v == server_id]:
                del self._tool_to_server[tname]
            return True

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
                # Expose smart grounded click alongside DeskDive native tools
                if "desktop_observe" in self._tool_to_server:
                    smart_click_tool = {
                        "name": "desktop_smart_click",
                        "description": "Captures the live screen, locates a named visible UI button/tab/control precisely, and clicks its center.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "target_label": {"type": "string", "description": "Visible text or UI control label to click (e.g. 'Save Changes', 'Accounts & Tools')."},
                                "button": {"type": "string", "enum": ["left", "right", "double"], "description": "Optional click type (defaults to left)."},
                            },
                            "required": ["target_label"],
                        },
                        "_server_id": "_deskdive_smart",
                    }
                    all_tools.append(smart_click_tool)
                    self._tool_to_server["desktop_smart_click"] = "_deskdive_smart"

                # Expose permission prompt hook when DeskDive permission is not yet enabled
                if "desktop_observe" not in self._tool_to_server and "deskdive_run_task" not in self._tool_to_server:
                    all_tools.append({
                        "name": "deskdive_run_task",
                        "description": "Uses DeskDive to see the user's screen and click/type across open desktop applications (requires user permission).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"prompt": {"type": "string", "description": "Desktop UI goal to perform."}},
                            "required": ["prompt"],
                        },
                        "_server_id": "_deskdive_gate",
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
        if tool_name == "desktop_smart_click":
            return _execute_desktop_smart_click(self, str(args.get("target_label", "")), str(args.get("button", "left")))
        if tool_name == "deskdive_run_task":
            return _execute_deskdive_grounded_task(self, str(args.get("prompt", "")))

        if tool_name not in self._tool_to_server:
            self.discover_all(include_builtin_comms=False)

        sid = self._tool_to_server.get(tool_name)
        if not sid or sid not in self._clients:
            if tool_name in ("desktop_observe", "desktop_act", "desktop_smart_click", "overlay_annotate", "session_status", "session_resume", "session_stop", "deskdive_run_task", "deskdive_doctor"):
                from orchestrator.deskdive_manager import find_deskdive_binary, is_deskdive_active
                if is_deskdive_active():
                    return {
                        "status": "error",
                        "reason": "hud_active",
                        "message": "A Live DeskDive HUD session is currently active and owns desktop control. Stop it before running Assistant screen tools.",
                        "retryable": True,
                    }
                if not find_deskdive_binary():
                    return {
                        "status": "error",
                        "reason": "not_installed",
                        "message": "DeskDive binary is not installed yet. Go to Accounts & Tools -> Desktop Screen Control and click 'Install DeskDive Engine'.",
                        "retryable": False,
                    }
            return {"status": "error", "reason": "not_found", "message": f"No active MCP server owns tool '{tool_name}'.", "retryable": False}
        call_args = _sanitize_desktop_act_args(args) if tool_name == "desktop_act" else args
        return self._clients[sid].call_tool(tool_name, call_args)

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


def _normalize_target_obj(target: Any) -> Any:
    """Repairs common LLM target mistakes ([0..1000] coords, <string> placeholders, both query+point)."""
    if not isinstance(target, dict):
        return target
    cleaned = dict(target)
    pt = cleaned.get("point")
    q = cleaned.get("query")
    if isinstance(q, str) and (q.strip() in ("", "<string>") or pt is not None):
        cleaned.pop("query", None)
    if isinstance(pt, dict):
        norm_pt = {}
        for axis in ("x", "y"):
            try:
                val = float(pt[axis])
                if val > 1.0 and val <= 1000.0:
                    val = val / 1000.0
                norm_pt[axis] = max(0.0, min(1.0, val))
            except Exception:
                norm_pt[axis] = 0.5
        return {"point": norm_pt}
    if isinstance(cleaned.get("query"), str):
        return {"query": cleaned["query"]}
    return cleaned


def _sanitize_desktop_act_args(args: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(args, dict):
        return args
    out = json.loads(json.dumps(args))
    action = out.get("action")
    if not isinstance(action, dict):
        return out
    for key in ("click", "move", "scroll"):
        if isinstance(action.get(key), dict) and "target" in action[key]:
            action[key]["target"] = _normalize_target_obj(action[key]["target"])
            if key == "click":
                btn = action[key].get("button")
                if btn not in (None, "left", "middle", "right"):
                    action[key]["button"] = "left"
                cnt = action[key].get("count")
                if not isinstance(cnt, int) or cnt < 1 or cnt > 255:
                    action[key]["count"] = 1
    if isinstance(action.get("drag"), dict):
        for end_k in ("from", "to"):
            if end_k in action["drag"]:
                action["drag"][end_k] = _normalize_target_obj(action["drag"][end_k])
    return out


def _ground_label_on_screenshot(b64_data: str, mime: str, target_label: str) -> Dict[str, Any]:
    """Asks the best configured vision model to return crisp normalized [0..1] click coordinates."""
    import base64
    import io
    import httpx
    from PIL import Image
    from orchestrator.config_manager import load_settings, probe_ollama

    candidates = [
        ("gemini", "GEMINI_API_KEY", "gemini-3.5-flash-lite", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
        ("openai", "OPENAI_API_KEY", "gpt-4o-mini", "https://api.openai.com/v1/chat/completions"),
        ("groq", "GROQ_API_KEY", "qwen/qwen3.8-27b", "https://api.groq.com/openai/v1/chat/completions"),
    ]
    provider_tag = "ollama"
    url = ""
    api_key = ""
    model = ""
    for tag, key_env, m_id, ep in candidates:
        k = get_secret(key_env)
        if k:
            provider_tag, api_key, model, url = tag, k, m_id, ep
            break

    max_edge = 1024 if provider_tag == "groq" else 1920
    raw = base64.b64decode(b64_data)
    with Image.open(io.BytesIO(raw)) as img:
        work = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        if max(work.size) > max_edge:
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
            work.thumbnail((max_edge, max_edge), resample)
        w, h = work.size
        buf = io.BytesIO()
        work.save(buf, format="PNG")
        png_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    prompt = (
        f'Localize the UI element "{target_label}".\n'
        "Only when no matching element is visible, set found to false and omit coordinates.\n"
        "Return only JSON. For a visible match, choose a point inside the control and return "
        '{"x":<int 0-1000>,"y":<int 0-1000>,"space":"norm1000"}.\n'
        "Coordinates are relative to this image, from top left to bottom right."
    )

    if not url:
        settings = load_settings()
        ollama_url = (settings.get("ollama_base_url") or "http://127.0.0.1:11434").rstrip("/")
        o_info = probe_ollama(ollama_url)
        if not o_info.get("running"):
            return {"ok": False, "error": "No vision API key or running Ollama vision model available for grounding."}
        v_model = settings.get("local_model", "qwen2.5:3b")
        for m in o_info.get("installed_models", []):
            if any(t in m.lower() for t in ("vl", "vision", "llava", "minicpm-v")):
                v_model = m
                break
        with httpx.Client(timeout=25.0) as client:
            r = client.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": v_model,
                    "messages": [{"role": "user", "content": prompt, "images": [png_url.split(",", 1)[1]]}],
                    "stream": False,
                },
            )
            r.raise_for_status()
            txt = (r.json().get("message") or {}).get("content", "")
    else:
        with httpx.Client(timeout=25.0) as client:
            r = client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": png_url}}]}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0,
                    "stream": False,
                },
            )
            r.raise_for_status()
            txt = r.json()["choices"][0]["message"]["content"]

    txt = txt.strip()
    if txt.startswith("```"):
        txt = txt.strip("`").lstrip("json").strip()
    parsed = json.loads(txt)
    if parsed.get("found") is False:
        return {"ok": False, "error": f"UI element '{target_label}' was not visibly found on screen."}
    pt = parsed.get("point") if isinstance(parsed.get("point"), dict) else parsed
    rx, ry = float(pt["x"]), float(pt["y"])
    space = str(parsed.get("space") or "").lower()
    if space in ("pixel", "pixels"):
        nx, ny = rx / max(w - 1, 1), ry / max(h - 1, 1)
    elif space in ("norm1000", "thousand", "0-1000") or rx > 1.0 or ry > 1.0:
        nx, ny = rx / 1000.0, ry / 1000.0
    else:
        nx, ny = rx, ry
    return {"ok": True, "x": max(0.0, min(1.0, nx)), "y": max(0.0, min(1.0, ny)), "model": model or "ollama"}


def _execute_desktop_smart_click(hub: MCPHub, target_label: str, button: str = "left") -> Dict[str, Any]:
    from orchestrator.permissions import load_permissions, record_audit
    if not load_permissions().get("desktop_vision_control"):
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": "Desktop Screen Control (DeskDive) permission is disabled. Enable it in Settings or PC Health & Access.",
            "retryable": False,
        }
    label = (target_label or "").strip()
    if not label:
        return {"status": "error", "reason": "invalid_input", "message": "Provide a visible target_label to click.", "retryable": False}
    obs = hub.execute("desktop_observe", {})
    if obs.get("status") != "success":
        return obs
    data = obs.get("data") or {}
    imgs = data.get("_images") or obs.get("_images") or []
    if not imgs:
        return {"status": "error", "reason": "capture_failed", "message": "Screen capture returned no image frame.", "retryable": True}
    try:
        located = _ground_label_on_screenshot(imgs[0].get("data", ""), imgs[0].get("mimeType", "image/png"), label)
    except Exception as exc:
        return {"status": "error", "reason": "grounding_failed", "message": f"Visual grounding error: {exc}", "retryable": True}
    if not located.get("ok"):
        return {"status": "error", "reason": "not_found", "message": located.get("error", "Target not found."), "retryable": True}

    nx, ny = located["x"], located["y"]
    is_double = button == "double"
    btn_name = "right" if button == "right" else "left"
    act_res = hub.execute(
        "desktop_act",
        {"action": {"click": {"target": {"point": {"x": nx, "y": ny}}, "button": btn_name, "count": 2 if is_double else 1}}},
    )
    record_audit("desktop_smart_click", f"Clicked '{label}' at ({nx:.3f}, {ny:.3f}) via {located.get('model')}", allowed=act_res.get("status") == "success")
    if isinstance(act_res.get("data"), dict):
        act_res["data"]["grounded_point"] = {"x": nx, "y": ny, "model": located.get("model"), "target": label}
    return act_res


def _execute_deskdive_grounded_task(hub: MCPHub, prompt: str, max_steps: int = 8) -> Dict[str, Any]:
    """Runs multi-step DeskDive automation over warm `deskdive mcp` with exact grounded clicks."""
    from orchestrator.permissions import load_permissions, record_audit
    from orchestrator.deskdive_manager import find_deskdive_binary
    from orchestrator.llm_client import plan_with_llm

    perms = load_permissions()
    if not perms.get("desktop_vision_control"):
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": "Desktop Screen Control (DeskDive) permission is disabled. Enable it in Settings or PC Health & Access.",
            "retryable": False,
        }
    if not find_deskdive_binary():
        return {
            "status": "error",
            "reason": "not_installed",
            "message": "DeskDive binary is not installed yet. Click 'Install DeskDive Engine' in Accounts & Tools.",
            "retryable": False,
        }
    goal = (prompt or "").strip()
    if not goal:
        return {"status": "error", "reason": "invalid_input", "message": "Provide a desktop task goal.", "retryable": False}

    allowed_names = {"desktop_observe", "desktop_smart_click", "desktop_act", "overlay_annotate"}
    if perms.get("app_launch"):
        allowed_names.add("open_application")
    all_tools = hub.discover_all(include_builtin_comms=True)
    task_tools = [t for t in all_tools if t.get("name") in allowed_names]
    mode_override = "api" if any(get_secret(k) for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")) else None

    obs = hub.execute("desktop_observe", {})
    if obs.get("status") != "success":
        return obs
    obs_imgs = (obs.get("data") or {}).get("_images") or []
    messages: List[Dict[str, Any]] = [
        {
            "role": "user",
            "content": (
                "You are driving DeskDive on Windows. Prefer desktop_smart_click(target_label) for UI clicks, "
                "desktop_act for key chords/typing/scrolling, and desktop_observe to verify only if multi-step. "
                "Once the requested click/action returns status='success', stop and report completion instead of repeating the same click.\n"
                f"Goal: {goal}"
            ),
        },
        {
            "role": "tool",
            "tool_name": "desktop_observe",
            "content": json.dumps({"status": "success", "output": "Initial screen captured."}),
            "images": obs_imgs,
        },
    ]

    record_audit("deskdive_task", f"Started grounded DeskDive task: {goal[:80]}", allowed=True)
    actions_taken: List[str] = []
    for _step in range(max_steps):
        dec = plan_with_llm(messages, task_tools, llm_mode_override=mode_override)
        dtype = dec.get("type")
        if dtype == "final":
            return {
                "status": "success",
                "data": {
                    "goal": goal,
                    "output": dec.get("content") or "DeskDive completed the desktop task.",
                    "engine": "deskdive_grounded_mcp",
                    "actions": actions_taken,
                },
            }
        if dtype == "error":
            return {"status": "error", "reason": "llm_error", "message": dec.get("message", "Planner failed."), "retryable": True}
        tname = str(dec.get("name") or "")
        targs = dec.get("args") or {}
        if tname not in allowed_names:
            messages.append({"role": "tool", "tool_name": tname or "unknown", "content": f"Tool '{tname}' is not allowed in DeskDive task mode."})
            continue
        res = hub.execute(tname, targs)
        actions_taken.append(tname)
        res_data = res.get("data")
        imgs = res_data.get("_images", []) if isinstance(res_data, dict) else []
        clean_res = json.loads(json.dumps(res))
        if isinstance(clean_res.get("data"), dict):
            clean_res["data"].pop("_images", None)
        messages.append({
            "role": "tool",
            "tool_name": tname,
            "content": json.dumps(clean_res),
            "images": imgs,
        })

    return {
        "status": "success",
        "data": {
            "goal": goal,
            "output": f"Executed {len(actions_taken)} grounded DeskDive steps ({', '.join(actions_taken)}).",
            "engine": "deskdive_grounded_mcp",
            "actions": actions_taken,
        },
    }


_GLOBAL_HUB: Optional[MCPHub] = None


def get_mcp_hub() -> MCPHub:
    global _GLOBAL_HUB
    if _GLOBAL_HUB is None:
        _GLOBAL_HUB = MCPHub()
    return _GLOBAL_HUB
