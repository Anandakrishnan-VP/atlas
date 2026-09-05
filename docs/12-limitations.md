# 12 — Known Risks & Limitations

## 1. Active Limitations Registry

| ID | Description | Impact | Evidence / Condition | Mitigation Strategy | Current Status |
|---|---|---|---|---|---|
| **LIM-01** | Subprocess stdio startup overhead | Initial tool execution incurs subprocess spawn latency (~100-300ms). | Benchmark observation | Keep MCP server subprocesses alive during session runtime; do not spawn per call. | `ACTIVE DESIGN RULE` |
| **LIM-02** | Windows vs UNIX platform shell divergence | Commands like `top` or `ps` do not exist natively on Windows. | OS API variations | Implement explicit `process.platform === "win32"` branching in all system tools. | `MITIGATED BY DESIGN` |
| **LIM-03** | OAuth token expiry during offline runtime | Long-running headless sessions may fail if refresh tokens expire. | Keyring storage limitation | Catch `auth_expired` error reason and prompt user re-authentication UI. | `PLANNED` |
| **LIM-04** | Fast-path routing misclassification risk | Complex queries wrongly classified as `simple` may fail single-tool execution. | Edge cases in rule classification | Router fallback to planner node upon initial tool execution error. | `PLANNED` |
| **LIM-05** | Host laptop GPU/RAM hardware constraints | Current host hardware cannot comfortably run Ollama local LLMs (`Qwen2.5-7B`) concurrently with Electron/LangGraph. | Local resource constraints | Route active phase testing through Groq API (`LLM_PROVIDER=groq`) while maintaining local LLM code architecture for future hardware deployment. | `ACTIVE EXECUTION POLICY` |
