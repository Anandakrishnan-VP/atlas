# Phase 1 — Single Tool Round Trip

## Status Gate
Before starting, confirm Phase 0's four acceptance tests are marked passed in `PROGRESS.md`. If they aren't, stop and finish Phase 0 first — do not build MCP plumbing on top of unverified auth scaffolding.

## Goal
Prove the MCP transport (JSON-RPC over stdio) works reliably, with zero orchestration logic. This phase deliberately has no LangGraph, no retries, no confirmation gate — just: user input → LLM → one tool call → response.

## Dependencies to Install
```bash
npm install @modelcontextprotocol/sdk
```

## Step-by-Step Implementation

1. Create `shared/timeout.ts` exactly as specified in `00_INDEX_AND_CONVENTIONS.md` — this is the first phase that needs it, and every later server imports this same file. Do not write a second copy anywhere.

2. Create `mcp_servers/system/index.ts`. It exposes exactly one tool:
   ```typescript
   {
     name: "get_system_metrics",
     description: "Retrieves live CPU and memory usage.",
     inputSchema: { type: "object", properties: {} }
   }
   ```
   Implementation requirements:
   - Branch on `process.platform` explicitly (`"win32"` vs everything else) to pick the right shell command. Do **not** use `command1 || command2` — in JavaScript a non-empty string is always truthy, so the fallback branch of `||` never executes. This exact bug appeared in an earlier draft of this project — verify your branching with an `if/else` or ternary on `process.platform`, not `||`.
   - Wrap the `exec` call in `withTimeout(..., 3000, "get_system_metrics")`.
   - On any failure, return the standard `ToolError` shape from `00_INDEX_AND_CONVENTIONS.md` — never let a raw exception propagate out of the tool handler.
   - Start the server once via `StdioServerTransport` and keep the process alive — this file should have no code path that exits after handling one call.

3. Create a throwaway verification script `orchestrator/_phase1_direct_call.py` (prefixed with `_` and a note in its header that it will be deleted in Phase 2). It should:
   - Spawn the MCP server as a subprocess once.
   - Send an `initialize` request, then `tools/list`, then one `tools/call` for `get_system_metrics`.
   - Print the raw response.
   - Leave the subprocess running (don't kill it after one call) — you'll manually verify a second call works before moving on.

## Common Mistakes to Avoid
- **Do not spawn a new subprocess per tool call, even in this simple test.** Start it once in `_phase1_direct_call.py`, and send multiple sequential `tools/call` messages over the same stdio pipe to prove it stays responsive.
- **Do not skip the `initialize` handshake.** Some MCP client libraries silently work without it in testing but real hosts require it — verify it explicitly here while things are simple.
- **Do not let a malformed tool name crash the server process.** It must return a JSON-RPC error response and remain running for the next call.

## Self-Verification Checklist
- [ ] Server starts and responds to `initialize` correctly
- [ ] `tools/list` returns exactly one tool, matching the schema above
- [ ] `tools/call` for `get_system_metrics` returns real CPU/memory numbers, not a platform-mismatched error
- [ ] The platform branch was verified by reading the actual code path taken (add a temporary console.error to confirm, then remove it) — not just "it returned a number so it must be fine"
- [ ] A second `tools/call` in the same process (no respawn) also succeeds
- [ ] Calling an undefined tool name returns a clean JSON-RPC error, and the server is still alive afterward

## Acceptance Tests (run these, record output in PROGRESS.md)
1. `python orchestrator/_phase1_direct_call.py` → paste the full raw JSON-RPC response for `get_system_metrics`, including real numeric values.
2. Time the response — must be under 500ms. Record the actual duration from your logging output.
3. Kill the MCP server process externally (`kill <pid>`), then attempt another call from the same script — confirm the host either reconnects cleanly or fails with a clear error (decide which behavior you want and document it; both are acceptable at this phase, silent hanging is not).
4. Send a deliberately malformed tool call (nonexistent tool name) → paste the JSON-RPC error response, then confirm a subsequent valid call still works.

## Documentation to Write
Update `PROGRESS.md` → Phase 1 section with all four test outputs, the actual measured latency, and which platform (`win32`/`darwin`/`linux`) you tested the metrics branch on — flag if you were only able to test one platform, since that's a real limitation the next developer needs to know about.

## Do Not Proceed Until
All four acceptance tests pass with real recorded output. Delete `_phase1_direct_call.py` only after Phase 2's graph can make the same call — don't delete your only working verification path before its replacement exists.
