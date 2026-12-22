"""
ATLAS — DeskDive Desktop Vision & Automation Manager
Role: Manages detection, verified installation, doctor diagnostics, runtime TOML
      generation, and lifecycle control for the open-source Rust DeskDive engine
      (https://github.com/lymvista/DeskDive, MIT OR Apache-2.0).
Depends on: hashlib, json, os, platform, shutil, subprocess, tarfile, urllib, zipfile
"""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from orchestrator.config_manager import DATA_DIR, get_secret, load_settings, probe_ollama
from orchestrator.permissions import load_permissions, record_audit

BIN_DIR = DATA_DIR / "bin"
RUNTIME_TOML_PATH = DATA_DIR / "deskdive.runtime.toml"
HUD_RUNTIME_TOML_PATH = DATA_DIR / "deskdive.hud.runtime.toml"
LOG_PATH = DATA_DIR / "deskdive.log"
MAX_LOG_LINES = 400
DESKDIVE_VERSION = "v0.4.2"
RELEASE_BASE = f"https://github.com/lymvista/DeskDive/releases/download/{DESKDIVE_VERSION}"

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROC: Optional[subprocess.Popen] = None
_OUTPUT_LINES: deque = deque(maxlen=25)
_LAST_ERROR: str = ""
_NO_WINDOW_FLAGS: int = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _platform_asset() -> Tuple[str, str]:
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    is_arm = arch in ("arm64", "aarch64")
    if sys_name == "windows":
        return ("deskdive-x86_64-pc-windows-msvc.zip", "deskdive.exe")
    if sys_name == "darwin":
        asset = "deskdive-aarch64-apple-darwin.tar.gz" if is_arm else "deskdive-x86_64-apple-darwin.tar.gz"
        return (asset, "deskdive")
    asset = "deskdive-aarch64-unknown-linux-gnu.tar.gz" if is_arm else "deskdive-x86_64-unknown-linux-gnu.tar.gz"
    return (asset, "deskdive")


def find_deskdive_binary() -> Optional[str]:
    _, exe_name = _platform_asset()
    candidates: List[Path] = [BIN_DIR / exe_name]
    if platform.system().lower() == "windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "DeskDive" / "bin" / "deskdive.exe")
    else:
        candidates.append(Path.home() / ".local" / "bin" / "deskdive")
        candidates.append(Path.home() / ".cargo" / "bin" / "deskdive")

    for p in candidates:
        if p.exists() and p.is_file():
            return str(p.resolve())

    on_path = shutil.which("deskdive")
    return on_path


def _verify_sha256(file_path: Path, asset_name: str) -> None:
    req = urllib.request.Request(f"{RELEASE_BASE}/SHA256SUMS", headers={"User-Agent": "ATLAS-DeskDive-Installer"})
    with urllib.request.urlopen(req, timeout=15) as r:
        sums_text = r.read().decode("utf-8", errors="replace")

    expected = None
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1].lstrip("*") == asset_name:
            expected = parts[0].lower()
            break
    if not expected:
        raise RuntimeError(f"Could not find SHA-256 entry for {asset_name} in SHA256SUMS.")

    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    actual = h.hexdigest().lower()
    if actual != expected:
        raise RuntimeError(f"SHA-256 mismatch for {asset_name}: expected {expected}, got {actual}")


def install_deskdive_binary() -> Dict[str, Any]:
    """Downloads the official DeskDive release binary cleanly into data/bin/ with SHA-256 verification."""
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    asset_name, exe_name = _platform_asset()
    dest_bin = BIN_DIR / exe_name
    tmp_archive = BIN_DIR / asset_name

    try:
        req = urllib.request.Request(f"{RELEASE_BASE}/{asset_name}", headers={"User-Agent": "ATLAS-DeskDive-Installer"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_archive, "wb") as out:
            shutil.copyfileobj(resp, out)

        _verify_sha256(tmp_archive, asset_name)

        if asset_name.endswith(".zip"):
            with zipfile.ZipFile(tmp_archive, "r") as zf:
                for member in zf.namelist():
                    if Path(member).name.lower() == exe_name.lower():
                        with zf.open(member) as src, open(dest_bin, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        break
        else:
            with tarfile.open(tmp_archive, "r:gz") as tf:
                for member in tf.getmembers():
                    if member.isfile() and Path(member.name).name == exe_name:
                        src = tf.extractfile(member)
                        if src:
                            with src, open(dest_bin, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                        break

        if not dest_bin.exists():
            return {"ok": False, "error": f"Executable '{exe_name}' missing inside downloaded archive."}

        if platform.system().lower() != "windows":
            os.chmod(dest_bin, 0o755)

        record_audit("deskdive_installed", f"Installed DeskDive {DESKDIVE_VERSION} to {dest_bin}", allowed=True)
        doc = run_deskdive_doctor()
        return {"ok": True, "binary_path": str(dest_bin.resolve()), "version": DESKDIVE_VERSION, "doctor": doc}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        tmp_archive.unlink(missing_ok=True)


def build_deskdive_env() -> Dict[str, str]:
    env = os.environ.copy()
    for key in (
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "GROQ_API_KEY",
        "DESKDIVE_ROUTER_KEY",
        "CUSTOM_LLM_API_KEY",
    ):
        val = get_secret(key)
        if val and not env.get(key):
            env[key] = val
    return env


def _build_deskdive_runtime_config(
    interactive_voice: bool = False,
) -> Tuple[str, str, str]:
    """Builds runtime TOML config plus `(speech_mode, chosen_brain)` for DeskDive."""
    settings = load_settings()
    mode = settings.get("active_llm_mode", "local")
    extra_p = (settings.get("extra_api_provider") or "").lower()
    extra_m = (settings.get("extra_api_model") or "").strip()
    local_m = (settings.get("local_model") or "qwen2.5:3b").strip()
    ollama_url = (settings.get("ollama_base_url") or "http://127.0.0.1:11434").rstrip("/")

    lines: List[str] = ["# Auto-generated by ATLAS from user settings & OS Keyring"]
    profiles: List[str] = []
    chosen_brain = "disabled"
    speech_mode = "disabled"

    has_deepseek = bool(get_secret("DEEPSEEK_API_KEY"))
    has_groq = bool(get_secret("GROQ_API_KEY"))
    has_openai = bool(get_secret("OPENAI_API_KEY"))
    has_anthropic = bool(get_secret("ANTHROPIC_API_KEY"))
    has_gemini = bool(get_secret("GEMINI_API_KEY"))
    has_openrouter = bool(get_secret("OPENROUTER_API_KEY"))
    ollama_info = probe_ollama(ollama_url)

    if interactive_voice and has_gemini:
        chosen_brain = "live"
        speech_mode = "passthrough"
    elif mode == "api":
        if extra_p == "groq" and has_groq:
            chosen_brain = "groq"
        elif extra_p == "deepseek" and has_deepseek:
            chosen_brain = "deepseek"
        elif extra_p == "openai" and has_openai:
            chosen_brain = "openai"
        elif extra_p == "anthropic" and has_anthropic:
            chosen_brain = "anthropic"
        elif extra_p == "openrouter" and has_openrouter:
            chosen_brain = "openrouter"
        elif extra_p == "gemini" and has_gemini:
            chosen_brain = "live"

    if chosen_brain == "disabled":
        if has_deepseek:
            chosen_brain = "deepseek"
        elif has_openai:
            chosen_brain = "openai"
        elif has_anthropic:
            chosen_brain = "anthropic"
        elif has_openrouter:
            chosen_brain = "openrouter"
        elif has_gemini:
            chosen_brain = "live"
            speech_mode = "passthrough" if interactive_voice else "disabled"
        elif has_groq:
            chosen_brain = "groq"
        elif ollama_info.get("running"):
            chosen_brain = "ollama_local"

    # Configure Whisper-compatible live mic STT when Gemini Live isn't active.
    stt_candidates = [
        ("groq", has_groq, "speech_groq", "whisper-large-v3-turbo", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
        ("openai", has_openai, "speech_openai", "gpt-4o-mini-transcribe", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    ]
    if mode == "api" and extra_p == "openai":
        stt_candidates.reverse()
    if interactive_voice and speech_mode == "disabled":
        for _, avail, prof_name, stt_model, stt_endpoint, stt_env in stt_candidates:
            if avail:
                speech_mode = prof_name
                profiles.append(
                    f'[profiles.{prof_name}]\nadapter = "openai-transcribe"\nmodel = "{stt_model}"\nendpoint = "{stt_endpoint}"\napi_key_env = "{stt_env}"\n'
                )
                break

    if has_groq:
        is_groq_vlm = any(k in extra_m.lower() for k in ("qwen3.8", "llama-4", "vision", "vl"))
        m = extra_m if (extra_p == "groq" and extra_m and is_groq_vlm) else "qwen/qwen3.8-27b"
        profiles.append(
            f'[profiles.groq]\nadapter = "openai-compat"\nmodel = "{m}"\nendpoint = "https://api.groq.com/openai/v1"\napi_key_env = "GROQ_API_KEY"\n'
        )
    if has_deepseek:
        m = extra_m if (extra_p == "deepseek" and extra_m) else "deepseek-chat"
        profiles.append(
            f'[profiles.deepseek]\nadapter = "deepseek-chat"\nmodel = "{m}"\nthinking = false\napi_key_env = "DEEPSEEK_API_KEY"\n'
        )
    if has_openai:
        m = extra_m if (extra_p == "openai" and extra_m) else "gpt-4o-mini"
        profiles.append(
            f'[profiles.openai]\nadapter = "openai-compat"\nmodel = "{m}"\napi_key_env = "OPENAI_API_KEY"\n'
        )
    if has_anthropic:
        m = extra_m if (extra_p == "anthropic" and extra_m) else "claude-sonnet-4-5"
        profiles.append(
            f'[profiles.anthropic]\nadapter = "anthropic"\nmodel = "{m}"\napi_key_env = "ANTHROPIC_API_KEY"\n'
        )
    if has_openrouter:
        m = extra_m if (extra_p == "openrouter" and extra_m) else "google/gemini-2.5-flash"
        profiles.append(
            f'[profiles.openrouter]\nadapter = "openai-compat"\nmodel = "{m}"\nendpoint = "https://openrouter.ai/api/v1"\napi_key_env = "OPENROUTER_API_KEY"\n'
        )
    chosen_motor = "direct"
    if has_gemini:
        live_lines = [
            '[profiles.live]',
            'adapter = "gemini-live"',
            'model = "gemini-4-live"',
            'api_key_env = "GEMINI_API_KEY"',
        ]
        if chosen_brain == "live":
            chosen_motor = "grounder"
            profiles.append(
                '[profiles.grounder]\nadapter = "openai-grounding"\nmodel = "gemini-3.1-flash-lite"\n'
                'endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"\n'
                'api_key_env = "GEMINI_API_KEY"\nthinking = true\n'
            )
        profiles.append("\n".join(live_lines) + "\n")
    lines.append(f'[routing]\nspeech = "{speech_mode}"\nbrain = "{chosen_brain}"\nmotor = "{chosen_motor}"\nverify = "os"\n')
    lines.extend(profiles)
    return "\n".join(lines), speech_mode, chosen_brain


def write_deskdive_runtime_toml(interactive_voice: bool = False) -> Path:
    """Writes data/deskdive.runtime.toml matching ATLAS's active configured AI model/keys."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    toml_text, _, _ = _build_deskdive_runtime_config(interactive_voice=interactive_voice)
    RUNTIME_TOML_PATH.write_text(toml_text, encoding="utf-8")
    return RUNTIME_TOML_PATH


def run_deskdive_doctor() -> Dict[str, Any]:
    bin_path = find_deskdive_binary()
    if not bin_path:
        return {"ok": False, "installed": False, "error": "DeskDive binary is not installed yet."}
    try:
        toml_path = write_deskdive_runtime_toml(interactive_voice=False)
        run_kw: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 15,
            "env": build_deskdive_env(),
        }
        if _NO_WINDOW_FLAGS:
            run_kw["creationflags"] = _NO_WINDOW_FLAGS
        proc = subprocess.run([bin_path, "--config", str(toml_path), "doctor", "--json"], **run_kw)
        raw = (proc.stdout or "").strip()
        parsed = json.loads(raw) if raw.startswith("{") or raw.startswith("[") else {"raw": raw}
        return {"ok": proc.returncode == 0, "installed": True, "binary_path": bin_path, "report": parsed}
    except Exception as exc:
        return {"ok": False, "installed": True, "binary_path": bin_path, "error": str(exc)}


def _format_deskdive_error(raw: str) -> str:
    cleaned = raw.strip()
    lower = cleaned.lower()
    if "runtime.lock" in lower or "another acting deskdive" in lower:
        return (
            "Another DeskDive process holds runtime.lock. Stop the other session (or restart ATLAS) and try again."
        )
    if "paused after three" in lower or "unsuccessful verifications" in lower:
        return (
            "DeskDive paused itself after three unsuccessful verifications. Click Resume Voice or relaunch the HUD to continue."
        )
    if "confirmation expired" in lower or "action was cancelled" in lower:
        return (
            "DeskDive confirmation expired and the action was cancelled. Watch for the Confirm action prompt on risky actions."
        )
    if "429" in lower or "rate_limit_exceeded" in lower:
        return (
            "Rate limit reached (HTTP 429). Wait ~15s before retrying, or switch providers in AI Models."
        )
    if "rejected desktop tool call" in lower or "invalid model response" in lower:
        detail = cleaned
        for marker in ("Rejected desktop tool call", "Invalid model response"):
            idx = cleaned.find(marker)
            if idx != -1:
                detail = cleaned[idx:].strip()
                break
        if len(detail) > 220:
            detail = detail[:217] + "..."
        return f"Live HUD rejected a tool call: {detail}"
    return cleaned


def _append_deskdive_log(line: str) -> None:
    """Appends one timestamped line to data/deskdive.log while keeping file size bounded."""
    clean = str(line or "").strip()
    if not clean:
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%H:%M:%S")
        entry = f"[{ts}] {clean}\n"
        with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
            f.write(entry)
        # Periodically trim to MAX_LOG_LINES so disk usage stays tiny
        if LOG_PATH.stat().st_size > 128 * 1024:
            lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            LOG_PATH.write_text("\n".join(lines[-MAX_LOG_LINES:]) + "\n", encoding="utf-8")
    except Exception:
        pass


def get_deskdive_logs(limit_lines: int = 120, history_limit: int = 20) -> Dict[str, Any]:
    """Returns persistent DeskDive log lines plus recent structured history from `deskdive history --json`."""
    cap_lines = max(10, min(int(limit_lines or 120), MAX_LOG_LINES))
    cap_hist = max(1, min(int(history_limit or 20), 50))
    log_lines: List[str] = []
    if LOG_PATH.exists():
        try:
            all_lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            log_lines = all_lines[-cap_lines:]
        except Exception:
            log_lines = []
    elif _OUTPUT_LINES:
        with _ACTIVE_LOCK:
            log_lines = list(_OUTPUT_LINES)[-cap_lines:]

    history_rows: List[Dict[str, Any]] = []
    bin_path = find_deskdive_binary()
    if bin_path:
        try:
            run_kw: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "capture_output": True,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "timeout": 5,
            }
            if _NO_WINDOW_FLAGS:
                run_kw["creationflags"] = _NO_WINDOW_FLAGS
            proc = subprocess.run([bin_path, "history", "--json"], **run_kw)
            raw = (proc.stdout or "").strip()
            if proc.returncode == 0 and raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    history_rows = parsed[-cap_hist:]
                    history_rows.reverse()
        except Exception:
            history_rows = []

    settings = load_settings()
    with _ACTIVE_LOCK:
        last_err = _LAST_ERROR
    return {
        "ok": True,
        "active": is_deskdive_active(),
        "last_error": last_err,
        "verbose_mode": bool(settings.get("deskdive_verbose_logs", False)),
        "log_path": str(LOG_PATH),
        "log_lines": log_lines,
        "history": history_rows,
        "version": DESKDIVE_VERSION,
    }


def clear_deskdive_logs() -> Dict[str, Any]:
    global _LAST_ERROR
    with _ACTIVE_LOCK:
        _LAST_ERROR = ""
        _OUTPUT_LINES.clear()
    try:
        if LOG_PATH.exists():
            LOG_PATH.write_text("", encoding="utf-8")
    except Exception:
        pass
    return {"ok": True}


def _drain_deskdive_output(proc: subprocess.Popen) -> None:
    global _LAST_ERROR
    stream = proc.stdout
    if stream is None:
        return
    try:
        for line in stream:
            clean = line.strip()
            if not clean:
                continue
            with _ACTIVE_LOCK:
                _OUTPUT_LINES.append(clean)
                _append_deskdive_log(clean)
                lower = clean.lower()
                if any(
                    k in lower
                    for k in (
                        "model transport failed",
                        "rate_limit_exceeded",
                        "http 429",
                        "http 503",
                        "voice input stopped",
                        "audio capture failed",
                        "audio unavailable",
                        "rejected desktop tool call",
                        "invalid model response",
                        "paused after three",
                        "unsuccessful verifications",
                        "confirmation expired",
                        "action was cancelled",
                        "runtime.lock",
                        "another acting deskdive",
                        "error:",
                    )
                ):
                    _LAST_ERROR = _format_deskdive_error(clean)
    except Exception:
        pass


def is_deskdive_active() -> bool:
    """Returns True while a standalone DeskDive task or Live HUD process is alive."""
    return _ACTIVE_PROC is not None and _ACTIVE_PROC.poll() is None


def _release_deskdive_mcp_lock() -> None:
    """Stops ATLAS's warm `deskdive mcp` subprocess so DeskDive v0.4.0's single-writer runtime.lock is free."""
    try:
        from orchestrator.mcp_hub import get_mcp_hub
        get_mcp_hub().stop_client("deskdive")
    except Exception:
        pass


def get_deskdive_status() -> Dict[str, Any]:
    bin_path = find_deskdive_binary()
    perms = load_permissions()
    settings = load_settings()
    asset_name, _ = _platform_asset()
    active = is_deskdive_active()
    with _ACTIVE_LOCK:
        last_err = _LAST_ERROR
        recent = list(_OUTPUT_LINES)[-5:]
    return {
        "installed": bool(bin_path),
        "binary_path": bin_path,
        "permitted": bool(perms.get("desktop_vision_control")),
        "hud_enabled": bool(settings.get("deskdive_hud_enabled", True)),
        "active": active,
        "last_error": last_err,
        "recent_output": recent,
        "version": DESKDIVE_VERSION,
        "asset": asset_name,
    }


def stop_active_deskdive() -> Dict[str, Any]:
    global _ACTIVE_PROC, _LAST_ERROR
    proc = _ACTIVE_PROC
    if proc is not None and proc.poll() is None:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        _ACTIVE_PROC = None
        with _ACTIVE_LOCK:
            _LAST_ERROR = ""
            _OUTPUT_LINES.clear()
            _append_deskdive_log("--- Session stopped by user ---")
        record_audit("deskdive_stopped", "Stopped active DeskDive automation session.", allowed=True)
        return {"ok": True, "stopped": True}
    _ACTIVE_PROC = None
    return {"ok": True, "stopped": False}


def run_deskdive_task(prompt: str, text_only: bool = True, headless: Optional[bool] = None, timeout_sec: int = 120) -> Dict[str, Any]:
    """Executes an autonomous DeskDive session for the requested desktop goal."""
    global _ACTIVE_PROC
    perms = load_permissions()
    if not perms.get("desktop_vision_control"):
        return {
            "status": "error",
            "reason": "permission_denied",
            "message": "Desktop Screen Control (DeskDive) permission is disabled. Enable it in Settings or PC Health & Access.",
            "retryable": False,
        }
    bin_path = find_deskdive_binary()
    if not bin_path:
        return {
            "status": "error",
            "reason": "not_installed",
            "message": "DeskDive binary is not installed. Click 'Install DeskDive' in Accounts & Tools.",
            "retryable": False,
        }

    settings = load_settings()
    use_headless = (not bool(settings.get("deskdive_hud_enabled", True))) if headless is None else headless
    _release_deskdive_mcp_lock()
    toml_path = write_deskdive_runtime_toml(interactive_voice=not text_only)
    cmd = [bin_path, "--config", str(toml_path), "run"]
    if text_only:
        cmd.append("--text-only")
    if use_headless:
        cmd.append("--headless")
    if prompt.strip():
        cmd.extend(["--prompt", prompt.strip()])

    record_audit("deskdive_task", f"Launched DeskDive task: {prompt[:80]}", allowed=True)
    task_kw: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": build_deskdive_env(),
    }
    if _NO_WINDOW_FLAGS:
        task_kw["creationflags"] = _NO_WINDOW_FLAGS
    proc = subprocess.Popen(cmd, **task_kw)
    _ACTIVE_PROC = proc
    try:
        out, err = proc.communicate(timeout=timeout_sec)
        output_text = (out or "").strip() or (err or "").strip()
        if proc.returncode != 0:
            return {
                "status": "error",
                "reason": "deskdive_failed",
                "message": _format_deskdive_error(output_text[-800:]) or f"DeskDive exited with code {proc.returncode}",
                "retryable": True,
            }
        return {
            "status": "success",
            "data": {
                "goal": prompt,
                "output": output_text or "DeskDive completed the desktop task.",
                "engine": "deskdive",
                "hud_enabled": not use_headless,
            },
        }
    except subprocess.TimeoutExpired:
        stop_active_deskdive()
        return {"status": "error", "reason": "timeout", "message": "DeskDive task exceeded time limit and was stopped cleanly.", "retryable": False}
    finally:
        if _ACTIVE_PROC is proc:
            _ACTIVE_PROC = None


def send_deskdive_command(prompt: str) -> Dict[str, Any]:
    """Sends a typed command cleanly into the silent background DeskDive HUD session."""
    global _LAST_ERROR
    text = (prompt or "").strip()
    if not text:
        return {"ok": False, "error": "Enter a command to send to DeskDive."}
    proc = _ACTIVE_PROC
    if proc is None or proc.poll() is not None or proc.stdin is None:
        return {"ok": False, "error": "No active DeskDive HUD session. Click Launch Live HUD Session first."}
    try:
        with _ACTIVE_LOCK:
            _LAST_ERROR = ""
            _append_deskdive_log(f">>> {text}")
        proc.stdin.write(text + "\n")
        proc.stdin.flush()
        record_audit("deskdive_command", f"Sent HUD command: {text[:80]}", allowed=True)
        return {"ok": True, "sent": text}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def launch_deskdive_interactive() -> Dict[str, Any]:
    """Starts DeskDive's native interactive voice + screen HUD pill silently without popping up a terminal window."""
    global _ACTIVE_PROC, _LAST_ERROR
    perms = load_permissions()
    if not perms.get("desktop_vision_control"):
        return {"ok": False, "error": "Enable Desktop Screen Control permission first."}
    bin_path = find_deskdive_binary()
    if not bin_path:
        return {"ok": False, "error": "DeskDive binary is not installed yet."}
    if _ACTIVE_PROC is not None and _ACTIVE_PROC.poll() is None:
        return {"ok": True, "already_running": True}

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    toml_text, speech_mode, chosen_brain = _build_deskdive_runtime_config(
        interactive_voice=True,
    )
    HUD_RUNTIME_TOML_PATH.write_text(toml_text, encoding="utf-8")

    with _ACTIVE_LOCK:
        _LAST_ERROR = ""
        _OUTPUT_LINES.clear()

    # Keep stdin open via PIPE + CREATE_NO_WINDOW so DeskDive stays alive with only its floating HUD pill (no terminal window).
    settings = load_settings()
    verbose_logs = bool(settings.get("deskdive_verbose_logs", False))
    cmd = [bin_path, "--config", str(HUD_RUNTIME_TOML_PATH), "run"]
    if verbose_logs:
        cmd.append("--dev")
    hud_env = build_deskdive_env()
    hud_env.setdefault("RUST_LOG", "deskdive=debug" if verbose_logs else "deskdive=warn")
    with _ACTIVE_LOCK:
        _append_deskdive_log(f"--- Launching DeskDive {DESKDIVE_VERSION} HUD (brain={chosen_brain}, speech={speech_mode}, dev={verbose_logs}) ---")
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "env": hud_env,
    }
    if _NO_WINDOW_FLAGS:
        popen_kwargs["creationflags"] = _NO_WINDOW_FLAGS

    _release_deskdive_mcp_lock()
    _ACTIVE_PROC = subprocess.Popen(cmd, **popen_kwargs)
    threading.Thread(target=_drain_deskdive_output, args=(_ACTIVE_PROC,), daemon=True).start()
    time.sleep(0.5)
    if _ACTIVE_PROC.poll() is not None:
        exit_code = _ACTIVE_PROC.returncode
        with _ACTIVE_LOCK:
            err_msg = _LAST_ERROR or (" ".join(list(_OUTPUT_LINES)[-3:]).strip()) or f"DeskDive HUD exited immediately (code {exit_code})."
            _LAST_ERROR = err_msg
        _ACTIVE_PROC = None
        record_audit("deskdive_interactive_failed", err_msg[:180], allowed=False)
        return {"ok": False, "error": err_msg}
    record_audit("deskdive_interactive", f"Launched interactive DeskDive HUD (speech={speech_mode}, brain={chosen_brain}).", allowed=True)
    return {
        "ok": True,
        "pid": _ACTIVE_PROC.pid,
        "hud_active": True,
        "voice_enabled": speech_mode != "disabled",
        "speech_profile": speech_mode,
        "brain": chosen_brain,
        "rate_limit_risk": chosen_brain == "groq",
    }
