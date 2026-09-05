# 02 — Requirements Specification

## 1. Functional Requirements

| ID | Title | Description | Status | Test Mapping |
|---|---|---|---|---|
| **FR-01** | Secure Token Persistence | System must persist service tokens in OS native keyring (`keyring`) and never store credentials in plaintext. | `PLANNED` | `TEST-P0-01` |
| **FR-02** | OAuth Flow Scaffolding | System must initiate OAuth flows via local HTTP server callback, auto-shutdown on completion, and store resulting token dict. | `PLANNED` | `TEST-P0-02` |
| **FR-03** | MCP Transport Protocol | All tools must communicate with the orchestrator using Model Context Protocol (MCP) JSON-RPC over stdio. | `PLANNED` | `TEST-P1-01` |
| **FR-04** | Fast-Path Classification | Queries requiring single direct tool calls must be classified as `simple` and bypass multi-step planning loops. | `PLANNED` | `TEST-P2-01` |
| **FR-05** | Failure Retry Loop | Tool execution failures must trigger automatic graph retries up to a maximum of 3 attempts before returning a user-safe error. | `PLANNED` | `TEST-P2-02` |
| **FR-06** | Mandatory Confirmation Gate | Any tool tagged as `irreversible` in `tool_registry.json` must pause graph execution and await explicit user approval. | `PLANNED` | `TEST-P3-02` |
| **FR-07** | Fail-Closed Registry | Tools missing from `config/tool_registry.json` must be blocked from execution by default. | `PLANNED` | `TEST-P3-04` |
| **FR-08** | Fast-Path Gate Enforcement | Fast-path (`simple`) tool calls must pass through the confirmation gate prior to execution without exception. | `PLANNED` | `TEST-P3-05` |
| **FR-09** | Cross-Platform System Metrics | System metric tool must execute platform-specific commands based on explicit `process.platform` checks (`win32` vs others). | `PLANNED` | `TEST-P1-03` |
| **FR-10** | Hybrid LLM Provider Support | Orchestrator must support execution via Local LLM primary endpoint (`Ollama`/`vLLM`) and optional secondary Groq API provider (`groq-sdk`). | `PLANNED` | `TEST-P2-03` |

---

## 2. Non-Functional Requirements

| ID | Title | Metric / Requirement | Status | Test Mapping |
|---|---|---|---|---|
| **NFR-01** | Local Metrics Latency | `get_system_metrics` single tool execution duration must complete within **500 ms**. | `PLANNED` | `TEST-P1-02` |
| **NFR-02** | Local Tool Timeout | Local system tools must enforce a **3-second** timeout via `withTimeout`. | `PLANNED` | `TEST-P1-04` |
| **NFR-03** | Network Tool Timeout | Network tools must enforce a default **10-second** timeout. | `PLANNED` | `TEST-P4-01` |
| **NFR-04** | Terminal/Browser Timeout | High-latency terminal and browser tools must enforce a default **15-second** timeout. | `PLANNED` | `TEST-P4-02` |
| **NFR-05** | Zero Plaintext Credentials | 100% of persisted credentials must be stored in OS keyring; 0 tokens stored in source or unencrypted disk files. | `PLANNED` | `TEST-P0-04` |
| **NFR-06** | Standardized Error Schema | 100% of tool failures must return `ToolError` `{ status: "error", reason: string, message: string, retryable: boolean }`. | `PLANNED` | `TEST-P1-05` |
| **NFR-07** | Always-On Structured Logging | Every tool invocation must emit one JSON log line to stdout with `ts`, `tool`, `input`, `status`, and `duration_ms`. | `PLANNED` | `TEST-P1-06` |
