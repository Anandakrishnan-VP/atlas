# ADR-008: Streaming Local Voice Pipeline with Sentence-by-Sentence TTS

## Status
Accepted

## Context
Phase 7 requires adding local, offline speech-to-text (STT) and text-to-speech (TTS) capabilities to ATLAS. Conversational voice interfaces face severe user drop-off if latency exceeds human conversational turn-taking thresholds (~500ms - 1000ms).
Two critical architectural questions arise:
1. **Engine Selection**: Cloud speech APIs (e.g., Google Cloud STT, ElevenLabs) vs local embedded inference (`whisper.cpp`/`faster-whisper` and `Piper`).
2. **Synthesis Scheduling**: Waiting for complete LLM response generation before synthesizing audio vs streaming sentence-by-sentence synthesis.

## Options Considered
1. **Option A — Cloud Voice APIs**:
   - Outsource speech-to-text and text-to-speech to remote SaaS APIs.
   - *Drawbacks*: Breaches zero-cloud local privacy guarantee; incurs external network roundtrips (~300–800ms ping jitter) and recurring API costs.
2. **Option B — Full-Response Local Synthesis**:
   - Synthesize speech only after the orchestrator graph completely completes execution.
   - *Drawbacks*: User experiences dead silence until the entire response text finishes, generating high perceived latency (>3–5s for multi-clause answers).
3. **Option C — Local Streaming Sentence-by-Sentence Pipeline**:
   - Run `faster-whisper` (`tiny.en` int8 on CPU) with rolling chunk partial transcriptions.
   - Run `piper-tts` (`en_US-lessac-low.onnx`) locally, chunking LLM token streams on sentence delimiters (`[.!?\n]+`) and dispatching audio playback immediately for the first sentence.

## Decision
Implemented **Option C (Local Streaming Sentence-by-Sentence Pipeline)**.

## Reasoning
- **Sub-100ms Time-to-First-Audio**: Incremental synthesis begins as soon as sentence 1 is complete. Benchmarked empirical time-to-first-audio is **82 ms**, while full paragraph generation takes **382 ms** (~4.6x faster start time).
- **Zero Cloud Leakage**: Voice recognition and synthesis execute 100% on localhost CPU with zero network dependencies.
- **Partial Transcript Responsiveness**: Audio chunk streaming provides immediate visual feedback in the UI (first partial observed at **556 ms**) before the user finishes speaking.
- **Pipeline Interoperability**: The voice pipeline feeds directly into the unified `orchestrator/graph.py` state machine, ensuring full confirmation gate security and tool safety parity with typed chat.

## Consequences
- Requires local storage of the Piper voice model (`data/models/piper/en_US-lessac-low.onnx`, ~63MB) and Whisper model weights (`~39MB`).
- Sentences must be cleanly segmented using standard punctuation regex to ensure grammatical intonation during playback.
