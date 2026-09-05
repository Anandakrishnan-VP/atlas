# Phase 3 — Confirmation Gate

## Status Gate
Before starting, confirm Phase 2's four acceptance tests passed and the debug-fail injection code was actually removed (check the Phase 2 `PROGRESS.md` entry says so explicitly). This phase is the most safety-critical in the entire build — every later phase's irreversible tools depend on it being airtight now, while there's still only one real tool in the system to test against.

## Goal
Build the approve/deny layer that every `irreversible`-tagged tool must pass through, with zero exceptions and zero bypass paths — including from the fast-path router added in Phase 2.

## Step-by-Step Implementation

1. Create `config/tool_registry.json`:
   ```json
   {
     "get_system_metrics": { "risk": "read_only", "timeout_ms": 3000 }
   }
   ```
   Every tool added in Phase 4 onward must get an entry here before it can be called — `tool_executor` should refuse to call any tool missing from this registry (fail closed, not open).

2. Create `orchestrator/confirmation_gate.py`:
   ```python
   from typing import TypedDict

   class GateResult(TypedDict):
       approved: bool
       requires_user_action: bool

   def check_gate(tool_name: str, args: dict, registry: dict) -> GateResult:
       """
       Look up tool_name in registry. If missing entirely, return
       {"approved": False, "requires_user_action": False} and log a
       configuration error — an unregistered tool must never silently execute.
       "read_only" or "reversible" -> {"approved": True, "requires_user_action": False}.
       "irreversible" -> {"approved": False, "requires_user_action": True},
       and emit an event for the frontend to render an ApprovalPrompt.
       """
   ```

3. Insert `check_gate` as a mandatory node in `graph.py`, positioned immediately before `tool_executor`, on **both** the simple and complex paths — this is the exact reason Phase 2 required simple and complex to share one tool-calling code path. If they had diverged, you'd need to add this gate twice and risk missing one.

4. Create `frontend/components/ApprovalPrompt.tsx`:
   ```typescript
   interface ApprovalPromptProps {
     toolName: string;
     args: Record<string, unknown>;
     onApprove: () => void;
     onDeny: () => void;
   }
   ```
   Render a human-readable description of the pending action (not raw JSON args), and two buttons. Until one is clicked, the graph execution for that request must be paused — not proceeding down either path speculatively.

5. Add one throwaway test tool purely to exercise this phase: `mcp_servers/system/index.ts` gets a second tool `_test_irreversible_action` that just logs `"would have executed"` and returns success. Register it in `tool_registry.json` with `"risk": "irreversible"`. Delete this tool and its registry entry before Phase 4 begins — note the deletion explicitly in `PROGRESS.md`.

## Common Mistakes to Avoid
- **Do not check the gate only in the "complex" branch.** The fast-path router from Phase 2 must go through the exact same gate check — if you special-cased the simple path for speed, verify explicitly that speed optimization didn't skip the safety check.
- **Do not let an unregistered tool default to "approved."** Missing from the registry must fail closed (blocked), never fail open.
- **Do not resolve the pending approval automatically after a timeout "for convenience."** An irreversible action must wait for an explicit human decision — silently auto-approving after N seconds defeats the entire purpose of this phase.
- **Do not show raw JSON args in the approval prompt.** "Run `rm -rf /tmp/cache`?" is reviewable; `{"command": "rm -rf /tmp/cache"}` requires the user to parse JSON under time pressure, which they'll learn to click through without reading.

## Self-Verification Checklist
- [ ] `read_only`/`reversible` tools execute with zero user-facing friction
- [ ] The test `irreversible` tool triggers `ApprovalPrompt` and does not execute until Approve is clicked — verified by checking the tool's log line does not appear until after the click
- [ ] Clicking Deny prevents execution entirely and returns a clean "action cancelled" message, not an error
- [ ] A tool call for something missing from `tool_registry.json` is blocked, not executed
- [ ] The gate fires identically whether the request came through the simple or complex router path — tested explicitly, not assumed from shared code
- [ ] Test tool and its registry entry are removed before this phase is marked complete

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Ask a `read_only` question → confirm it executes immediately, no prompt shown.
2. Trigger `_test_irreversible_action` via a complex multi-step request → confirm `ApprovalPrompt` appears and the tool's "would have executed" log line does not appear until Approve is clicked. Paste the timestamps proving the order.
3. Repeat step 2 but click Deny → confirm the tool never executes and the user sees a clear cancellation message.
4. Manually call a tool name not present in `tool_registry.json` → confirm it's blocked with a clear configuration-error log, not executed.
5. Force the simple-path router to select `_test_irreversible_action` (a query obviously mapping to it) → confirm the gate still fires. This specifically tests that the fast path didn't accidentally bypass the gate.

## Documentation to Write
Update `PROGRESS.md` → Phase 3 section with all five test outputs (including literal timestamps for test 2), and explicit confirmation that the test tool and registry entry were deleted.

## Do Not Proceed Until
All five acceptance tests pass with real recorded output, especially test 5 — a gate that only works on one code path is not a working gate.
