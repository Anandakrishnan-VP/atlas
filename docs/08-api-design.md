# 08 — API & Interface Specifications

## 1. Overview

ATLAS uses two primary API layers:
1. **MCP (Model Context Protocol) Tools API**: Transport over stdio via JSON-RPC.
2. **IPC API (Electron UI <-> Python Orchestrator)**: Inter-process messaging for authorization and user interaction.

---

## 2. Model Context Protocol (MCP) Interface

All MCP servers run as long-lived subprocesses communicating over `stdio`.

### 2.1 Initialization Request
```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {
    "protocolVersion": "2024-11-05",
    "capabilities": {},
    "clientInfo": { "name": "atlas-orchestrator", "version": "1.0.0" }
  }
}
```

### 2.2 List Tools Endpoint (`tools/list`)
```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/list",
  "params": {}
}
```
**Response Format**:
```json
{
  "jsonrpc": "2.0",
  "id": 2,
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
  }
}
```

### 2.3 Call Tool Endpoint (`tools/call`)
```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "get_system_metrics",
    "arguments": {}
  }
}
```

**Standard Success Response Shape (`ToolSuccess`)**:
```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "status": "success",
    "data": {
      "cpu_percent": 14.2,
      "memory_used_mb": 4096,
      "memory_total_mb": 16384
    },
    "duration_ms": 42
  }
}
```

**Standard Error Response Shape (`ToolError`)**:
```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "status": "error",
    "reason": "timeout",
    "message": "Tool 'get_system_metrics' timed out after 3000ms",
    "retryable": true
  }
}
```

---

## 3. Keyring Credential Store API (`orchestrator/auth/token_store.py`)

### `save_token`
- **Method Signature**: `save_token(service: str, token: dict) -> None`
- **Purpose**: Serializes `token` as JSON string and persists via `keyring.set_password("atlas", service, json_str)`.

### `get_token`
- **Method Signature**: `get_token(service: str) -> dict | None`
- **Purpose**: Fetches password from keyring and parses JSON string. Returns `None` if missing or on error.

### `delete_token`
- **Method Signature**: `delete_token(service: str) -> None`
- **Purpose**: Deletes entry from OS keyring. Must not throw exception if token is missing.
