# 04 — System Architecture & Data Flow

## 1. High-Level Architectural Layers

ATLAS employs a 4-layer architecture:

1. **User Interface Layer**: Electron desktop wrapper hosting a React UI. Provides settings dashboards (`ConnectionCard`) and security approval modals (`ApprovalPrompt`).
2. **Orchestration & Control Layer**: Python backend powered by LangGraph. Handles query routing, multi-step planning, state transitions, retry policies, and risk checking.
3. **Safety & Policy Layer**: `confirmation_gate.py` and `config/tool_registry.json`. Guarantees non-bypassable policy evaluation before tool execution.
4. **Tool Execution Layer**: Decoupled Model Context Protocol (MCP) servers communicating over JSON-RPC stdio pipes.

---

## 2. Orchestration Graph Architecture

```mermaid
flowchart TD
    A[User Request] --> B[router.py: classify_request]
    B -- "simple" --> C[simple_executor]
    B -- "complex" --> D[planner]
    D --> E[check_gate]
    C --> E
    E -- "Approved (read_only / reversible)" --> F[tool_executor]
    E -- "Requires Approval (irreversible)" --> G[ApprovalPrompt UI]
    G -- "Approved by User" --> F
    G -- "Denied by User" --> H[respond_with_cancellation]
    E -- "Unregistered Tool" --> I[block_execution_and_log]
    
    F --> J{check_result}
    J -- "success" --> K[respond]
    J -- "failure & retry_count < 3" --> D
    J -- "failure & retry_count >= 3" --> L[respond_with_failure]
```

---

## 3. Data Flow Sequence: Irreversible Action Execution

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as Electron UI
    participant Graph as LangGraph Orchestrator
    participant Gate as Confirmation Gate
    participant MCP as MCP Tool Server

    User->>UI: Input: "Send email to team@company.com"
    UI->>Graph: Submit prompt
    Graph->>Graph: router classifies as "complex"
    Graph->>Graph: planner selects send_email tool
    Graph->>Gate: check_gate("send_email", args, registry)
    Gate-->>Graph: GateResult(approved=False, requires_user_action=True)
    Graph-->>UI: Emit approval_required event with formatted args
    UI->>User: Display ApprovalPrompt modal
    User->>UI: Click "Approve"
    UI->>Graph: Resume execution with signal: approved
    Graph->>MCP: stdio JSON-RPC call tool: send_email
    MCP-->>Graph: ToolSuccess response
    Graph-->>UI: Respond with completion status
```
