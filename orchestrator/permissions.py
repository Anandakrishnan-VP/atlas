"""
ATLAS — OS System Permissions, Scoped Folder Security & Elevation Manager
Role: Enforces explicit user-granted PC access scopes (telemetry, scoped files,
      terminal, native OS admin/root UAC elevation), logs security audits, and
      provides rich PC health diagnostics when authorized.
Depends on: ctypes, json, os, platform, subprocess, psutil
"""

import ctypes
import json
import logging
import os
import platform
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import psutil
except Exception:
    psutil = None

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
PERMISSIONS_PATH = DATA_DIR / "pc_permissions.json"
AUDIT_LOG_PATH = DATA_DIR / "permission_audit.json"
DEFAULT_SANDBOX = str((ROOT_DIR / "sandbox_tmp").resolve())

DEFAULT_PERMISSIONS: Dict[str, Any] = {
    "system_metrics": False,
    "filesystem_read": False,
    "filesystem_write": False,
    "filesystem_delete": False,
    "app_launch": False,
    "terminal_commands": True,
    "admin_elevation": False,
    "global_hotkey": False,
    "smarthome_control": False,
    "desktop_vision_control": False,
    "browser_automation": True,
    "microphone": True,
    "approved_folders": [DEFAULT_SANDBOX],
    "admin_verified_at": None,
    "risk_gates": {
        "confirm_create_folder": False,
        "confirm_app_launch": True,
        "confirm_delete_file": True,
        "confirm_desktop_actions": False,
    },
}

PERMISSION_METADATA: Dict[str, Dict[str, Any]] = {
    "system_metrics": {
        "key": "system_metrics",
        "label": "PC Health & Hardware Metrics",
        "description": "Allow ATLAS to read live CPU, memory, disk storage, battery, and active apps.",
        "risk_tier": "read_only",
        "is_filesystem": False,
    },
    "filesystem_read": {
        "key": "filesystem_read",
        "label": "Search & Read Approved Folders",
        "description": "Allow ATLAS to locate and read files strictly inside folders you approve.",
        "risk_tier": "read_only",
        "is_filesystem": True,
    },
    "filesystem_write": {
        "key": "filesystem_write",
        "label": "Create Folders",
        "description": "Allow ATLAS to create new folders inside your approved locations.",
        "risk_tier": "reversible",
        "is_filesystem": True,
    },
    "filesystem_delete": {
        "key": "filesystem_delete",
        "label": "Delete Files (With Approval)",
        "description": "Allow proposing file deletions inside approved folders. Always requires a confirmation click per file.",
        "risk_tier": "irreversible",
        "is_filesystem": True,
    },
    "app_launch": {
        "key": "app_launch",
        "label": "Open Desktop Applications",
        "description": "Allow ATLAS to launch installed apps like Notepad, Calculator, Browser, or VS Code.",
        "risk_tier": "gated_launch",
        "is_filesystem": False,
    },
    "terminal_commands": {
        "key": "terminal_commands",
        "label": "Sandboxed Terminal Commands",
        "description": "Allow allowlisted shell commands inside sandbox_tmp (always asks confirmation).",
        "risk_tier": "irreversible",
        "is_filesystem": False,
    },
    "global_hotkey": {
        "key": "global_hotkey",
        "label": "Global Quick-Summon Shortcut",
        "description": "Allow ATLAS to listen system-wide for your summon shortcut (e.g. Alt+Space) while minimized.",
        "risk_tier": "read_only",
        "is_filesystem": False,
    },
    "smarthome_control": {
        "key": "smarthome_control",
        "label": "Smart Home Devices (Bulbs, Fans & Plugs)",
        "description": "Allow ATLAS to check states and control paired Wi-Fi smart bulbs (Havells/Tuya), fans, and plugs.",
        "risk_tier": "reversible",
        "is_filesystem": False,
    },
    "desktop_vision_control": {
        "key": "desktop_vision_control",
        "label": "Desktop Screen & Mouse Automation (DeskDive)",
        "description": "Let ATLAS see open windows and click/type across desktop apps using DeskDive (move mouse or press Esc twice anytime to stop).",
        "risk_tier": "reversible",
        "is_filesystem": False,
    },
}

TOOL_PERMISSION_MAP: Dict[str, str] = {
    "get_pc_health": "system_metrics",
    "list_approved_files": "filesystem_read",
    "read_approved_file": "filesystem_read",
    "search_pc_files": "filesystem_read",
    "create_folder": "filesystem_write",
    "delete_file": "filesystem_delete",
    "open_application": "app_launch",
    "list_smart_devices": "smarthome_control",
    "control_smart_light": "smarthome_control",
    "control_smart_fan": "smarthome_control",
    "control_smart_switch": "smarthome_control",
    "deskdive_run_task": "desktop_vision_control",
    "deskdive_doctor": "desktop_vision_control",
    "desktop_observe": "desktop_vision_control",
    "desktop_act": "desktop_vision_control",
    "desktop_smart_click": "desktop_vision_control",
    "overlay_annotate": "desktop_vision_control",
    "session_status": "desktop_vision_control",
    "session_resume": "desktop_vision_control",
    "session_stop": "desktop_vision_control",
}


def get_common_user_folders() -> List[Dict[str, str]]:
    """Returns existing standard user directories (Desktop, Documents, Downloads) for easy safe selection."""
    home = Path.home()
    candidates = [("Desktop", home / "Desktop"), ("Documents", home / "Documents"), ("Downloads", home / "Downloads")]
    out = []
    for label, p in candidates:
        if p.is_dir():
            out.append({"label": label, "path": str(p.resolve())})
    return out


def is_protected_os_path(target_path: str) -> bool:
    """Hard security guardrail: prevents accessing/deleting core OS directories or ATLAS system files."""
    try:
        resolved = Path(target_path).resolve()
        resolved_str = str(resolved).lower()
        parts_lower = {p.lower() for p in resolved.parts}
        # Block root drive itself (e.g. C:\ or /)
        if len(resolved.parts) <= 1:
            return True
        blocked_names = {"windows", "system32", "syswow64", "program files", "program files (x86)", "programdata", "$recycle.bin", "system", "etc", "usr", "bin", "sbin"}
        if parts_lower & blocked_names:
            return True
        # Protect ATLAS core code directories from accidental deletion via assistant tools
        atlas_code_dirs = [ROOT_DIR / "orchestrator", ROOT_DIR / "mcp_servers", ROOT_DIR / "frontend", ROOT_DIR / "config"]
        for cdir in atlas_code_dirs:
            c_res = cdir.resolve()
            if resolved == c_res or c_res in resolved.parents:
                return True
        if resolved_str == str(ROOT_DIR.resolve()).lower():
            return True
        return False
    except Exception:
        return True


def check_tool_permission(tool_name: str) -> Dict[str, Any]:
    """
    Checks if a tool's required PC permission is enabled.
    Returns {"permitted": True} or {"permitted": False, "permission_request": {...}}.
    """
    perm_key = TOOL_PERMISSION_MAP.get(tool_name)
    if not perm_key:
        return {"permitted": True}

    perms = load_permissions()
    if perms.get(perm_key):
        return {"permitted": True}

    meta = dict(PERMISSION_METADATA.get(perm_key, {"key": perm_key, "label": perm_key, "description": ""}))
    meta["suggested_folders"] = get_common_user_folders() if meta.get("is_filesystem") else []
    meta["approved_folders"] = perms.get("approved_folders", [])
    return {"permitted": False, "permission_request": meta}


def get_tool_risk_override(tool_name: str, registry_risk: str) -> str:
    """Applies user's per-capability risk gate preferences (never downgrades locked irreversible tools)."""
    if tool_name in ("delete_file", "execute_terminal_command", "send_email", "place_update_call"):
        return "irreversible"  # Hard-locked fail-closed safety invariant
    perms = load_permissions()
    gates = perms.get("risk_gates") or {}
    if tool_name == "create_folder" and gates.get("confirm_create_folder"):
        return "irreversible"
    if tool_name == "open_application":
        return "irreversible" if gates.get("confirm_app_launch", True) else "reversible"
    if tool_name in ("deskdive_run_task", "desktop_act") and gates.get("confirm_desktop_actions", False):
        return "irreversible"
    return registry_risk


def load_permissions() -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    merged = dict(DEFAULT_PERMISSIONS)
    merged["approved_folders"] = list(DEFAULT_PERMISSIONS["approved_folders"])
    if PERMISSIONS_PATH.exists():
        try:
            stored = json.loads(PERMISSIONS_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                merged.update(stored)
        except Exception:
            pass
    if not isinstance(merged.get("approved_folders"), list) or not merged["approved_folders"]:
        merged["approved_folders"] = [DEFAULT_SANDBOX]
    default_gates = dict(DEFAULT_PERMISSIONS["risk_gates"])
    if isinstance(merged.get("risk_gates"), dict):
        default_gates.update(merged["risk_gates"])
    default_gates["confirm_delete_file"] = True  # Locked irreversible invariant
    merged["risk_gates"] = default_gates
    return merged


def save_permissions(updates: Dict[str, Any], actor: str = "user") -> Dict[str, Any]:
    current = load_permissions()
    for k in DEFAULT_PERMISSIONS:
        if k in updates:
            if k == "risk_gates" and isinstance(updates[k], dict):
                merged_gates = dict(current.get("risk_gates") or DEFAULT_PERMISSIONS["risk_gates"])
                merged_gates.update(updates[k])
                merged_gates["confirm_delete_file"] = True  # Never allow disabling delete confirmation
                current["risk_gates"] = merged_gates
            else:
                current[k] = updates[k]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PERMISSIONS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    record_audit("permissions_updated", f"Updated scopes by {actor}: {list(updates.keys())}", allowed=True)
    return current


def record_audit(event: str, detail: str, allowed: bool = True) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    entries: List[Dict[str, Any]] = []
    if AUDIT_LOG_PATH.exists():
        try:
            entries = json.loads(AUDIT_LOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            entries = []
    entries.insert(0, {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "event": event,
        "detail": detail,
        "allowed": allowed,
    })
    AUDIT_LOG_PATH.write_text(json.dumps(entries[:100], indent=2), encoding="utf-8")


def get_audit_log(limit: int = 30) -> List[Dict[str, Any]]:
    if not AUDIT_LOG_PATH.exists():
        return []
    try:
        entries = json.loads(AUDIT_LOG_PATH.read_text(encoding="utf-8"))
        return entries[:limit]
    except Exception:
        return []


def is_process_elevated() -> bool:
    """Checks whether the current ATLAS runtime process has OS Administrator / root privileges."""
    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except Exception:
        return False


def request_os_admin_elevation(reason: str = "Enable system-level PC diagnostics and authorized admin actions") -> Dict[str, Any]:
    """
    Triggers an authentic native OS elevation prompt (Windows UAC / macOS osascript / Linux pkexec)
    when the user explicitly requests root/admin authorization from the desktop settings.
    Never called silently in background.
    """
    sys_name = platform.system()
    if is_process_elevated():
        updated = save_permissions({"admin_elevation": True, "admin_verified_at": datetime.now().isoformat(timespec="seconds")})
        record_audit("admin_elevation_granted", f"Already running elevated: {reason}", allowed=True)
        return {"granted": True, "already_elevated": True, "permissions": updated}

    if sys_name == "Windows":
        try:
            # Launch an explicit Windows UAC prompt; user clicks Yes or No in OS secure desktop
            ps_cmd = (
                "try { "
                "$p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c echo ATLAS-UAC-OK' "
                "-Verb RunAs -WindowStyle Hidden -Wait -PassThru; "
                "exit $p.ExitCode "
                "} catch { exit 1 }"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=45,
            )
            if res.returncode == 0:
                updated = save_permissions({
                    "admin_elevation": True,
                    "system_metrics": True,
                    "admin_verified_at": datetime.now().isoformat(timespec="seconds"),
                })
                record_audit("uac_elevation_granted", f"Windows UAC prompt approved: {reason}", allowed=True)
                return {"granted": True, "permissions": updated}
            record_audit("uac_elevation_denied", f"Windows UAC prompt declined/failed: {reason}", allowed=False)
            return {"granted": False, "reason": "Windows UAC prompt was declined or cancelled by user."}
        except Exception as exc:
            record_audit("uac_elevation_error", str(exc), allowed=False)
            return {"granted": False, "reason": str(exc)}

    if sys_name == "Darwin":
        try:
            res = subprocess.run(
                ["osascript", "-e", 'do shell script "true" with administrator privileges'],
                capture_output=True, text=True, timeout=45
            )
            if res.returncode == 0:
                updated = save_permissions({"admin_elevation": True, "system_metrics": True, "admin_verified_at": datetime.now().isoformat(timespec="seconds")})
                record_audit("macos_admin_granted", reason, allowed=True)
                return {"granted": True, "permissions": updated}
            return {"granted": False, "reason": "macOS administrator prompt cancelled."}
        except Exception as exc:
            return {"granted": False, "reason": str(exc)}

    # Linux polkit
    try:
        res = subprocess.run(["pkexec", "true"], capture_output=True, text=True, timeout=45)
        if res.returncode == 0:
            updated = save_permissions({"admin_elevation": True, "system_metrics": True, "admin_verified_at": datetime.now().isoformat(timespec="seconds")})
            record_audit("polkit_admin_granted", reason, allowed=True)
            return {"granted": True, "permissions": updated}
        return {"granted": False, "reason": "Administrator authentication cancelled."}
    except Exception as exc:
        return {"granted": False, "reason": str(exc)}


def is_path_within_approved_folders(target_path: str) -> bool:
    perms = load_permissions()
    has_any_fs_perm = bool(
        perms.get("filesystem_read") or perms.get("filesystem_write") or perms.get("filesystem_delete")
    )
    if not has_any_fs_perm:
        return False
    if is_protected_os_path(target_path):
        return False
    try:
        resolved_target = Path(target_path).resolve()
        for folder in perms.get("approved_folders", []):
            base = Path(folder).resolve()
            if resolved_target == base or base in resolved_target.parents:
                return True
    except Exception:
        return False
    return False


def add_approved_folder(folder_path: str) -> Dict[str, Any]:
    clean = str(Path(folder_path).resolve())
    if not os.path.isdir(clean):
        raise ValueError(f"Directory does not exist: {clean}")
    if is_protected_os_path(clean):
        raise ValueError(f"System directory cannot be added as an editable folder: {clean}")
    perms = load_permissions()
    folders = list(perms.get("approved_folders", []))
    if clean not in folders:
        folders.append(clean)
    return save_permissions({"filesystem_read": True, "approved_folders": folders})


def remove_approved_folder(folder_path: str) -> Dict[str, Any]:
    clean = str(Path(folder_path).resolve())
    perms = load_permissions()
    folders = [f for f in perms.get("approved_folders", []) if str(Path(f).resolve()) != clean]
    if not folders:
        folders = [DEFAULT_SANDBOX]
    return save_permissions({"approved_folders": folders})


def get_detailed_pc_health() -> Dict[str, Any]:
    """Returns comprehensive PC hardware, storage, battery, and top process metrics if permitted."""
    perms = load_permissions()
    if not perms.get("system_metrics"):
        return {
            "permitted": False,
            "permission_required": "system_metrics",
            "message": "System health monitoring is paused until you grant PC Metrics permission.",
        }

    if psutil is None:
        return {"permitted": True, "error": "psutil unavailable"}

    vm = psutil.virtual_memory()
    per_core = psutil.cpu_percent(interval=0.12, percpu=True)
    cpu_pct = round(sum(per_core) / len(per_core), 1) if per_core else 0.0
    cpu_freq = psutil.cpu_freq()
    boot_dt = datetime.fromtimestamp(psutil.boot_time())
    uptime_secs = int((datetime.now() - boot_dt).total_seconds())

    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            disks.append({
                "mount": part.mountpoint,
                "fstype": part.fstype,
                "total_gb": round(usage.total / (1024 ** 3), 1),
                "used_gb": round(usage.used / (1024 ** 3), 1),
                "free_gb": round(usage.free / (1024 ** 3), 1),
                "percent": usage.percent,
            })
        except Exception:
            continue

    battery_info = None
    try:
        bat = psutil.sensors_battery()
        if bat:
            battery_info = {"percent": round(bat.percent, 1), "plugged": bool(bat.power_plugged)}
    except Exception:
        pass

    top_procs = []
    try:
        procs = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                mi = p.info.get("memory_info")
                mem_mb = round(mi.rss / (1024 ** 2), 1) if mi else 0
                procs.append({"pid": p.info["pid"], "name": p.info.get("name") or "unknown", "memory_mb": mem_mb})
            except Exception:
                continue
        procs.sort(key=lambda x: x["memory_mb"], reverse=True)
        top_procs = procs[:6]
    except Exception:
        pass

    return {
        "permitted": True,
        "os": f"{platform.system()} {platform.release()}",
        "hostname": platform.node(),
        "is_elevated": is_process_elevated(),
        "cpu": {
            "percent": cpu_pct,
            "per_core": [round(c, 1) for c in per_core],
            "cores_logical": os.cpu_count() or 4,
            "freq_mhz": round(cpu_freq.current) if cpu_freq else None,
        },
        "memory": {
            "used_gb": round(vm.used / (1024 ** 3), 1),
            "total_gb": round(vm.total / (1024 ** 3), 1),
            "percent": vm.percent,
        },
        "uptime_hours": round(uptime_secs / 3600, 1),
        "battery": battery_info,
        "disks": disks[:4],
        "top_processes": top_procs,
    }
