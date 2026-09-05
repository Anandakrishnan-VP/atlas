# ADR-004: Local LLM Primary Orchestrator with Groq API Hybrid Fallback

## Status
Accepted

## Context
ATLAS requires a Large Language Model (LLM) backend to serve as the "main brain" for multi-step planning, instruction following, and tool selection in the LangGraph orchestrator. Cloud-only LLM dependencies introduce ongoing API costs, privacy concerns for sensitive local terminal/file operations, and potential network latency.

## Options Considered
1. **Option A — Cloud-Only APIs (OpenAI / Anthropic)**: Reliance on external proprietary cloud LLM providers.
2. **Option B — Local LLM Primary Only (e.g., Ollama / LM Studio / vLLM)**: Run 100% offline local inference on the host machine.
3. **Option C — Hybrid Strategy (Local LLM Primary + Groq API Secondary)**: Default target to local LLM (`Qwen2.5-7B-Instruct` via Ollama on Windows, with `Llama-3.1-8B-Instruct` fallback if tool formatting fails), while leveraging Groq API (`ChatGroq`) for active development and execution testing.

## Decision
Selected **Option C (Hybrid Strategy)** with the following active operational parameters:
- **Primary Local Model Target**: `Qwen2.5-7B-Instruct` running via Ollama on Windows (`ChatOllama`). Fallback model: `Llama-3.1-8B-Instruct`.
- **Active Execution & Testing Policy**: Due to current laptop hardware resource constraints, local Ollama execution is configured in codebase/environment but **testing is strictly executed via Groq API** until a hardware upgrade is performed.

## Reasoning
- **Data Privacy & Local Control**: Keeps the long-term architecture anchored on local hardware once target hardware is available.
- **Immediate Testing Unblock**: Groq API provides high-speed inference unblocking development and acceptance test recording immediately without overburdening current laptop hardware.
- **Zero Codebase Friction**: Abstraction via LangChain (`ChatOllama` / `ChatGroq`) allows switching between `LLM_PROVIDER=groq` and `LLM_PROVIDER=local` via a single environment flag.

## Trade-offs
- **Advantages**: Fully unblocks phase testing on low-spec host hardware while preserving local LLM software architecture.
- **Disadvantages**: Active testing requires Groq API key (`GROQ_API_KEY`) and active internet connection during phase validation runs.

## Consequences
- Configuration defaults `LLM_PROVIDER=groq` for active phase testing.
- Local LLM code paths (`ChatOllama` / `Qwen2.5-7B-Instruct`) will be completely configured but marked `UNTESTED_ON_HOST` until hardware transition.
