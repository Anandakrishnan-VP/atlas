# ADR-001: Model Context Protocol (MCP) over stdio JSON-RPC for Tool Integration

## Status
Accepted

## Context
ATLAS requires a modular, extensible mechanism to connect the LangGraph orchestrator with external capabilities (system metrics, terminal commands, web search, browser automation, Gmail, smart home). Custom ad-hoc tool functions create tight coupling and inconsistent error shapes across languages (Python vs TypeScript).

## Options Considered
1. **Option A — Inline Python Functions**: Implement all tools as internal Python modules inside the orchestrator repository.
2. **Option B — HTTP REST APIs**: Deploy separate microservices for each tool exposed via HTTP endpoints.
3. **Option C — Model Context Protocol (MCP) via stdio JSON-RPC**: Standardized MCP transport using long-lived stdio subprocesses.

## Decision
Selected **Option C (Model Context Protocol via stdio JSON-RPC)**.

## Reasoning
- Standardizes tool schemas (`tools/list`, `tools/call`).
- Language agnostic (allows TypeScript/Node.js servers for browser automation alongside Python orchestrator).
- Process isolation: Crashes in an individual tool server do not bring down the main orchestrator graph.
- stdio avoids port conflicts and network socket setup overhead for local tools.

## Trade-offs
- **Advantages**: Standard error shapes, process isolation, standard SDK ecosystem.
- **Disadvantages**: Minor subprocess stdio IPC overhead (~5-15 ms per message exchange).

## Consequences
- All tools must return standardized `ToolSuccess` or `ToolError` shapes.
- Servers must be launched as long-lived child processes, never spawned per-call.
