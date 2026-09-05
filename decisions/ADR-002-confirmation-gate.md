# ADR-002: Mandatory Fail-Closed Confirmation Gate for Irreversible Tools

## Status
Accepted

## Context
Autonomous agents executing actions on local file systems, sending emails, or triggering physical devices run the risk of un-intended, destructive, or irreversible operations. Relying on LLMs to self-police or relying on string blocklists is unreliable.

## Options Considered
1. **Option A — String Blocklisting**: Filter out dangerous keywords (e.g. `rm -rf`, `DELETE`).
2. **Option B — Post-execution Undo Log**: Execute actions first and attempt rollback afterwards.
3. **Option C — Explicit Risk-Tier Classification & Non-bypassable Gate**: Classify tools as `read_only`, `reversible`, or `irreversible`. Intercept all `irreversible` actions in the LangGraph execution pipeline to require explicit UI user approval.

## Decision
Selected **Option C (Explicit Risk-Tier Classification & Non-bypassable Gate)**.

## Reasoning
- Blocklists are trivially bypassed (e.g., encoded commands, shell aliases, alternative flags).
- Many actions (sending an email, deleting a remote database record) cannot be undone post-execution.
- Inserting `check_gate` prior to `tool_executor` on **both** simple and complex orchestration paths guarantees 0% policy bypass.
- Missing tools default to blocked (`approved: False`) to enforce fail-closed security.

## Trade-offs
- **Advantages**: Airtight safety guarantee for risky actions.
- **Disadvantages**: Adds UI pause step for irreversible commands requiring human click.

## Consequences
- Every new tool added to ATLAS must be explicitly registered in `config/tool_registry.json` before execution.
