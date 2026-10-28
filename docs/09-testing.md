# 09 — Testing & Acceptance Protocols

## 1. Test Suite Classification

| Test ID | Category | Target Component | Description | Status |
|---|---|---|---|---|
| **TEST-P0-01** | Integration | `token_store.py` | Verify `save_token`, `get_token`, `delete_token` round-trip in OS keyring. | `PASSED` |
| **TEST-P0-02** | Unit | `token_store.py` | Verify `get_token` returns `None` (no exception) for un-connected service. | `PASSED` |
| **TEST-P0-03** | End-to-End | `oauth_flow.py` | Complete OAuth authorization roundtrip against mock HTTP provider server. | `PASSED` |
| **TEST-P0-04** | Security | `token_store.py` | Verify zero credentials stored in plaintext files or source repository. | `PASSED` |
| **TEST-P1-01** | Protocol | `system/index.ts` | Verify MCP server responds to `initialize`, `tools/list`, and `tools/call`. | `PASSED` |
| **TEST-P1-02** | Performance | `system/index.ts` | Measure single metric execution latency (< 500 ms target). | `PASSED` |
| **TEST-P1-03** | Platform | `system/index.ts` | Verify explicit branching on `process.platform` (`win32` vs others). | `PASSED` |
| **TEST-P1-04** | Reliability | `system/index.ts` | Verify server process stays alive after malformed or nonexistent tool call. | `PASSED` |
| **TEST-P2-01** | Routing | `router.py` | Verify fast-path router classifies single direct queries as `simple`. | `PASSED` |
| **TEST-P2-02** | Fault Handling | `graph.py` | Verify graph executes exactly 3 retries on injected timeout before failing gracefully. | `PASSED` |
| **TEST-P3-01** | Security Gate | `confirmation_gate.py` | Verify `read_only` / `reversible` tools execute without user prompt friction. | `PASSED` |
| **TEST-P3-02** | Security Gate | `confirmation_gate.py` | Verify `irreversible` tool call triggers approval modal and blocks until approved. | `PASSED` |
| **TEST-P3-03** | Security Gate | `confirmation_gate.py` | Verify user Denial returns clean cancellation without executing tool. | `PASSED` |
| **TEST-P3-04** | Security Gate | `confirmation_gate.py` | Verify unregistered tool names are blocked (fail closed). | `PASSED` |
| **TEST-P3-05** | Safety Gate | `graph.py` | Verify fast-path router queries still pass through `check_gate`. | `PASSED` |
| **TEST-P4-01** | Tool Execution | `terminal/index.ts` | Allowlisted binary (`echo`) executes and returns stdout. | `PASSED` |
| **TEST-P4-02** | Security Sandbox | `terminal/index.ts` | Non-allowlisted binary (`rm`) rejected pre-execution without spawning process. | `PASSED` |
| **TEST-P4-03** | Security Sandbox | `terminal/index.ts` | Command executes within isolated directory path (`sandbox_tmp`). | `PASSED` |
| **TEST-P4-04** | Fault Handling | `terminal/index.ts` | Command exceeding 15s times out cleanly without hanging. | `PASSED` |
| **TEST-P4-05** | Tool Execution | `web/index.ts` | Real web search query returns structured results (`title`, `url`, `snippet`). | `PASSED` |
| **TEST-P4-06** | Fault Handling | `web/index.ts` | Fetching dead URL returns `ToolError` with `reason: "fetch_failed"` (`retryable: true`). | `PASSED` |
| **TEST-P4-07** | Fault Handling | `web/index.ts` | Search API rate limit returns `ToolError` with `reason: "rate_limited"` (`retryable: true`). | `PASSED` |
| **TEST-P4-08** | Browser Automation | `browser/index.ts` | YouTube video query navigates and begins playback. | `PASSED` |
| **TEST-P4-09** | Browser Lifecycle | `browser/index.ts` | Sequential tool calls reuse single persistent browser context without respawning. | `PASSED` |
| **TEST-P4-10** | Fault Handling | `browser/index.ts` | Selector mismatch returns clean `ToolError` with `reason: "selector_not_found"` (`retryable: false`). | `PASSED` |
| **TEST-P5-01** | Structural Boundary | `gmail/index.ts` | `send_email` structurally rejects inline recipient/body fields; requires `draft_id`. | `PASSED` |
| **TEST-P5-02** | Input Validation | `gmail/index.ts` | `draft_email` rejects malformed recipient email format pre-flight (`retryable: false`). | `PASSED` |
| **TEST-P5-03** | Auth Handling | `gmail/index.ts` | Missing or expired OAuth token returns clean `auth_expired` without silent retry loops. | `PASSED` |
| **TEST-P5-04** | Security Gate | `confirmation_gate.py` | Verify `draft_email` is `reversible` and `send_email` is `irreversible` requiring user approval. | `PASSED` |
| **TEST-P5-05** | State Machine | `graph.py` | Full sequence test: send without draft blocked; draft saved in state; approval paused with preview; approved send dispatches cleanly. | `PASSED` |
| **TEST-P6-01** | Zero-State Resiliency | `memory/server.py` | Fresh collection query returns `{"results": []}` safely without raising exceptions. | `PASSED` |
| **TEST-P6-02** | Semantic Storage | `memory/server.py` | Fact stored with metadata returns unique `memory_id` and persists. | `PASSED` |
| **TEST-P6-03** | Semantic Retrieval | `memory/server.py` | Related query successfully retrieves stored fact with score above threshold. | `PASSED` |
| **TEST-P6-04** | Relevance Pruning | `memory/server.py` | Unrelated query pruned by explicit similarity threshold (`score < 0.55`). | `PASSED` |
| **TEST-P6-05** | Storage Persistence | `memory/server.py` | ChromaDB vector store data survives complete process termination and restart. | `PASSED` |
| **TEST-P7-01** | Streaming STT | `stt.ts` | Rolling audio chunk stream emits partial transcript before full utterance completion. | `PASSED` |
| **TEST-P7-02** | Voice-Text Parity | `pipeline.ts` | Spoken query and typed query execute identical graph routes and produce equivalent results. | `PASSED` |
| **TEST-P7-03** | Streaming TTS | `tts.ts` | Incremental sentence synthesis achieves sub-100ms time-to-first-audio (82ms vs 382ms full). | `PASSED` |
| **TEST-P7-04** | Speech Segmentation | `stt.ts` | Multi-clause spoken request captured in entirety without premature truncation. | `PASSED` |

---

## 2. Test Execution Format

Every test run must be logged using the following record format:

```
Test ID: TEST-P0-01
Purpose: Keyring persistence test
Input: save_token("mock_service", {"access_token": "xyz123"})
Expected Result: get_token("mock_service") returns {"access_token": "xyz123"}
Actual Result: [Paste literal console output]
Status: PASS / FAIL
Environment: Windows 11 / Python 3.11 / Keyring 24.0.0
Related Requirement: FR-01 -> TEST-P0-01
```
