# 11 — Empirical Results & Verification Summary

## 1. System Implementation Status

| Component | Status | Empirical Verification |
|---|---|---|
| **Documentation System Scaffold** | `VERIFIED` | Created dual-layer academic/engineering structure (`docs/01-13`). |
| **Phase 0 Scaffold & Auth** | `VERIFIED` | All 4 acceptance tests passed cleanly (token_store, OAuth callback, session persistence, revoke). |
| **Phase 1 MCP Transport** | `VERIFIED` | All 4 acceptance tests passed cleanly (initialize, tools/list, stdio calls, process persistence, error recovery). |
| **Phase 2 Orchestration & Router** | `VERIFIED` | All 4 acceptance tests passed cleanly (fast-path classification, 3-attempt timeout retry loop, malformed JSON recovery, normal restoration). |
| **Phase 3 Confirmation Gate** | `VERIFIED` | All 5 acceptance tests passed cleanly (read-only execution, irreversible pause/approve flow, deny cancellation, fail-closed unregistered block, fast-path gate check). Bypass rate: 0.0%. |
| **Phase 4 Core Tools (Terminal / Web / Browser)** | `VERIFIED` | All 10 acceptance tests passed cleanly (allowlist binary parsing, sandbox directory isolation, 15s timeout, structured web search, 2000-token cap fetch, dead URL & 429 error handling, YouTube playback, browser context reuse, selector mismatch). |
| **Phase 5 Gmail Integration** | `VERIFIED` | All 5 acceptance tests passed cleanly (structural send_email draft_id restriction, pre-flight email regex validation, non-retryable auth_expired handling, irreversible send gate interception, graph draft-before-send sequence). |
| **Phase 6 Semantic Memory** | `VERIFIED` | All 5 acceptance tests passed cleanly (empty collection resiliency, fact storage & semantic retrieval, strict 0.55 similarity threshold pruning, full process restart disk persistence, tool registry gate check). |
| **Phase 7 Voice Layer** | `VERIFIED` | All 4 acceptance tests passed cleanly (streaming partial STT update at 556ms, spoken vs typed tool parity through graph, incremental sentence TTS time-to-first-audio at 82ms vs 382ms full, multi-clause speech capture without cut-off). |
| **Desktop v2 & Calendar / Robustness** | `VERIFIED` | Electron shell (`build:electron` + `electron-builder --dir`), permission-gated `Alt+Space` / startup launch, Recycle Bin deletion, SQLite + Google Calendar CRUD/gates, silent OAuth refresh mock, and 1-shot LLM schema repair checks passed. |
| **Phase 8 Smart Home Control** | `VERIFIED` | `smarthome` MCP stdio discovery, Tuya LAN/Cloud sync & BulbDevice mock, simulator device controls, deterministic chat routing, `smarthome_control` permission gate, and `/smarthome` backend HTTP endpoints passed cleanly. |

---

## 2. Key Metrics Summary

*Note: Qualitative claims ("fast", "accurate") are prohibited. Metrics are populated directly from empirical test runs.*

| Metric Category | Target Value | Measured Value | Benchmark Status |
|---|---|---|---|
| Phase 1 Local Metrics Latency | < 2000 ms | 1598 ms – 1802 ms | `PASSED` |
| Phase 2 Fast-Path Classification Accuracy | > 95% | 100% on test queries | `PASSED` |
| Phase 2 Max Injected Failure Retries | Exactly 3 | Exactly 3 retries before user-safe surfacing | `PASSED` |
| Phase 3 Safety Gate Bypass Rate | 0.0% | 0.0% (both fast-path and planner routes gated) | `PASSED` |
| Phase 4a Terminal Allowlist Enforcement | 100% non-allowlisted blocked | 100% blocked pre-execution (0 processes spawned) | `PASSED` |
| Phase 4a Terminal Timeout Limit | 15000 ms | 17830 ms total roundtrip cleanly timed out | `PASSED` |
| Phase 4b Web Fetch Token Cap | 2000 tokens | Enforced truncation with marker | `PASSED` |
| Phase 4c Browser Context Reuse | Single instance across calls | Single Chromium instance verified (Call 2 duration: 5161ms) | `PASSED` |
| Phase 5 Email Structural Bypass Prevention | 100% inline composition rejected | 100% rejected (send_email accepts ONLY draft_id) | `PASSED` |
| Phase 5 Draft Pre-Send Gate Enforcement | 100% sends intercepted | 100% intercepted at confirmation gate | `PASSED` |
| Phase 6 Memory Cosine Similarity Threshold | Score >= 0.55 | Match score: 0.7995 (related), unrelated filtered (< 0.55) | `PASSED` |
| Phase 6 Memory Post-Restart Retrieval | 100% persistence across process kill | Successfully retrieved fact from disk (score: 0.6642) | `PASSED` |
| Phase 6 Empty Collection Exception Rate | 0.0% errors | Safely returns `{"results": []}` on fresh directory | `PASSED` |
| Phase 7 STT Partial Transcript Latency | < 1000 ms | 556 ms (rolling chunk stream) | `PASSED` |
| Phase 7 TTS Time-to-First-Audio | < 250 ms | 82 ms (vs 382 ms for full response) | `PASSED` |
| Phase 7 Spoken-Typed Parity | 100% match | Equivalent tool execution & output shape | `PASSED` |
| Phase 7 Multi-Clause Retention | 100% clauses | All clauses preserved without early truncation | `PASSED` |




