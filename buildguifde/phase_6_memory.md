# Phase 6 — Semantic Memory

## Status Gate
Before starting, confirm Phase 5's five acceptance tests passed. Memory is additive to an already-working agent — do not use this phase to "also fix" anything left over from earlier phases; flag those in the relevant phase's `PROGRESS.md` section instead.

## Goal
Give the agent persistent context across sessions using local embedded vector storage, with graceful behavior on a fresh install that has no history yet.

## Dependencies to Install
```bash
pip install chromadb
```

## Step-by-Step Implementation

1. Create `mcp_servers/memory/index.ts` (or a Python-based MCP server if that's a better fit for your ChromaDB client — document which you chose and why) exposing:
   ```typescript
   store_memory(text: string, metadata: Record<string, unknown>) -> { memory_id: string }
   query_memory(text: string, top_k: number) -> { results: Array<{text: string, metadata: object, score: number}> }
   ```
2. Initialize ChromaDB in embedded/persistent local mode, pointed at a data directory inside the app's local storage path — not a temp directory that clears on restart.
3. Register in `tool_registry.json`: `store_memory` as `{"risk": "reversible"}`, `query_memory` as `{"risk": "read_only"}`.
4. Set an explicit similarity threshold for `query_memory` — results below the threshold should be excluded from the returned array entirely, not returned with a low score for the LLM to "decide" whether they're relevant. An LLM given a barely-relevant memory will often use it anyway.
5. On a fresh collection with zero stored memories, `query_memory` must return `{"results": []}` — verify this doesn't throw a ChromaDB error on an empty collection, which is a common gotcha with some vector DB clients.

## Common Mistakes to Avoid
- **Do not skip the similarity threshold and rely on the LLM to judge relevance from raw scores.** It's more reliable to filter at the tool level than to trust prompt-level judgment on numeric similarity scores.
- **Do not store the ChromaDB data in a location that gets wiped between app updates or container rebuilds if you're running any part of this in Docker.** Confirm the persistence path survives a restart before calling this phase done.
- **Do not let an empty collection query throw an exception that the orchestrator has to specially handle.** Empty results are a normal `ToolSuccess`, not an error.

## Self-Verification Checklist
- [ ] `store_memory` followed by `query_memory` with a related query returns the stored item
- [ ] Fresh install, empty collection, any query → `{"results": []}`, no exception
- [ ] An unrelated query does not return a forced/low-relevance match — threshold filtering verified with an actual borderline example
- [ ] Data persists across an app restart (not an in-memory-only ChromaDB client)

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Store a specific fact in one session (e.g., "the user's preferred code editor is VS Code"), start a new session, ask something that should surface it → confirm it's retrieved and used.
2. On a completely fresh data directory, call `query_memory` before ever calling `store_memory` → confirm empty results, no crash.
3. Store one memory, then query with a clearly unrelated topic → confirm it is NOT returned (paste the actual similarity score and your threshold value).
4. Restart the app entirely (not just the graph, the whole process) → confirm the memory from test 1 is still retrievable.

## Documentation to Write
Update `PROGRESS.md` → Phase 6 section with all four test results, the similarity threshold value you chose and how you arrived at it, and the actual filesystem path where ChromaDB persists data.

## Do Not Proceed Until
All four acceptance tests pass with real recorded output, especially test 4 — an in-memory-only setup that "worked" during a single dev session but loses data on restart is a failed test, not a deferred detail.
