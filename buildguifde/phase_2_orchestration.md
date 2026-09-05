# Phase 2 — Orchestration Loop

## Status Gate
Before starting, confirm all four Phase 1 acceptance tests are recorded as passed in `PROGRESS.md`. This phase builds directly on top of the Phase 1 MCP server — do not add a second tool yet, even though it might feel natural to; that belongs to Phase 4.

## Goal
Add LangGraph-based reasoning: multi-step planning, retry-on-failure, and a fast-path router that skips full planning for simple requests. Still using only the one Phase 1 tool.

## Dependencies to Install
```bash
pip install langgraph langchain-core
```

## Step-by-Step Implementation

1. Create `orchestrator/state.py`:
   ```python
   from typing import TypedDict, Literal, Optional

   class AgentState(TypedDict):
       messages: list
       plan: Optional[list[str]]
       current_tool_call: Optional[dict]
       retry_count: int
       last_error: Optional[dict]
   ```

2. Create `orchestrator/router.py`:
   ```python
   from typing import Literal

   def classify_request(user_input: str) -> Literal["simple", "complex"]:
       """
       Returns "simple" when the request maps to a single obvious tool call
       with no dependent multi-step reasoning needed (e.g. "what's my CPU usage").
       Returns "complex" otherwise. Use a fast/cheap model call or a small
       rule-based classifier — do not run the full planning LLM call just to
       decide which path to take, or the router provides no latency benefit.
       """
   ```
   Document in `PROGRESS.md` which approach you chose (rule-based keyword matching vs. a cheap model call) and why.

3. Delete `orchestrator/_phase1_direct_call.py` now that the graph will replace it.

4. Create `orchestrator/graph.py` with this node structure:
   ```
   entry → router
   router --"simple"--> simple_executor → respond
   router --"complex"--> planner → tool_executor → check_result
   check_result --"success"--> respond
   check_result --"failure, retry_count < 3"--> planner (increment retry_count)
   check_result --"failure, retry_count >= 3"--> respond_with_failure
   ```
   Implementation requirements:
   - `retry_count` starts at 0 and is reset per user request, not carried across requests.
   - On the third failed attempt, `respond_with_failure` must use `last_error["message"]` (the human-readable field) to tell the user what went wrong — never surface `reason` (the machine-readable code) directly to the user.
   - `simple_executor` still goes through the same `tool_executor` code path as `complex` — do not duplicate tool-calling logic between the two branches. Only the planning step is skipped.

5. Add a debug-only failure injection to `mcp_servers/system/index.ts` for testing this phase:
   ```typescript
   // TEMPORARY - Phase 2 testing only, remove before Phase 3
   if (process.env.ATLAS_DEBUG_FAIL === "timeout") { await new Promise(r => setTimeout(r, 999999)); }
   if (process.env.ATLAS_DEBUG_FAIL === "malformed") { return { content: [{ type: "text", text: "not json {{{" }] }; }
   ```
   Remove this block before starting Phase 3 — note the removal explicitly in `PROGRESS.md` for this phase so it isn't accidentally left in.

## Common Mistakes to Avoid
- **Do not let `retry_count` persist across separate user requests.** A fresh request always starts at 0, or your third-ever request will incorrectly refuse to retry.
- **Do not put tool-calling logic separately in the simple and complex branches.** If you duplicate it, a fix to one path (e.g. a new error-handling case) silently doesn't apply to the other, and this exact kind of drift is hard to catch later.
- **Do not surface `reason` (the machine code like `"timeout"`) directly to the end user as the final message.** Always use `message`.
- **Do not forget to actually inject failures and watch the graph handle them.** A graph that has only ever seen successful tool calls has not been tested — the retry path is the part most likely to have a bug, precisely because it's the path least exercised by normal use.

## Self-Verification Checklist
- [ ] `classify_request` correctly routes an obvious single-tool query to "simple" and something clearly multi-step to "complex" — test with at least 2 examples of each
- [ ] Normal successful request produces the correct final response via the simple path
- [ ] `ATLAS_DEBUG_FAIL=timeout` causes exactly 3 retries then a clear failure message, not a hang
- [ ] `ATLAS_DEBUG_FAIL=malformed` is detected and triggers a retry rather than being passed through to the user as garbage
- [ ] Retry count in your logs never exceeds 3 for a single user request, verified by reading actual log output, not assumed
- [ ] Debug failure injection block is removed from `mcp_servers/system/index.ts` before this phase is marked complete

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Ask "what's my CPU usage" → confirm router logs show the "simple" branch was taken, and the response is correct.
2. Set `ATLAS_DEBUG_FAIL=timeout`, ask the same question → confirm exactly 3 retry attempts appear in the logs, followed by a clear, non-technical failure message to the user.
3. Set `ATLAS_DEBUG_FAIL=malformed` → confirm the graph detects the bad output and retries rather than displaying raw garbage.
4. Unset `ATLAS_DEBUG_FAIL`, confirm normal operation is restored and the debug block has been deleted from the source file (not just disabled).

## Documentation to Write
Update `PROGRESS.md` → Phase 2 section with: the router approach chosen, all four test outputs with actual retry counts observed, and explicit confirmation that the debug injection code was removed (paste the diff or state the line range deleted).

## Do Not Proceed Until
All four acceptance tests pass with real recorded output, and the temporary debug-fail code is confirmed removed from the MCP server.
