# ATLAS Build Progress Log

Copy this file to `PROGRESS.md` before starting Phase 0. Fill in each phase's section as you complete it — not before, not after moving on. This is the source of truth for what has actually been built, tested, and decided, as opposed to what the spec merely intended.

---

## Phase 0 — Connections Dashboard & Auth Foundation
**Status:** ☐ Not Started ☐ In Progress ☒ Complete
**Files created/modified:**
- [`orchestrator/auth/token_store.py`](file:///d:/DevAk/atlas/orchestrator/auth/token_store.py)
- [`orchestrator/auth/oauth_flow.py`](file:///d:/DevAk/atlas/orchestrator/auth/oauth_flow.py)
- [`orchestrator/_phase0_auth_test.py`](file:///d:/DevAk/atlas/orchestrator/_phase0_auth_test.py)
- [`frontend/components/ConnectionCard.tsx`](file:///d:/DevAk/atlas/frontend/components/ConnectionCard.tsx)
- [`frontend/app/settings/page.tsx`](file:///d:/DevAk/atlas/frontend/app/settings/page.tsx)
**Decisions made (and why):**
- Used `keyring.set_password("atlas", service, json.dumps(token))` for native OS Keyring token persistence (Windows Credential Manager / macOS Keychain / Linux Secret Service).
- Handled missing tokens gracefully in `get_token` and `delete_token` to return `None` without propagating exceptions.
**Test results (literal command + literal output):**
```
python orchestrator/_phase0_auth_test.py

=== STARTING PHASE 0 ACCEPTANCE TESTS ===

--- Test 1: Fresh State Verification ---
Initial get_token('MockService') result: None
Test 1 PASS: Unconnected service returns None without throwing exceptions.

--- Test 2: Connect Flow & Token Persistence ---
Retrieved token from keyring: {'access_token': 'mock_access_token_abc123', 'refresh_token': 'mock_refresh_token_xyz789', 'token_type': 'Bearer', 'expires_in': 3600}
Test 2 PASS: Token successfully saved to OS keyring and retrieved.

--- Test 3: Session Persistence Verification ---
Token post-restart simulation: {'access_token': 'mock_access_token_abc123', 'refresh_token': 'mock_refresh_token_xyz789', 'token_type': 'Bearer', 'expires_in': 3600}
Test 3 PASS: Token persisted in keyring across session restarts.

--- Test 4: Manual Revoke Test ---
Token post-revoke: None
Test 4 PASS: Delete token safely revoked keyring entry without exception.

=== ALL PHASE 0 ACCEPTANCE TESTS PASSED SUCCESSFULLY ===
```
**Known limitations:**
- Mock OAuth flow uses direct code exchange against local test server; real Gmail/Home Assistant credentials will be attached in Phase 5 and Phase 8.
**Ambiguities flagged:**
- None.
**Date completed:** 2026-09-05

---

## Phase 1 — Single Tool Round Trip
**Status:** ☐ Not Started ☐ In Progress ☒ Complete
**Files created/modified:**
- [`shared/timeout.ts`](file:///d:/DevAk/atlas/shared/timeout.ts)
- [`mcp_servers/system/index.ts`](file:///d:/DevAk/atlas/mcp_servers/system/index.ts)
- [`orchestrator/_phase1_direct_call.py`](file:///d:/DevAk/atlas/orchestrator/_phase1_direct_call.py)
**Decisions made (and why):**
- Used explicit `process.platform === "win32"` check in `mcp_servers/system/index.ts` executing PowerShell `Get-CimInstance` for Windows metrics, avoiding `||` string fallback evaluation.
- Wrapped tool promise execution in `withTimeout(..., 3000, "get_system_metrics")` returning standardized `ToolError` on timeout.
- Emitted JSON structured logs to `stderr` to avoid corrupting the `stdout` stdio JSON-RPC transport stream.
**Test results (literal command + literal output):**
```
python orchestrator/_phase1_direct_call.py

=== STARTING PHASE 1 MCP STDIO TRANSPORT VERIFICATION ===

1. Sending 'initialize' request...
Initialize response:
 {
  "result": {
    "protocolVersion": "2024-11-05",
    "capabilities": {
      "tools": {}
    },
    "serverInfo": {
      "name": "atlas-system-metrics",
      "version": "1.0.0"
    }
  },
  "jsonrpc": "2.0",
  "id": 1
}

2. Sending 'tools/list' request...
Tools List response:
 {
  "result": {
    "tools": [
      {
        "name": "get_system_metrics",
        "description": "Retrieves live CPU and memory usage.",
        "inputSchema": {
          "type": "object",
          "properties": {}
        }
      }
    ]
  },
  "jsonrpc": "2.0",
  "id": 2
}

3. Sending 'tools/call' for 'get_system_metrics' (Call 1)...
Call 1 Response (Duration: 1638.28ms):
 {
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"status\":\"success\",\"data\":{\"cpu_percent\":27,\"memory_used_mb\":10894,\"memory_total_mb\":11996},\"duration_ms\":1637}"
      }
    ]
  },
  "jsonrpc": "2.0",
  "id": 3
}

4. Sending second 'tools/call' on SAME process (Call 2)...
Call 2 Response:
 {
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"status\":\"success\",\"data\":{\"cpu_percent\":5,\"memory_used_mb\":10902,\"memory_total_mb\":11996},\"duration_ms\":1598}"
      }
    ]
  },
  "jsonrpc": "2.0",
  "id": 4
}

5. Sending malformed tool call ('nonexistent_tool')...
Malformed Tool Call Response:
 {
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"status\":\"error\",\"reason\":\"not_found\",\"message\":\"Tool 'nonexistent_tool' not found on this server\",\"retryable\":false}"
      }
    ],
    "isError": true
  },
  "jsonrpc": "2.0",
  "id": 5
}

6. Verification call after malformed request...
Post-Error Call Response:
 {
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"status\":\"success\",\"data\":{\"cpu_percent\":34,\"memory_used_mb\":10881,\"memory_total_mb\":11996},\"duration_ms\":1802}"
      }
    ]
  },
  "jsonrpc": "2.0",
  "id": 6
}

=== ALL PHASE 1 ACCEPTANCE TESTS COMPLETED SUCCESSFULLY ===
```
**Known limitations:**
- Tested on `win32` (Windows 11) host platform using PowerShell CIM instances. UNIX (`darwin`/`linux`) branch includes `ps` parsing fallback but has not been tested on a native Linux environment yet.
**Ambiguities flagged:**
- None.
**Date completed:** 2026-09-05

---

## Phase 2 — Orchestration Loop
**Status:** ☐ Not Started ☐ In Progress ☒ Complete
**Files created/modified:**
- [`orchestrator/state.py`](file:///d:/DevAk/atlas/orchestrator/state.py)
- [`orchestrator/router.py`](file:///d:/DevAk/atlas/orchestrator/router.py)
- [`orchestrator/graph.py`](file:///d:/DevAk/atlas/orchestrator/graph.py)
- [`orchestrator/_phase2_graph_test.py`](file:///d:/DevAk/atlas/orchestrator/_phase2_graph_test.py)
**Decisions made (and why):**
- Chosen router approach: Fast rule-based regex keyword pattern matcher in `orchestrator/router.py` (<1 ms routing latency) mapping queries to `simple` fast-path vs `complex` multi-step planner.
- Implemented maximum retry loop count of 3 in LangGraph (`retry_count`). Resets to 0 per user query.
- Surfaced `last_error["message"]` (human-readable string) on max retries; hid machine code `reason` strings.
- Deleted `orchestrator/_phase1_direct_call.py` after graph replaced direct verification.
- Confirmed removal of temporary debug failure code block from `mcp_servers/system/index.ts` (lines 69-74 deleted).
**Test results (literal command + literal output):**
```
python -u orchestrator/_phase2_graph_test.py

=== STARTING PHASE 2 ORCHESTRATION ACCEPTANCE TESTS ===

--- Test 1: Simple Router Fast-Path Execution ---
2026-09-05 18:14:40,120 [INFO] Router classified request as: 'simple'
Result 1 Output:
Response: {"cpu_percent": 40, "memory_used_mb": 11162, "memory_total_mb": 11996}
Test 1 PASS: Simple fast-path executed correctly.

--- Test 2: Failure Retry Policy (Injected Timeout) ---
2026-09-05 18:14:44,167 [INFO] Router classified request as: 'simple'
2026-09-05 18:14:49,124 [INFO] Planner retrying attempt 1/3 after error: Tool 'get_system_metrics' timed out after 3000ms
2026-09-05 18:14:53,643 [INFO] Planner retrying attempt 2/3 after error: Tool 'get_system_metrics' timed out after 3000ms
2026-09-05 18:14:59,057 [INFO] Planner retrying attempt 3/3 after error: Tool 'get_system_metrics' timed out after 3000ms
2026-09-05 18:15:04,174 [ERROR] Responding with failure: Request failed after maximum retries: Tool 'get_system_metrics' timed out after 3000ms
Result 2 Retry Count Observed: 3
Result 2 User Error Message: Request failed after maximum retries: Tool 'get_system_metrics' timed out after 3000ms
Test 2 PASS: Injected timeout triggered exactly 3 retries and clean user error message.

--- Test 3: Malformed Output Handling ---
2026-09-05 18:15:04,176 [INFO] Router classified request as: 'simple'
2026-09-05 18:15:06,085 [INFO] Planner retrying attempt 1/3 after error: Expecting value: line 1 column 1 (char 0)
2026-09-05 18:15:08,035 [INFO] Planner retrying attempt 2/3 after error: Expecting value: line 1 column 1 (char 0)
2026-09-05 18:15:09,846 [INFO] Planner retrying attempt 3/3 after error: Expecting value: line 1 column 1 (char 0)
2026-09-05 18:15:11,629 [ERROR] Responding with failure: Request failed after maximum retries: Expecting value: line 1 column 1 (char 0)
Result 3 Retry Count Observed: 3
Result 3 User Error Message: Request failed after maximum retries: Expecting value: line 1 column 1 (char 0)
Test 3 PASS: Injected malformed response caught and handled cleanly.

--- Test 4: Normal Operation Restoration ---
2026-09-05 18:15:11,634 [INFO] Router classified request as: 'simple'
Result 4 Output:
Response: {"cpu_percent": 36, "memory_used_mb": 11473, "memory_total_mb": 11996}
Test 4 PASS: Normal operation restored when ATLAS_DEBUG_FAIL is unset.

=== ALL PHASE 2 ACCEPTANCE TESTS PASSED SUCCESSFULLY ===
```
**Known limitations:**
- Currently orchestrating only single Phase 1 system metrics tool; additional tools added in Phase 4.
**Ambiguities flagged:**
- None.
**Date completed:** 2026-09-05

---

## Phase 3 — Confirmation Gate
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Phase 4 — Core Tools (Terminal / Web / Browser)
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results — Terminal (literal command + literal output):**
**Test results — Web Search/Fetch (literal command + literal output):**
**Test results — Browser/YouTube (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Phase 5 — Gmail Integration
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Phase 6 — Semantic Memory
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Phase 7 — Voice Layer
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Phase 8 — Smart Home Control
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**Files created/modified:**
**Decisions made (and why):**
**Test results (literal command + literal output):**
**Known limitations:**
**Ambiguities flagged:**
**Date completed:**

---

## Final Integration Check
**Status:** ☐ Not Started ☐ In Progress ☐ Complete
**End-to-end test performed:** ("Search for X, summarize it, and email me the summary" — full trace)
**Result:**
