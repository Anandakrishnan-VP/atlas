# Phase 7 — Voice Layer

## Status Gate
Before starting, confirm Phase 6's four acceptance tests passed. This phase must be built on top of an already-working text-based agent — do not attempt to debug agent logic and voice I/O simultaneously. If a voice request produces a wrong result, first reproduce the identical request as typed text; if the text version also fails, the bug belongs to an earlier phase, not this one.

## Goal
Add local, offline speech-to-text and text-to-speech with streaming, to minimize perceived latency.

## Dependencies to Install
```bash
# whisper.cpp - follow the project's build instructions for your platform
# Piper - download a voice model appropriate for your target language/accent
```

## Step-by-Step Implementation

1. Create `frontend/electron/voice/stt.ts`:
   - Wraps whisper.cpp, ideally via its streaming API if available for your build, or in short rolling audio chunks if not.
   - Emits partial transcript updates to the renderer process as they become available — do not wait for the user to finish speaking before showing anything.
   - Emits a final, confirmed transcript when the user stops speaking (silence detection or a push-to-talk release, your choice — document which).

2. Create `frontend/electron/voice/tts.ts`:
   - Wraps Piper.
   - Accepts text incrementally (sentence-by-sentence from the LLM's streaming output) and begins synthesizing/playing the first sentence as soon as it's complete, rather than waiting for the entire response.

3. Wire both into the existing chat pipeline as an alternative input/output mode — the underlying `graph.py` call is unchanged; only the input capture and output delivery mechanism differs from the text UI.

## Common Mistakes to Avoid
- **Do not wait for the full LLM response before starting TTS playback.** This defeats the entire latency benefit of this phase — chunk by completed sentence instead.
- **Do not treat a voice-triggered tool failure as a voice-layer bug by default.** Reproduce with typed text first to isolate whether the fault is in STT accuracy or in the underlying agent logic from earlier phases.
- **Do not skip testing with background noise or a non-trivial accent/phrasing if your target users will have either.** A demo tested only in a silent room with clear, simple phrasing will not represent real usage.

## Self-Verification Checklist
- [ ] Partial transcript visibly updates in the UI while the user is still speaking
- [ ] TTS playback begins before the full response text has finished generating — verified by timing, not by feel
- [ ] A spoken request and its identical typed equivalent produce the same tool-call behavior
- [ ] Silence/end-of-speech detection reliably triggers final transcript submission without requiring an awkward pause

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Speak a simple request → confirm partial transcript text appears in the UI before you finish speaking. Record how many seconds into speaking the first partial update appeared.
2. Compare a spoken request against the identical typed request → confirm both trigger the same tool call and produce equivalent final answers.
3. Time from end-of-LLM-generation-start to first audible TTS output — confirm it's noticeably less than time-to-full-response-completion (paste both numbers).
4. Test with at least one longer, multi-clause spoken request → confirm the full utterance is captured correctly before submission, not cut off early.

## Documentation to Write
Update `PROGRESS.md` → Phase 7 section with all four test results including actual timing numbers, and which silence-detection or push-to-talk approach you implemented.

## Do Not Proceed Until
All four acceptance tests pass with real recorded output.
