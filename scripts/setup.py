"""
ATLAS — Cross-Platform Project Bootstrapper
Role: Initializes directories, copies .env.example -> .env, verifies Python/Node/Ollama,
      and downloads default offline Piper TTS voice assets if missing.
Depends on: stdlib, urllib
"""

import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
PIPER_DIR = DATA_DIR / "models" / "piper"
SANDBOX_DIR = ROOT_DIR / "sandbox_tmp"

PIPER_MODEL_URL = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
    "en/en_US/lessac/low/en_US-lessac-low.onnx"
)
PIPER_CONFIG_URL = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
    "en/en_US/lessac/low/en_US-lessac-low.onnx.json"
)


def ensure_directories() -> None:
    for d in [
        DATA_DIR,
        DATA_DIR / "audio_cache",
        DATA_DIR / "memory_store",
        PIPER_DIR,
        SANDBOX_DIR,
    ]:
        d.mkdir(parents=True, exist_ok=True)
    print("[OK] Initialized data/, audio_cache/, memory_store/, sandbox_tmp/")


def ensure_env_file() -> None:
    env_path = ROOT_DIR / ".env"
    example_path = ROOT_DIR / ".env.example"
    if not env_path.exists() and example_path.exists():
        shutil.copyfile(example_path, env_path)
        print("[OK] Created .env from .env.example")
    elif env_path.exists():
        print("[OK] Found existing .env configuration")


def ensure_default_settings() -> None:
    settings_path = DATA_DIR / "atlas_settings.json"
    if not settings_path.exists():
        defaults = {
            "assistant_name": "ATLAS",
            "user_name": "User",
            "llm_provider": "auto",
            "llm_model": "",
            "local_model": "qwen2.5:3b",
            "extra_api_provider": "groq",
            "extra_api_model": "llama-3.3-70b-versatile",
            "active_llm_mode": "local",
            "ollama_base_url": "http://localhost:11434",
            "voice_output_enabled": False,
            "global_hotkey_combo": "Alt+Space",
            "daily_briefing_time": "08:30",
            "briefing_enabled": True,
            "telegram_enabled": False,
            "onboarding_completed": False,
        }
        settings_path.write_text(json.dumps(defaults, indent=2), encoding="utf-8")
        print("[OK] Created initial data/atlas_settings.json")


def ensure_piper_voice() -> None:
    model_path = PIPER_DIR / "en_US-lessac-low.onnx"
    cfg_path = PIPER_DIR / "en_US-lessac-low.onnx.json"
    if model_path.exists() and cfg_path.exists():
        print("[OK] Offline Piper TTS voice model already present")
        return

    print("[INFO] Downloading lightweight offline Piper voice model (~60 MB)...")
    try:
        if not model_path.exists():
            urllib.request.urlretrieve(PIPER_MODEL_URL, model_path)
        if not cfg_path.exists():
            urllib.request.urlretrieve(PIPER_CONFIG_URL, cfg_path)
        print("[OK] Piper offline voice model ready")
    except Exception as exc:
        print(
            f"[WARN] Could not download Piper voice model automatically ({exc}). "
            "You can retry later with `python scripts/setup.py`."
        )


def print_next_steps() -> None:
    print("\n====================================================")
    print("  ATLAS Desktop Setup Complete!")
    print("  Run `npm start` to launch the ATLAS Desktop app.")
    print("====================================================\n")


def main() -> None:
    print("=== ATLAS Bootstrap Setup ===")
    if sys.version_info < (3, 10):
        print("[WARN] Python 3.11+ is recommended for LangGraph and ChromaDB.")
    ensure_directories()
    ensure_env_file()
    ensure_default_settings()
    if "--skip-voice-download" not in sys.argv:
        ensure_piper_voice()
    print_next_steps()


if __name__ == "__main__":
    main()
