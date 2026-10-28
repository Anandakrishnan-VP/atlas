"""
ATLAS — Speech-to-Text (STT) Background Worker
Phase: 7
Role: Local offline Whisper STT worker with rolling chunk partial transcriptions and silence detection.
Depends on: faster_whisper, wave
"""

import sys
import os
import json
import time
import wave
from pathlib import Path
from faster_whisper import WhisperModel

MODEL_SIZE = os.environ.get("ATLAS_WHISPER_MODEL", "tiny.en")
sys.stderr.write(f"[STT_WORKER]: Initializing faster-whisper model '{MODEL_SIZE}' on CPU (int8)...\n")
sys.stderr.flush()

model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")
sys.stderr.write("[STT_WORKER]: Model ready. Listening for commands on stdin.\n")
sys.stderr.flush()


def transcribe_audio_file(file_path: str) -> dict:
    start_time = time.time()
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"Audio file not found: {file_path}"}

    segments, info = model.transcribe(
        file_path,
        beam_size=1,
        language="en",
        condition_on_previous_text=False
    )
    transcript = " ".join(s.text.strip() for s in segments).strip()
    duration_ms = int((time.time() - start_time) * 1000)

    return {
        "status": "success",
        "transcript": transcript,
        "duration_ms": duration_ms,
        "language": info.language,
        "language_probability": info.language_probability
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

        if action == "transcribe_chunk":
            # Transcribe rolling audio chunk for partial transcript
            chunk_file = req.get("file_path")
            result = transcribe_audio_file(chunk_file)
            result["is_partial"] = True
            resp = {"id": req_id, "result": result}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        elif action == "transcribe_final":
            # Transcribe full recorded audio for final committed transcript
            audio_file = req.get("file_path")
            result = transcribe_audio_file(audio_file)
            result["is_partial"] = False
            resp = {"id": req_id, "result": result}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        elif action == "ping":
            resp = {"id": req_id, "result": {"status": "ok", "model": MODEL_SIZE}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
