# 01 — Problem Definition & Motivation

## 1. Problem Statement

Large Language Model (LLM) agents are increasingly tasked with operating system automation, external service integration, web scraping, and physical device control. However, existing open-source agent frameworks suffer from three core design flaws:

1. **Unsafe Tool Execution**: Autonomous agents frequently attempt irreversible actions (e.g., file deletion, sending unverified emails, modifying system configurations) without hard security enforcement or human approval gates.
2. **High Latency for Simple Queries**: Uniformly executing multi-step LLM planning loops for basic queries (e.g., checking CPU temperature or reading system time) adds unnecessary latency and token expenditure.
3. **Ad-Hoc Tool Interfaces**: Custom tool implementations create fragmented error handling, inconsistent timeout behaviors, and platform-dependent bugs.

**ATLAS** resolves these challenges by building a modular, multi-phase agent system with strict risk-tier classification, non-bypassable confirmation gates, fast-path routing, and standardized Model Context Protocol (MCP) tool integration.

---

## 2. Motivation

- **Security & Human-in-the-Loop Safety**: Critical actions must require human authorization. Silently approving dangerous tool calls or attempting blocklist-based filtering introduces vulnerability vectors. An explicit allowlist combined with a state-enforced confirmation gate ensures security.
- **Engineering Rigor & Standardization**: Building tool plugins on the Model Context Protocol (MCP) using standard JSON-RPC over stdio provides clean separation between orchestrator reasoning and tool execution.
- **Academic & Industry Relevance**: Demonstrating reliable tool orchestration, structured state machines (via LangGraph), and formal failure-recovery loops represents state-of-the-art practice in modern agentic systems.

---

## 3. Project Scope

### In Scope
- OAuth credential management and OS keyring token persistence.
- LangGraph stateful orchestration with fast-path router and error retries (up to 3 attempts).
- Non-bypassable human confirmation gate for tools tagged as `irreversible`.
- MCP-based system metric tools, terminal execution tools, web search/browser control tools, Gmail integration, vector memory, voice, and Home Assistant smart home control.
- Cross-platform support for Windows, macOS, and Linux.

### Out of Scope
- Training custom LLMs from scratch (the system leverages existing model APIs).
- Direct hardware modifications outside standard Home Assistant REST/WebSocket APIs.
