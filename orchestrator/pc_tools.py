"""
ATLAS — Granular PC File & Desktop Application Control Tools
Role: Implements permission-gated search_pc_files, create_folder, delete_file,
      and open_application tools with strict path scoping, OS safety guardrails,
      and audit logging.
Depends on: orchestrator/permissions.py
"""

import fnmatch
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from orchestrator.permissions import (
    DEFAULT_SANDBOX,
    is_path_within_approved_folders,
    is_protected_os_path,
    load_permissions,
    record_audit,
)

SKIP_DIR_NAMES = {
    "node_modules", ".git", "__pycache__", ".venv", "venv",
    "$recycle.bin", "system volume information", "appdata",
}

MAX_SEARCH_VISITS = 15000

COMMON_WIN_APPS: Dict[str, List[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "file explorer": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "settings": ["ms-settings:"],
    "task manager": ["taskmgr.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "powershell": ["powershell.exe"],
    "command prompt": ["cmd.exe"],
    "cmd": ["cmd.exe"],
    "vs code": ["code.cmd", "code"],
    "vscode": ["code.cmd", "code"],
    "code": ["code.cmd", "code"],
    "chrome": ["chrome.exe", "chrome"],
    "google chrome": ["chrome.exe", "chrome"],
    "edge": ["msedge.exe", "msedge"],
    "microsoft edge": ["msedge.exe", "msedge"],
    "firefox": ["firefox.exe", "firefox"],
    "spotify": ["spotify.exe", "spotify"],
    "discord": ["discord.exe", "discord"],
    "vlc": ["vlc.exe", "vlc"],
    "word": ["winword.exe"],
    "excel": ["excel.exe"],
    "powerpoint": ["powerpnt.exe"],
    "whatsapp": ["whatsapp:"],
    "outlook": ["olk.exe", "outlook.exe"],
}


def _find_windows_app_path(exe_name: str) -> Optional[str]:
    """Looks up registered executable paths in Windows App Paths registry."""
    if platform.system() != "Windows":
        return None
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",):
                try:
                    with winreg.OpenKey(hive, sub) as key:
                        val, _ = winreg.QueryValueEx(key, None)
                        if val and Path(str(val).strip('"')).exists():
                            return str(Path(str(val).strip('"')).resolve())
                except OSError:
                    continue
    except Exception:
        pass
    return None

BLOCKED_APPS = {
    "format", "diskpart", "regedit", "reg", "bcdedit", "cipher",
    "del", "erase", "rmdir", "rd", "rm", "mkfs", "dd", "shutdown",
}


def _primary_target_folder(perms: Dict[str, Any]) -> Path:
    """Chooses the user's preferred approved root (non-sandbox first if user added Desktop/Documents)."""
    folders = perms.get("approved_folders", []) or [DEFAULT_SANDBOX]
    for f in folders:
        if str(Path(f).resolve()) != str(Path(DEFAULT_SANDBOX).resolve()):
            return Path(f).resolve()
    return Path(folders[0]).resolve()


def _resolve_relative_or_named_path(raw_path: str, perms: Dict[str, Any]) -> Path:
    """Maps explicit paths OR friendly shortcuts like 'Desktop/Reports' or 'Reports' safely."""
    clean = (raw_path or "").strip().strip('"').strip("'")
    p = Path(clean)
    if p.is_absolute():
        return p.resolve()

    # Check prefix shortcuts like "Desktop/foo", "Documents/foo", "Downloads/foo"
    parts = p.parts
    if parts and parts[0].lower() in ("desktop", "documents", "downloads"):
        candidate_base = (Path.home() / parts[0]).resolve()
        return (candidate_base.joinpath(*parts[1:])).resolve()

    return (_primary_target_folder(perms) / p).resolve()


def search_pc_files(query: str, folder_path: str = "", max_results: int = 25) -> Dict[str, Any]:
    """Recursively searches approved folders for files or directories matching query."""
    perms = load_permissions()
    if not perms.get("filesystem_read"):
        record_audit("file_search_blocked", "Blocked search_pc_files (filesystem_read off)", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "missing_permission": "filesystem_read",
            "message": "Search & Read Approved Folders permission is required.",
            "retryable": False,
        }

    q = (query or "").strip()
    if not q:
        return {"status": "error", "reason": "invalid_input", "message": "Please provide a filename or search pattern.", "retryable": False}

    roots: List[Path] = []
    if folder_path and folder_path.strip():
        target = _resolve_relative_or_named_path(folder_path, perms)
        if not is_path_within_approved_folders(str(target)):
            record_audit("file_search_blocked", f"Blocked unapproved search root: {target}", allowed=False)
            return {
                "status": "error",
                "reason": "permission_denied",
                "missing_permission": "filesystem_read",
                "message": f"Folder '{target}' is not inside your approved folders.",
                "retryable": False,
            }
        roots = [target]
    else:
        roots = [Path(f).resolve() for f in perms.get("approved_folders", []) if os.path.isdir(f)]

    if not roots:
        return {"status": "success", "data": {"query": q, "results": [], "count": 0, "searched_folders": []}}

    is_glob = any(ch in q for ch in ("*", "?", "["))
    q_lower = q.lower()
    cap = max(1, min(int(max_results or 25), 50))
    matches: List[Dict[str, Any]] = []
    visited = 0

    for root in roots:
        if is_protected_os_path(str(root)):
            continue
        for cur_root, dirs, files in os.walk(str(root)):
            # Prune noise & protected directories in-place
            dirs[:] = [
                d for d in dirs
                if d.lower() not in SKIP_DIR_NAMES and not d.startswith(".") and not is_protected_os_path(os.path.join(cur_root, d))
            ]
            for name in files + dirs:
                visited += 1
                if visited > MAX_SEARCH_VISITS:
                    break
                name_low = name.lower()
                hit = fnmatch.fnmatch(name_low, q_lower) if is_glob else (q_lower in name_low)
                if hit:
                    full = Path(cur_root) / name
                    try:
                        st = full.stat()
                        matches.append({
                            "name": name,
                            "path": str(full),
                            "folder": str(Path(cur_root)),
                            "type": "folder" if full.is_dir() else "file",
                            "size_bytes": st.st_size if full.is_file() else None,
                            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                        })
                    except Exception:
                        continue
                    if len(matches) >= cap:
                        break
            if len(matches) >= cap or visited > MAX_SEARCH_VISITS:
                break
        if len(matches) >= cap or visited > MAX_SEARCH_VISITS:
            break

    record_audit("file_search", f"Searched '{q}' across {len(roots)} folder(s) -> {len(matches)} match(es)", allowed=True)
    return {
        "status": "success",
        "data": {
            "query": q,
            "results": matches,
            "count": len(matches),
            "searched_folders": [str(r) for r in roots],
            "truncated": visited > MAX_SEARCH_VISITS,
        },
    }


def create_folder(folder_path: str) -> Dict[str, Any]:
    """Creates a folder strictly inside approved user locations."""
    perms = load_permissions()
    if not perms.get("filesystem_write"):
        record_audit("folder_create_blocked", f"Blocked create_folder '{folder_path}' (filesystem_write off)", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "missing_permission": "filesystem_write",
            "message": "Create Folders permission is required.",
            "retryable": False,
        }

    raw = (folder_path or "").strip()
    if not raw:
        return {"status": "error", "reason": "invalid_input", "message": "Folder name or path is required.", "retryable": False}

    target = _resolve_relative_or_named_path(raw, perms)
    if is_protected_os_path(str(target)) or not is_path_within_approved_folders(str(target)):
        record_audit("folder_create_blocked", f"Blocked create_folder outside approved roots: {target}", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "missing_permission": "filesystem_write",
            "message": f"Target '{target}' is outside your approved folders. Add its parent folder in PC Health & Access first.",
            "retryable": False,
        }

    try:
        already = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        record_audit("folder_created", f"Created folder {target}", allowed=True)
        return {
            "status": "success",
            "data": {
                "path": str(target),
                "name": target.name,
                "parent": str(target.parent),
                "already_existed": already,
            },
        }
    except Exception as exc:
        return {"status": "error", "reason": "fs_error", "message": str(exc), "retryable": False}


def inspect_delete_target(file_path: str) -> Dict[str, Any]:
    """
    Resolves a single file path inside approved folders BEFORE showing Confirmation Gate,
    so the human always reviews the exact absolute path and file size.
    """
    perms = load_permissions()
    raw = (file_path or "").strip().strip('"').strip("'")
    if not raw:
        return {"ok": False, "error": "Missing file path to delete."}
    if any(w in raw for w in ("*", "?")):
        return {"ok": False, "error": "Wildcard deletions are disabled for safety. Specify a single exact file."}

    target = _resolve_relative_or_named_path(raw, perms)
    # If relative filename doesn't exist directly in primary folder, search approved folders for exact filename match
    if not target.exists() and not Path(raw).is_absolute():
        matches: List[Path] = []
        for root in perms.get("approved_folders", []):
            if not os.path.isdir(root):
                continue
            for cur_root, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIR_NAMES]
                for fname in files:
                    if fname.lower() == Path(raw).name.lower():
                        matches.append((Path(cur_root) / fname).resolve())
                        if len(matches) >= 5:
                            break
        if len(matches) == 1:
            target = matches[0]
        elif len(matches) > 1:
            return {
                "ok": False,
                "error": f"Multiple files named '{raw}' found. Please specify full path: " + ", ".join(str(m) for m in matches),
            }

    if is_protected_os_path(str(target)) or not is_path_within_approved_folders(str(target)):
        return {"ok": False, "error": f"Blocked: '{target}' is outside approved folders or protected."}
    if not target.exists():
        return {"ok": False, "error": f"File not found: '{target}'."}
    if target.is_dir():
        return {"ok": False, "error": f"'{target}' is a folder. Folder deletion is blocked for safety; only single files may be deleted."}

    size_bytes = target.stat().st_size
    return {"ok": True, "resolved_path": str(target), "name": target.name, "size_bytes": size_bytes}


def _send_to_recycle_bin(target: Path) -> str:
    """Sends a file to the OS Recycle Bin / Trash safely without permanent loss; returns mode."""
    sys_name = platform.system()
    if sys_name == "Windows":
        env = os.environ.copy()
        env["ATLAS_RECYCLE_PATH"] = str(target)
        ps = (
            "Add-Type -AssemblyName Microsoft.VisualBasic; "
            "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
            "$env:ATLAS_RECYCLE_PATH, "
            "[Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs, "
            "[Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True, text=True, timeout=10)
        if res.returncode == 0 and not target.exists():
            return "recycle_bin"
        raise RuntimeError(res.stderr.strip() or "Could not move file to Recycle Bin.")

    if sys_name == "Darwin":
        trash_dir = Path.home() / ".Trash"
        dest = trash_dir / f"{target.stem}_{int(datetime.now().timestamp())}{target.suffix}"
        shutil.move(str(target), str(dest))
        return "trash"

    if shutil.which("gio"):
        res = subprocess.run(["gio", "trash", str(target)], capture_output=True, text=True, timeout=10)
        if res.returncode == 0 and not target.exists():
            return "trash"

    os.remove(str(target))
    return "removed"


def delete_file(file_path: str, permanent: bool = False) -> Dict[str, Any]:
    """Deletes a single verified file inside approved folders (moves to Recycle Bin by default, ALWAYS confirmation-gated)."""
    perms = load_permissions()
    if not perms.get("filesystem_delete"):
        record_audit("file_delete_blocked", f"Blocked delete_file '{file_path}' (filesystem_delete off)", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "missing_permission": "filesystem_delete",
            "message": "Delete Files permission is required.",
            "retryable": False,
        }

    info = inspect_delete_target(file_path)
    if not info.get("ok"):
        record_audit("file_delete_blocked", info.get("error", "Invalid delete target"), allowed=False)
        return {"status": "error", "reason": "invalid_input", "message": info.get("error", "Invalid file target."), "retryable": False}

    target = Path(info["resolved_path"])
    try:
        if permanent:
            os.remove(str(target))
            mode = "permanent"
        else:
            mode = _send_to_recycle_bin(target)
        record_audit("file_deleted", f"Deleted file ({mode}) {target} ({info['size_bytes']} bytes)", allowed=True)
        return {
            "status": "success",
            "data": {
                "deleted_path": str(target),
                "name": info["name"],
                "size_bytes": info["size_bytes"],
                "deletion_mode": mode,
                "status": "deleted",
            },
        }
    except Exception as exc:
        return {"status": "error", "reason": "fs_error", "message": str(exc), "retryable": False}


def _find_windows_shortcut(app_query: str) -> Optional[str]:
    """Searches Windows Start Menu shortcuts (.lnk) safely for installed desktop apps."""
    q = app_query.lower().strip()
    start_dirs = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for base in start_dirs:
        if not base.is_dir():
            continue
        for cur_root, _dirs, files in os.walk(str(base)):
            for f in files:
                if f.lower().endswith(".lnk") and q in f[:-4].lower():
                    return os.path.join(cur_root, f)
    return None


def resolve_application_target(app_name: str) -> Dict[str, Any]:
    """Resolves a requested application name to a safe launch target without executing arbitrary shell strings."""
    clean = (app_name or "").strip()
    if not clean:
        return {"ok": False, "error": "Application name cannot be empty."}
    if re.search(r"[;&|`$><]", clean):
        return {"ok": False, "error": "Invalid characters in application name."}

    base_token = clean.lower().strip().removesuffix(".exe")
    if base_token in BLOCKED_APPS:
        return {"ok": False, "error": f"'{clean}' is blocked under system safety policy."}

    sys_name = platform.system()
    if sys_name == "Windows":
        # 1. Known aliases
        if base_token in COMMON_WIN_APPS:
            for cand in COMMON_WIN_APPS[base_token]:
                if cand.endswith(":") or cand.startswith("ms-"):
                    return {"ok": True, "display_name": clean, "target": cand, "method": "uri"}
                found = shutil.which(cand) or _find_windows_app_path(cand if cand.lower().endswith(".exe") else f"{cand}.exe")
                if found:
                    return {"ok": True, "display_name": clean, "target": found, "method": "executable"}
                # Windows System32 built-ins like notepad/calc/explorer
                sys32_cand = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / cand
                if sys32_cand.exists():
                    return {"ok": True, "display_name": clean, "target": str(sys32_cand), "method": "executable"}

        # 2. PATH executable or Windows App Paths registry
        direct = (
            shutil.which(clean)
            or shutil.which(f"{clean}.exe")
            or _find_windows_app_path(clean if clean.lower().endswith(".exe") else f"{clean}.exe")
        )
        if direct:
            return {"ok": True, "display_name": clean, "target": direct, "method": "executable"}

        # 3. Start Menu shortcut (.lnk)
        lnk = _find_windows_shortcut(clean)
        if lnk:
            return {"ok": True, "display_name": Path(lnk).stem, "target": lnk, "method": "shortcut"}

        return {"ok": False, "error": f"Could not find installed application matching '{clean}'."}

    if sys_name == "Darwin":
        return {"ok": True, "display_name": clean, "target": clean, "method": "macos_open"}

    found = shutil.which(clean)
    if found:
        return {"ok": True, "display_name": clean, "target": found, "method": "executable"}
    return {"ok": False, "error": f"Could not find installed application matching '{clean}'."}


def open_application(app_name: str) -> Dict[str, Any]:
    """Safely opens an installed desktop application once app_launch permission & risk gate pass."""
    perms = load_permissions()
    if not perms.get("app_launch"):
        record_audit("app_launch_blocked", f"Blocked opening '{app_name}' (app_launch off)", allowed=False)
        return {
            "status": "error",
            "reason": "permission_denied",
            "missing_permission": "app_launch",
            "message": "Open Desktop Applications permission is required.",
            "retryable": False,
        }

    resolved = resolve_application_target(app_name)
    if not resolved.get("ok"):
        record_audit("app_launch_failed", resolved.get("error", "App not found"), allowed=False)
        return {"status": "error", "reason": "not_found", "message": resolved.get("error", "Application not found."), "retryable": False}

    target = resolved["target"]
    method = resolved["method"]
    try:
        if method in ("uri", "shortcut") and platform.system() == "Windows":
            os.startfile(target)  # noqa: S606 - strictly resolved Start Menu .lnk or ms- URI
        elif method == "macos_open":
            subprocess.Popen(["open", "-a", target], shell=False)
        else:
            subprocess.Popen([target], shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        record_audit("app_launched", f"Opened application '{resolved['display_name']}' ({target})", allowed=True)
        return {
            "status": "success",
            "data": {
                "app": resolved["display_name"],
                "target": target,
                "method": method,
                "status": "launched",
            },
        }
    except Exception as exc:
        return {"status": "error", "reason": "launch_failed", "message": str(exc), "retryable": False}
