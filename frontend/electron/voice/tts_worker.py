"""
ATLAS — Text-to-Speech (TTS) Background Worker
Phase: 7
Role: Local offline Piper TTS worker synthesizing incremental sentences on demand.
Depends on: piper.voice, wave
"""

import sys
import os
import json
import time
import wave
import uuid
from pathlib import Path
from piper.voice import PiperVoice

DEFAULT_MODEL = Path(__file__).resolve().parent.parent.parent.parent / "data" / "models" / "piper" / "en_US-lessac-low.onnx"
MODEL_PATH = Path(os.environ.get("ATLAS_PIPER_MODEL", str(DEFAULT_MODEL)))

sys.stderr.write(f"[TTS_WORKER]: Initializing Piper voice from '{MODEL_PATH}'...\n")
sys.stderr.flush()

voice = PiperVoice.load(str(MODEL_PATH))
sys.stderr.write("[TTS_WORKER]: Piper voice model loaded. Listening for synthesis requests.\n")
sys.stderr.flush()

OUTPUT_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data" / "audio_cache"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def synthesize_sentence(text: str, out_path: str = None) -> dict:
    start_time = time.time()
    clean_text = text.strip()
    if not clean_text:
        return {"status": "error", "message": "Text cannot be empty."}

    if not out_path:
        out_path = str(OUTPUT_DIR / f"tts_{uuid.uuid4().hex[:8]}.wav")

    # Synthesize chunks and assemble audio
    chunks = list(voice.synthesize(clean_text))
    if not chunks:
        return {"status": "error", "message": "No audio synthesized"}

    first_chunk = chunks[0]
    total_audio_bytes = b"".join(c.audio_int16_bytes for c in chunks)

    with wave.open(out_path, "wb") as wav_file:
        wav_file.setnchannels(first_chunk.sample_channels)
        wav_file.setsampwidth(first_chunk.sample_width)
        wav_file.setframerate(first_chunk.sample_rate)
        wav_file.writeframes(total_audio_bytes)

    latency_ms = int((time.time() - start_time) * 1000)

    # Calculate audio duration
    with wave.open(out_path, "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        duration_sec = round(frames / float(rate), 2)

    return {
        "status": "success",
        "audio_path": out_path,
        "text": clean_text,
        "latency_ms": latency_ms,
        "audio_duration_sec": duration_sec
    }


def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line_str = line.strip()
        if not line_str:
            continue

        try:
            req = json.loads(line_str)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        action = req.get("action")

        if action == "synthesize_sentence":
            text = req.get("text", "")
            out_file = req.get("output_path")
            result = synthesize_sentence(text, out_file)
            resp = {"id": req_id, "result": result}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        elif action == "ping":
            resp = {"id": req_id, "result": {"status": "ok", "model": str(MODEL_PATH)}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
