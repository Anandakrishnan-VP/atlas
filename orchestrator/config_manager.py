"""
ATLAS — Configuration, Hardware Advisor & Secrets Manager
Role: Manages user preferences, hardware detection, LLM model recommendations,
      third-party API key storage (via OS Keyring), and dynamic MCP server definitions.
Depends on: psutil, urllib, orchestrator/auth/token_store.py
"""

import json
import os
import platform
import shutil
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:
    pass

try:
    import psutil
except Exception:
    psutil = None

from orchestrator.auth.token_store import get_token, save_token, delete_token
from orchestrator.auth.gmail_auth import get_stored_gmail_token, load_gmail_credentials

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CONFIG_DIR = ROOT_DIR / "config"
SETTINGS_PATH = DATA_DIR / "atlas_settings.json"
MODEL_CATALOG_PATH = CONFIG_DIR / "model_catalog.json"
MCP_CONFIG_PATH = CONFIG_DIR / "mcp_servers.json"
CUSTOM_MCP_PATH = DATA_DIR / "custom_mcp_servers.json"

KNOWN_SECRET_KEYS = [
    "GROQ_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "DESKDIVE_ROUTER_KEY",
    "CUSTOM_LLM_BASE_URL",
    "CUSTOM_LLM_API_KEY",
    "TAVILY_API_KEY",
    "BRAVE_SEARCH_API_KEY",
    "ELEVENLABS_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_ALLOWED_USER_ID",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_FROM_NUMBER",
    "USER_PHONE_NUMBER",
    "TUYA_ACCESS_ID",
    "TUYA_ACCESS_SECRET",
    "TUYA_USER_UID",
    "TUYA_REGION",
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    "assistant_name": "ATLAS",
    "user_name": "User",
    "llm_provider": "auto",
    "llm_model": "",
    "local_model": "qwen2.5:3b",
    "extra_api_provider": "groq",
    "extra_api_model": "llama-3.3-70b-versatile",
    "active_llm_mode": "local",  # "local" (Main Local LLM) or "api" (Extra Cloud API LLM)
    "ollama_base_url": os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
    "voice_output_enabled": False,
    "global_hotkey_combo": "Alt+Space",
    "deskdive_hud_enabled": True,
    "deskdive_verbose_logs": False,
    "auto_delete_fired_reminders": False,
    "daily_briefing_time": "08:30",
    "briefing_enabled": True,
    "telegram_enabled": False,
    "onboarding_completed": False,
}


def load_settings() -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    merged = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                merged.update(stored)
        except Exception:
            pass
    # Respect explicit env override if settings leave provider on default
    env_provider = os.environ.get("LLM_PROVIDER", "").strip()
    if env_provider and env_provider != "auto" and merged.get("llm_provider") == "auto":
        merged["llm_provider"] = env_provider
    env_model = os.environ.get("LLM_MODEL", "").strip()
    if env_model and not merged.get("llm_model"):
        merged["llm_model"] = env_model
    return merged


def save_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    current = load_settings()
    allowed_extra = ("custom_instructions", "location", "disabled_mcp_ids")
    for k, v in updates.items():
        if k in DEFAULT_SETTINGS or k in allowed_extra:
            current[k] = v
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def get_secret(key: str) -> Optional[str]:
    """Reads a secret from OS Keyring first, then environment variables."""
    env_val = os.environ.get(key, "").strip()
    stored = get_token(f"secret:{key}")
    if isinstance(stored, dict) and stored.get("value"):
        return str(stored["value"]).strip()
    return env_val or None


def save_secret(key: str, value: str) -> None:
    clean = value.strip()
    if not clean:
        delete_token(f"secret:{key}")
        return
    save_token(f"secret:{key}", {"value": clean})


def delete_secret(key: str) -> None:
    delete_token(f"secret:{key}")


def _mask_value(val: Optional[str]) -> str:
    if not val:
        return ""
    if len(val) <= 6:
        return "••••"
    return f"{val[:3]}••••{val[-4:]}"


def get_all_secrets_status() -> Dict[str, Dict[str, Any]]:
    status: Dict[str, Dict[str, Any]] = {}
    for key in KNOWN_SECRET_KEYS:
        val = get_secret(key)
        status[key] = {
            "configured": bool(val),
            "preview": _mask_value(val),
            "source": "keyring" if get_token(f"secret:{key}") else ("env" if os.environ.get(key) else "none"),
        }
    return status


_OLLAMA_CACHE: Dict[str, Any] = {"ts": 0.0, "url": "", "data": None}


def probe_ollama(base_url: Optional[str] = None, force_refresh: bool = False) -> Dict[str, Any]:
    import time as _time

    raw_url = (base_url or load_settings().get("ollama_base_url") or "http://localhost:11434").rstrip("/")
    # Avoid Windows IPv6 localhost resolution delay when Ollama isn't running locally
    probe_url = raw_url.replace("://localhost:", "://127.0.0.1:")
    now = _time.monotonic()
    if (
        not force_refresh
        and _OLLAMA_CACHE["data"] is not None
        and _OLLAMA_CACHE["url"] == raw_url
        and (now - float(_OLLAMA_CACHE["ts"])) < 5.0
    ):
        return dict(_OLLAMA_CACHE["data"])

    installed_bin = bool(shutil.which("ollama"))
    try:
        req = urllib.request.Request(f"{probe_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=0.8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name") for m in data.get("models", []) if m.get("name")]
            res = {
                "installed": True,
                "running": True,
                "base_url": raw_url,
                "installed_models": models,
            }
    except Exception:
        res = {
            "installed": installed_bin,
            "running": False,
            "base_url": raw_url,
            "installed_models": [],
        }
    _OLLAMA_CACHE["ts"] = now
    _OLLAMA_CACHE["url"] = raw_url
    _OLLAMA_CACHE["data"] = dict(res)
    return res


def detect_hardware_profile() -> Dict[str, Any]:
    ram_gb = 8.0
    cpu_cores = os.cpu_count() or 4
    cpu_percent = 0.0
    mem_used_mb = 0
    mem_total_mb = 8192

    if psutil is not None:
        vm = psutil.virtual_memory()
        ram_gb = round(vm.total / (1024 ** 3), 1)
        mem_total_mb = round(vm.total / (1024 ** 2))
        mem_used_mb = round(vm.used / (1024 ** 2))
        cpu_percent = psutil.cpu_percent(interval=0.1)

    ollama_info = probe_ollama()

    # Determine hardware tier & recommendation
    if ram_gb >= 20:
        tier = "workstation"
        best_local = "qwen2.5:14b"
        fallback_local = "qwen2.5:7b"
        tier_summary = f"{ram_gb} GB RAM detected — capable of running 7B–14B local LLMs smoothly."
    elif ram_gb >= 14:
        tier = "mid_laptop"
        best_local = "qwen2.5:7b"
        fallback_local = "qwen2.5:3b"
        tier_summary = f"{ram_gb} GB RAM detected — 7B local models fit well, 3B is ultra-fast."
    else:
        tier = "compact_laptop"
        best_local = "qwen2.5:3b"
        fallback_local = "llama3.2:3b"
        tier_summary = (
            f"{ram_gb} GB RAM detected — small 3B local models (qwen2.5:3b) or free-tier Groq cloud LLMs "
            "deliver the fastest experience without slowing down your laptop."
        )

    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "arch": platform.machine(),
        "cpu_cores": cpu_cores,
        "cpu_percent": cpu_percent,
        "ram_gb": ram_gb,
        "memory_used_mb": mem_used_mb,
        "memory_total_mb": mem_total_mb,
        "hardware_tier": tier,
        "tier_summary": tier_summary,
        "recommended_local_model": best_local,
        "recommended_fast_local_model": fallback_local,
        "recommended_cloud_model": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "ollama": ollama_info,
    }


def load_model_catalog() -> Dict[str, Any]:
    if MODEL_CATALOG_PATH.exists():
        return json.loads(MODEL_CATALOG_PATH.read_text(encoding="utf-8"))
    return {"local_models": [], "cloud_models": [], "third_party_apis": []}


def get_gmail_connection_status() -> Dict[str, Any]:
    has_creds = False
    try:
        load_gmail_credentials()
        has_creds = True
    except Exception:
        has_creds = False

    token = get_stored_gmail_token()
    connected = bool(isinstance(token, dict) and token.get("access_token"))
    return {
        "credentials_configured": has_creds,
        "connected": connected,
        "redirect_uri": "http://localhost:8080/oauth2callback",
    }


def resolve_active_llm(override_mode: Optional[str] = None) -> Dict[str, Any]:
    """
    Resolves both the Main Local LLM (Ollama) and Extra API LLM, returning the
    currently selected brain (supporting instant per-request switching).
    """
    settings = load_settings()
    secrets = get_all_secrets_status()
    ollama = probe_ollama(settings.get("ollama_base_url"))

    local_model = (settings.get("local_model") or "").strip() or (
        ollama["installed_models"][0] if ollama["installed_models"] else "qwen2.5:3b"
    )
    local_ready = bool(ollama["running"] and len(ollama["installed_models"]) > 0)

    extra_provider = (settings.get("extra_api_provider") or "groq").strip()
    key_defaults = {
        "groq": ("GROQ_API_KEY", "llama-3.3-70b-versatile"),
        "openai": ("OPENAI_API_KEY", "gpt-4o-mini"),
        "gemini": ("GEMINI_API_KEY", "gemini-3.5-flash-lite"),
        "anthropic": ("ANTHROPIC_API_KEY", "claude-sonnet-4-5"),
        "deepseek": ("DEEPSEEK_API_KEY", "deepseek-chat"),
        "openrouter": ("OPENROUTER_API_KEY", "meta-llama/llama-3.3-70b-instruct:free"),
        "custom": ("CUSTOM_LLM_BASE_URL", "custom-model"),
    }
    key_name, default_extra_model = key_defaults.get(extra_provider, ("GROQ_API_KEY", "llama-3.3-70b-versatile"))
    extra_model = (settings.get("extra_api_model") or "").strip() or default_extra_model
    extra_ready = bool(secrets.get(key_name, {}).get("configured", False))

    # Determine effective mode ("local" vs "api")
    chosen_mode = override_mode or settings.get("active_llm_mode", "local")
    legacy_provider = settings.get("llm_provider", "auto")
    if not override_mode and legacy_provider not in ("auto", "", None):
        if legacy_provider == "ollama":
            chosen_mode = "local"
            if settings.get("llm_model"):
                local_model = settings["llm_model"]
        else:
            chosen_mode = "api"
            extra_provider = legacy_provider
            extra_ready = bool(secrets.get(key_defaults.get(extra_provider, ("GROQ_API_KEY", ""))[0], {}).get("configured", False))
            if settings.get("llm_model"):
                extra_model = settings["llm_model"]

    if chosen_mode == "local":
        if local_ready:
            result = {"provider": "ollama", "model": local_model, "ready": True, "mode": "local"}
        elif extra_ready and not override_mode:
            result = {"provider": extra_provider, "model": extra_model, "ready": True, "mode": "api"}
        else:
            result = {"provider": "ollama", "model": local_model, "ready": False, "mode": "local"}
    elif chosen_mode == "api":
        result = {"provider": extra_provider, "model": extra_model, "ready": extra_ready, "mode": "api"}
    else:
        result = {"provider": "deterministic", "model": "Rule Fallback", "ready": False, "mode": "offline_fallback"}

    result["local_llm"] = {"provider": "ollama", "model": local_model, "ready": local_ready, "installed_models": ollama["installed_models"]}
    result["extra_api_llm"] = {"provider": extra_provider, "model": extra_model, "ready": extra_ready}
    return result


def load_mcp_servers() -> List[Dict[str, Any]]:
    builtin: List[Dict[str, Any]] = []
    if MCP_CONFIG_PATH.exists():
        try:
            data = json.loads(MCP_CONFIG_PATH.read_text(encoding="utf-8"))
            builtin = data.get("servers", [])
        except Exception:
            builtin = []

    custom: List[Dict[str, Any]] = []
    if CUSTOM_MCP_PATH.exists():
        try:
            data = json.loads(CUSTOM_MCP_PATH.read_text(encoding="utf-8"))
            custom = data.get("servers", [])
        except Exception:
            custom = []

    # Overlay toggle state if custom overrides exist
    disabled_ids = set(load_settings().get("disabled_mcp_ids", []) if isinstance(load_settings().get("disabled_mcp_ids"), list) else [])
    combined = []
    seen = set()
    for srv in builtin + custom:
        sid = srv.get("id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        item = dict(srv)
        if sid in disabled_ids:
            item["enabled"] = False
        combined.append(item)
    return combined


def save_custom_mcp_server(server_def: Dict[str, Any]) -> List[Dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    current: List[Dict[str, Any]] = []
    if CUSTOM_MCP_PATH.exists():
        try:
            current = json.loads(CUSTOM_MCP_PATH.read_text(encoding="utf-8")).get("servers", [])
        except Exception:
            current = []

    sid = str(server_def.get("id", "")).strip() or f"custom_{len(current) + 1}"
    cleaned = {
        "id": sid,
        "name": str(server_def.get("name", sid)).strip(),
        "description": str(server_def.get("description", "Custom external MCP server")).strip(),
        "transport": "stdio",
        "command": str(server_def.get("command", "")).strip(),
        "args": server_def.get("args", []) if isinstance(server_def.get("args"), list) else [],
        "env": server_def.get("env", {}) if isinstance(server_def.get("env"), dict) else {},
        "enabled": bool(server_def.get("enabled", True)),
        "builtin": False,
    }
    current = [s for s in current if s.get("id") != sid]
    current.append(cleaned)
    CUSTOM_MCP_PATH.write_text(json.dumps({"servers": current}, indent=2), encoding="utf-8")
    return load_mcp_servers()


def delete_custom_mcp_server(server_id: str) -> List[Dict[str, Any]]:
    if not CUSTOM_MCP_PATH.exists():
        return load_mcp_servers()
    try:
        current = json.loads(CUSTOM_MCP_PATH.read_text(encoding="utf-8")).get("servers", [])
        current = [s for s in current if s.get("id") != server_id]
        CUSTOM_MCP_PATH.write_text(json.dumps({"servers": current}, indent=2), encoding="utf-8")
    except Exception:
        pass
    return load_mcp_servers()


def toggle_mcp_server(server_id: str, enabled: bool) -> List[Dict[str, Any]]:
    # Update either custom file or settings override
    settings_raw: Dict[str, Any] = {}
    if SETTINGS_PATH.exists():
        try:
            settings_raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            settings_raw = {}
    disabled = set(settings_raw.get("disabled_mcp_ids", []))
    if enabled:
        disabled.discard(server_id)
    else:
        disabled.add(server_id)
    settings_raw["disabled_mcp_ids"] = sorted(disabled)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings_raw, indent=2), encoding="utf-8")
    return load_mcp_servers()
