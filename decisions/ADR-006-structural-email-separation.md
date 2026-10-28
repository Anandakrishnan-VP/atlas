# ADR-006: Structural Draft-Only Email Send Boundary

## Status
Accepted

## Context
Allowing an autonomous LLM agent to send emails directly introduces irreversible real-world risk: unintentional external dispatch, hallucinated message text, or misdirected recipients. Relying solely on prompt instructions ("please ask for confirmation before sending") is insufficient because LLMs can bypass instructions or call tools in unexpected sequences.

## Options Considered
1. **Option A — Unified Tool (`send_email(to, subject, body)`) with Confirmation Gate**:
   - The tool takes all email parameters and relies exclusively on the confirmation gate to intercept execution.
   - *Risk*: A single prompt or reasoning glitch proposes sending without presenting a readable draft in the user interface beforehand.
2. **Option B — Structural Two-Stage Toolchain (`draft_email` and `send_email(draft_id)`-only)**:
   - Tool 1 (`draft_email`) creates a draft and returns `{ draft_id, ... }` (classified as `reversible`).
   - Tool 2 (`send_email`) takes *strictly and exclusively* `draft_id` (classified as `irreversible`).
   - Any attempt to supply inline `to`, `subject`, or `body` to `send_email` is structurally rejected with `invalid_input`.
   - The orchestrator validates that a draft exists in state before `send_email` can even be proposed or evaluated by the gate.

## Decision
Implemented **Option B (Structural Two-Stage Toolchain)**.

## Reasoning
- **Defense in Depth**: Even if the LLM attempts to bypass the workflow by issuing a direct send command, the function signature and server pre-flight checks make it structurally impossible to dispatch arbitrary text without first going through the drafting phase.
- **Human Inspection**: A draft preview (`to`, `subject`, `preview`) is rendered in the approval prompt, ensuring the user reviews exact real content before granting permission.
- **Fail-Closed Auth**: Revoked or expired OAuth credentials return non-retryable `auth_expired` errors, avoiding infinite retry loops against the Gmail API.

## Consequences
- The planner must execute in two distinct turns: draft creation followed by send authorization.
- Token refresh or re-authentication must be initiated explicitly through the Settings UI.
