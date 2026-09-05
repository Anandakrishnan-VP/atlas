# 09 — Testing & Acceptance Protocols

## 1. Test Suite Classification

| Test ID | Category | Target Component | Description | Status |
|---|---|---|---|---|
| **TEST-P0-01** | Integration | `token_store.py` | Verify `save_token`, `get_token`, `delete_token` round-trip in OS keyring. | `PASSED` |
| **TEST-P0-02** | Unit | `token_store.py` | Verify `get_token` returns `None` (no exception) for un-connected service. | `PASSED` |
| **TEST-P0-03** | End-to-End | `oauth_flow.py` | Complete OAuth authorization roundtrip against mock HTTP provider server. | `PASSED` |
| **TEST-P0-04** | Security | `token_store.py` | Verify zero credentials stored in plaintext files or source repository. | `PASSED` |
| **TEST-P1-01** | Protocol | `system/index.ts` | Verify MCP server responds to `initialize`, `tools/list`, and `tools/call`. | `PASSED` |
| **TEST-P1-02** | Performance | `system/index.ts` | Measure single metric execution latency (< 500 ms target). | `PASSED` |
| **TEST-P1-03** | Platform | `system/index.ts` | Verify explicit branching on `process.platform` (`win32` vs others). | `PASSED` |
| **TEST-P1-04** | Reliability | `system/index.ts` | Verify server process stays alive after malformed or nonexistent tool call. | `PASSED` |
| **TEST-P2-01** | Routing | `router.py` | Verify fast-path router classifies single direct queries as `simple`. | `PASSED` |
| **TEST-P2-02** | Fault Handling | `graph.py` | Verify graph executes exactly 3 retries on injected timeout before failing gracefully. | `PASSED` |
| **TEST-P3-01** | Security Gate | `confirmation_gate.py` | Verify `read_only` / `reversible` tools execute without user prompt friction. | `PLANNED` |
| **TEST-P3-02** | Security Gate | `confirmation_gate.py` | Verify `irreversible` tool call triggers approval modal and blocks until approved. | `PLANNED` |
| **TEST-P3-03** | Security Gate | `confirmation_gate.py` | Verify user Denial returns clean cancellation without executing tool. | `PLANNED` |
| **TEST-P3-04** | Security Gate | `confirmation_gate.py` | Verify unregistered tool names are blocked (fail closed). | `PLANNED` |
| **TEST-P3-05** | Safety Gate | `graph.py` | Verify fast-path router queries still pass through `check_gate`. | `PLANNED` |

---

## 2. Test Execution Format

Every test run must be logged using the following record format:

```
Test ID: TEST-P0-01
Purpose: Keyring persistence test
Input: save_token("mock_service", {"access_token": "xyz123"})
Expected Result: get_token("mock_service") returns {"access_token": "xyz123"}
Actual Result: [Paste literal console output]
Status: PASS / FAIL
Environment: Windows 11 / Python 3.11 / Keyring 24.0.0
Related Requirement: FR-01 -> TEST-P0-01
```
