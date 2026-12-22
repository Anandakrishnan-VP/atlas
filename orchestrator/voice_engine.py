"""
ATLAS — Warm Local Voice Engine (Piper TTS + Faster-Whisper STT)
Role: Lazily loads Piper and Faster-Whisper models once per backend process so
      repeated voice requests avoid cold subprocess startups and disk reloads.
      Also prunes stale generated audio files inside data/audio_cache/.
Depends on: threading, time, wave, pathlib (optional: piper, faster_whisper)
"""

import logging
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Dict

from orchestrator.config_manager import DATA_DIR

logger = logging.getLogger(__name__)

AUDIO_CACHE_DIR = DATA_DIR / "audio_cache"
PIPER_MODEL_PATH = DATA_DIR / "models" / "piper" / "en_US-lessac-low.onnx"

_tts_lock = threading.Lock()
_stt_lock = threading.Lock()
_piper_voice: Any = None
_whisper_model: Any = None


def prune_audio_cache(max_age_hours: int = 24, keep_latest: int = 30) -> int:
    """Removes old cached .wav/.webm files so data/audio_cache/ stays bounded."""
    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - (max(1, max_age_hours) * 3600)
    files = [
        p for p in AUDIO_CACHE_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in (".wav", ".webm", ".ogg", ".mp3")
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for idx, fpath in enumerate(files):
        try:
            if idx >= keep_latest or fpath.stat().st_mtime < cutoff:
                fpath.unlink(missing_ok=True)
                removed += 1
        except Exception:
            continue
    return removed


def _get_piper_voice() -> Any:
    global _piper_voice
    if _piper_voice is not None:
        return _piper_voice
    if not PIPER_MODEL_PATH.exists():
        raise FileNotFoundError("Local Piper voice model not found. Run `npm run setup` to download it.")
    from piper.voice import PiperVoice

    logger.info(f"Loading warm Piper TTS voice: {PIPER_MODEL_PATH.name}")
    _piper_voice = PiperVoice.load(str(PIPER_MODEL_PATH))
    return _piper_voice


def _get_whisper_model() -> Any:
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    from faster_whisper import WhisperModel

    logger.info("Loading warm Faster-Whisper STT model: tiny.en")
    try:
        _whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8", local_files_only=True)
    except Exception:
        _whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    return _whisper_model


def synthesize_tts(text: str) -> Dict[str, Any]:
    """Synthesizes speech using the warm Piper instance and returns its /audio/ URL."""
    clean_text = str(text or "").strip()[:600]
    if not clean_text:
        clean_text = "ATLAS is online."

    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"speech_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.wav"
    audio_path = AUDIO_CACHE_DIR / filename

    with _tts_lock:
        voice = _get_piper_voice()
        chunks = list(voice.synthesize(clean_text))
        if not chunks:
            raise RuntimeError("Piper TTS produced no audio output.")
        first = chunks[0]
        total_bytes = b"".join(chunk.audio_int16_bytes for chunk in chunks)
        with wave.open(str(audio_path), "wb") as wf:
            wf.setnchannels(first.sample_channels)
            wf.setsampwidth(first.sample_width)
            wf.setframerate(first.sample_rate)
            wf.writeframes(total_bytes)

    prune_audio_cache()
    return {"audio_url": f"/audio/{filename}", "engine": "piper-local"}


def transcribe_audio_bytes(raw_bytes: bytes, suffix: str = ".webm") -> Dict[str, Any]:
    """Transcribes raw mic audio bytes using the warm Faster-Whisper instance."""
    if not raw_bytes:
        return {"text": "", "engine": "whisper-local"}

    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_ext = suffix if suffix in (".webm", ".wav", ".ogg", ".mp3", ".m4a") else ".webm"
    tmp_path = AUDIO_CACHE_DIR / f"mic_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}{safe_ext}"
    try:
        tmp_path.write_bytes(raw_bytes)
        with _stt_lock:
            model = _get_whisper_model()
            segments, _ = model.transcribe(str(tmp_path), beam_size=1)
            transcript = " ".join(s.text.strip() for s in segments).strip()
        return {"text": transcript, "engine": "whisper-local"}
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
