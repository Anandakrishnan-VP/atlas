# ATLAS — Autonomous Tool-use & Agentic Language System

> **Project Status:** In Development (Phase 0 Scaffold Initialized)  
> **Layer:** Engineering & Academic Final-Year Project Repository  
> **Maintainer:** Documentation Engineer & Development Team  

ATLAS is an extensible, safety-gated agentic AI platform designed to execute multi-step tools and workflows via the Model Context Protocol (MCP) and LangGraph stateful orchestration.

---

## 📌 Problem & Motivation

Autonomous LLM agents require flexible tool integration, predictable control flow, fast execution paths, and robust security gates. Unrestricted tool execution poses critical risks when interacting with local operating system terminals, financial APIs, or physical smart home devices. ATLAS addresses these challenges by introducing a formal confirmation gate for irreversible operations, dual-path routing for low-latency queries, and standardized MCP-based plugin architecture.

---

## 🏗 System Architecture Overview

```
                        +----------------------+
                        |   Electron / React   |
                        |       Frontend       |
                        +----------+-----------+
                                   | (IPC / stdio)
                        +----------v-----------+
                        |   LangGraph Router   |
                        +-----+----------+-----+
                              |          |
                   "simple"   |          | "complex"
                              v          v
                 +------------------+  +-------------------+
                 | Fast-Path Exec   |  | Multi-step Planner|
                 +--------+---------+  +---------+---------+
                          |                      |
                          +----------+-----------+
                                     |
                          +----------v-----------+
                          |  Confirmation Gate   |
                          | (Risk: irreversible) |
                          +----------+-----------+
                                     |
                          +----------v-----------+
                          |   MCP Tool Executor  |
                          +----------+-----------+
                                     |
               +---------------------+---------------------+
               |                     |                     |
     +---------v--------+   +--------v-------+   +---------v--------+
     | System Metrics   |   | Terminal / Web |   | Gmail / Memory   |
     | (Local MCP)      |   | (Phase 4 MCP)  |   | (Phase 5/6 MCP)  |
     +------------------+   +----------------+   +------------------+
```

---

## 🚀 Key Features & Roadmap

- [x] **Phase 0 — Auth & Scaffolding**: OS Keyring credential management & OAuth flow foundation (`PLANNED / IN PROGRESS`).
- [ ] **Phase 1 — Single Tool Transport**: MCP stdio transport validation with system metrics.
- [ ] **Phase 2 — Orchestration & Routing**: LangGraph state machine with failure retry loops and fast-path classification.
- [ ] **Phase 3 — Safety Confirmation Gate**: Non-bypassable approval layer for `irreversible` tool actions.
- [ ] **Phase 4 — Core System Tools**: Terminal command execution, web search, and headless browser control.
- [ ] **Phase 5 — Communication Subsystem**: Gmail integration for drafting and sending emails.
- [ ] **Phase 6 — Long-Term Memory**: Vector database memory indexing and retrieval.
- [ ] **Phase 7 — Voice Subsystem**: Speech-to-text (STT) and text-to-speech (TTS) interfaces.
- [ ] **Phase 8 — Smart Home Control**: Home Assistant physical device actuation.

---

## 🛠 Tech Stack

- **Orchestration**: Python 3.11+, LangGraph, LangChain Core
- **Tool Protocol**: Model Context Protocol (MCP) (`@modelcontextprotocol/sdk`) over stdio JSON-RPC
- **Credential Storage**: OS Native Keyring (`keyring` Python package)
- **Frontend / UI**: Electron, React, TypeScript
- **Target OS Support**: Windows (`win32`), macOS (`darwin`), Linux (`linux`)

---

## 📁 Repository & Documentation Structure

```
atlas/
├── buildguifde/              # Phase-by-phase implementation specs
├── docs/                     # Detailed Academic & Engineering documentation
│   ├── 01-problem-definition.md
│   ├── 02-requirements.md
│   ├── 03-system-design.md
│   ├── 04-architecture.md
│   ├── 05-dataset.md
│   ├── 06-model-design.md
│   ├── 07-experiments.md
│   ├── 08-api-design.md
│   ├── 09-testing.md
│   ├── 10-deployment.md
│   ├── 11-results.md
│   ├── 12-limitations.md
│   ├── 13-future-work.md
│   └── progress/
├── decisions/                # Architectural Decision Records (ADRs)
├── experiments/              # Benchmarks, experiment logs, evaluation runs
└── report/                   # Academic report drafts and viva presentations
```

---

## 🧪 Testing & Verification

Comprehensive acceptance test criteria are defined for each phase. All code changes must pass automated and recorded manual verification tests specified in `docs/09-testing.md` and phase specifications in `buildguifde/`.

---

## 📜 License

Academic & Open-Source Research License — Final Year Capstone Project.
