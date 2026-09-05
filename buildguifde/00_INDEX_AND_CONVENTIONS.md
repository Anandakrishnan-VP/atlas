# ATLAS Build Guide — Index & Operating Protocol

You are an AI coding agent building ATLAS. This guide is split into one file per phase so you only load the context you need at each step. **Read this file fully before touching Phase 0, and re-read the relevant section before starting every subsequent phase.**

## File Map

| File | Contents |
|---|---|
| `00_INDEX_AND_CONVENTIONS.md` | This file — rules that apply to every phase, always |
| `PROGRESS_TEMPLATE.md` | Copy this to `PROGRESS.md` on day one. You update it after every phase — never skip this |
| `phase_0_connections_auth.md` | Auth/credential scaffolding |
| `phase_1_single_tool.md` | First MCP server, no orchestration |
| `phase_2_orchestration.md` | LangGraph loop, retries, router |
| `phase_3_confirmation_gate.md` | Approval layer for risky actions |
| `phase_4_core_tools.md` | Terminal, web search, browser control |
| `phase_5_gmail.md` | Email draft/send |
| `phase_6_memory.md` | Vector memory |
| `phase_7_voice.md` | STT/TTS |
| `phase_8_smart_home.md` | Physical device control |

## Operating Protocol (non-negotiable)

1. **Work on exactly one phase at a time.** Do not write code for Phase 4 while "finishing up" Phase 2. If you notice something a later phase will need, note it in `PROGRESS.md` under that phase's section — do not build it early.
2. **Read the entire phase file before writing any code.** Half-reading a spec and improvising the rest is the single most common source of mistakes in agentic builds.
3. **Never modify a Global Convention (below) once Phase 0 is complete.** If you think a convention needs to change, stop and flag it in `PROGRESS.md` instead of silently diverging — a later phase will break in a way that's hard to trace back.
4. **Run the acceptance tests yourself before declaring a phase done.** Do not mark a phase complete based on "the code looks right." Actually execute it, capture the real output, and paste that output into `PROGRESS.md`.
5. **If a spec is ambiguous, stop and write down the ambiguity in `PROGRESS.md` rather than guessing.** A wrong guess compounds silently across every later phase; a flagged ambiguity gets caught immediately.
6. **Document as you go, not at the end.** Each file you create gets a short header comment (see Documentation Protocol below) written at creation time, not retrofitted later.
7. **Do not touch files outside the current phase's stated scope.** If Phase 3 requires a one-line change to a Phase 1 file, that's fine and expected — but don't refactor unrelated code "while you're in there."

## Global Conventions (fixed from Phase 0 onward)

### Project structure
```
atlas/
├── orchestrator/
│   ├── graph.py
│   ├── router.py
│   ├── confirmation_gate.py
│   ├── state.py
│   └── auth/
│       ├── token_store.py
│       └── oauth_flow.py
├── mcp_servers/
│   ├── system/
│   ├── terminal/
│   ├── web/
│   ├── browser/
│   ├── gmail/
│   ├── smart_home/
│   └── memory/
├── frontend/
│   ├── app/
│   ├── components/
│   └── electron/
├── shared/
│   ├── schemas.ts
│   ├── timeout.ts
│   └── errors.ts
└── config/
    ├── tool_registry.json
    └── allowlist.json
```

### Standard tool error shape — every MCP tool returns this on failure, no exceptions
```typescript
interface ToolError {
  status: "error";
  reason: string;       // machine-readable: "timeout" | "rate_limited" | "auth_expired" | "invalid_input" | "not_found" | ...
  message: string;      // human-readable, safe to display to the end user
  retryable: boolean;
}
```

### Standard tool success shape
```typescript
interface ToolSuccess {
  status: "success";
  data: unknown;
  duration_ms: number;
}
```

### Timeout wrapper — implement once in `shared/timeout.ts`, import everywhere, never reimplement per-server
```typescript
export async function withTimeout<T>(promise: Promise<T>, ms: number, toolName: string): Promise<T> {
  const timeout = new Promise<never>((_, reject) =>
    setTimeout(() => reject(new Error(`Tool '${toolName}' timed out after ${ms}ms`)), ms)
  );
  return Promise.race([promise, timeout]);
}
```
Default timeouts (override per-tool in `config/tool_registry.json` if a phase file says otherwise): 3s local system tools, 10s network tools, 15s terminal/browser tools.

### Logging — every tool call, every phase, always on
```json
{"ts": "2026-01-01T00:00:00Z", "tool": "get_system_metrics", "input": {}, "status": "success", "duration_ms": 42}
```
Write this as one JSON line per call to stdout. Do not gate this behind a debug flag — it must always run, because you will need it to debug later phases.

### File header comment (add to every new file you create, in every phase)
```typescript
/**
 * ATLAS — [server/module name]
 * Phase: [N]
 * Role: [one sentence — what this file does in the overall architecture]
 * Depends on: [other files/services this talks to, or "none"]
 */
```

## Documentation Protocol

After completing each phase, before starting the next one, update `PROGRESS.md` with:
- **Files created/modified** — exact paths
- **Decisions made** — anything you chose that the spec left open, and why
- **Test results** — the literal command you ran and the literal output, not a summary of "it worked"
- **Known limitations** — anything you deliberately deferred or simplified
- **Ambiguities flagged** — anything the spec didn't clearly cover

This is not optional busywork — the next phase (possibly a different agent session) needs this to know the real state of the system, not the intended state.

## Mistake-Prevention Rules (violating any of these means stop and fix, don't proceed)

- **Never blocklist dangerous commands/strings.** Always allowlist. (Phase 4 explains why in detail — a blocklist is trivially bypassed and gives false confidence.)
- **Never spawn a new process per tool call.** MCP servers are long-lived; keep them warm.
- **Never let the LLM call an `irreversible`-tagged tool directly.** It must pass through `confirmation_gate.py` every time, with no bypass path, including from the fast-path router.
- **Never store credentials in plaintext files or commit them to source.** Use the OS keychain via the Phase 0 pattern.
- **Never mark a phase "done" without literally running its acceptance tests and recording real output.**
- **Never carry a failing test into the next phase "to fix later."** Fix it now, in the phase that owns it.

---

Start with `PROGRESS_TEMPLATE.md`, copy it to `PROGRESS.md`, then open `phase_0_connections_auth.md`.
