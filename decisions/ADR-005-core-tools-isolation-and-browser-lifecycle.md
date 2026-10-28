# ADR-005: Core Tools Isolation and Persistent Browser Lifecycle

## Status
Accepted

## Context
Phase 4 introduces system-level tools: terminal command execution, external web search/fetch, and browser automation (YouTube navigation). Each introduces distinct security and performance challenges:
1. Terminal execution could allow host filesystem access or arbitrary destructive commands.
2. Web fetching raw HTML introduces noise, scripts, and context window bloat into LLM prompts.
3. Spawning Chromium on every browser action introduces a 3–5s startup latency overhead and high memory thrashing.

## Options Considered
1. **Terminal Security**:
   - *Option A (String blocklist)*: Inspect commands for forbidden substrings (`rm`, `format`, `dd`).
   - *Option B (First-token binary allowlist + container/sandbox isolation)*: Parse command first token prior to execution, restrict to minimal binary allowlist (`config/allowlist.json`), and isolate directory execution.
2. **Browser Execution Lifecycle**:
   - *Option A (Per-call browser launch)*: Call `chromium.launch()` inside the tool handler, closing upon completion.
   - *Option B (Persistent pre-warmed context)*: Launch Chromium once upon MCP server startup, retain persistent context, and open lightweight pages per request.

## Decision
- Implemented **Option B** for Terminal Security: First-token extraction against strict allowlist (`git`, `npm`, `python3`, `python`, `ls`, `cat`, `pwd`, `echo`). Bypasses substring blocklists entirely. Fallback execution occurs within an isolated `sandbox_tmp` directory.
- Implemented **Option B** for Browser Lifecycle: Single persistent browser context initialized at server boot with `waitUntil: "commit"` navigation and custom user-agent. Reduces navigation latency from >15s to ~3.3s.

## Reasoning
- Blocklists fail against spacing, quoting, and binary scripting flags (e.g. `python3 -c "import os; ..."`). The allowlist plus directory/container sandbox provides defense-in-depth.
- A warmed persistent browser instance reuses Chromium V8 engines and network connections without process re-initialization.
- Non-retryable selector mismatch failure signals (`reason: "selector_not_found"`) prevent pointless LLM retry loops when page layout changes.

## Trade-offs
- **Advantages**: Sub-second terminal checks, sub-4s browser navigations, zero host directory contamination.
- **Disadvantages**: Pre-warmed Chromium instance consumes background memory (~100MB) while the browser MCP server is active.
