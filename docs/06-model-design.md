## 1. Orchestration Model & Brain Architecture

ATLAS uses a stateful agent graph built on **LangGraph**. The primary reasoning engine ("main brain") leverages a **Local LLM** (e.g., via Ollama, LM Studio, or vLLM running Llama-3 / Qwen-2.5) with optional hybrid fallback to **Groq API** for high-speed inference.

```
State (AgentState):
- messages: conversation history
- plan: generated sub-tasks
- current_tool_call: target tool & args
- retry_count: integer [0..3]
- last_error: structured ToolError
```

### LLM Provider Integration Modes:
- **Primary Target Mode (`local`)**: Local LLM runner using **Ollama on Windows** via `ChatOllama`. Primary target model: `Qwen2.5-7B-Instruct`. Secondary fallback model (if tool-call formatting proves unreliable in testing): `Llama-3.1-8B-Instruct`.
- **Active Development & Testing Mode (`groq`)**: Default active execution provider using Groq API (`ChatGroq`) to unblock immediate development and phase testing due to current host laptop hardware limitations. Local LLM configuration is maintained in codebase but execution tests run via Groq API.

---

## 2. Fast-Path Router Strategy (`router.py`)

### Objective
Reduce latency and token consumption for deterministic single-tool requests.

### Classification Rules
- `simple`: Query maps to a single tool in `tool_registry.json` without requiring multi-hop dependency or tool chaining.
- `complex`: Query requires reasoning across multiple tools, synthesis, or non-deterministic planning.

### Method Options Considered
1. **Option A — Rule-based / Keyword matching**: Zero LLM cost, latency < 1 ms, but low flexibility.
2. **Option B — Fast LLM (e.g. lightweight fast model)**: High accuracy, low latency (~100-200 ms).

*Decision and benchmark trade-offs will be documented in `decisions/ADR-004-router-classification.md` during Phase 2.*

---

## 3. Failure & Retry Policy

When `tool_executor` returns a `ToolError` with `retryable: true`:
1. `retry_count` is incremented by 1 in `AgentState`.
2. Graph routes back to `planner` with `last_error` included in the prompt context.
3. If `retry_count >= 3`, graph transitions to `respond_with_failure` node.
4. `respond_with_failure` presents `last_error["message"]` (human-readable string) to the end user. Machine-readable `reason` codes are kept strictly for internal logging.
