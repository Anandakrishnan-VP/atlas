# Phase 4 — Core Tools (Terminal / Web / Browser)

## Status Gate
Before starting, confirm all five Phase 3 acceptance tests passed, including test 5 (gate fires on both router paths). Do not begin this phase if the gate has only been tested on one path — fix that in Phase 3 first.

This phase has three sub-parts. Complete and fully test 4a before starting 4b, and 4b before 4c — do not build all three in parallel, since a subtle mistake in 4a's allowlist pattern is exactly the kind of thing you want caught before you copy the same pattern elsewhere.

---

## 4a. Terminal Execution

### Step-by-Step Implementation
1. Create `config/allowlist.json`:
   ```json
   { "commands": ["git", "npm", "python3", "ls", "cat", "pwd", "echo"] }
   ```
   Start minimal. Add to this list deliberately as real needs arise — do not pre-populate it broadly "to be safe for later."

2. Create `mcp_servers/terminal/sandbox.dockerfile` — a minimal container image with no host filesystem mount, no network access beyond what's explicitly needed, and a non-root user.

3. Create `mcp_servers/terminal/index.ts` exposing `execute_terminal_command`:
   - Parse the incoming command string, extract the first token (the binary name), and reject if it's not in `allowlist.json`. Do this **before** touching Docker at all.
   - Execute the approved command inside the sandbox container from step 2.
   - Wrap in `withTimeout(..., 15000, "execute_terminal_command")`.
   - Register in `tool_registry.json` as `{"risk": "irreversible", "timeout_ms": 15000}`.

### Common Mistakes to Avoid
- **Do not write a blocklist of "dangerous" substrings as a second line of defense "just in case."** This project previously included exactly that pattern (`command.includes("rm -rf")`) and it does not work — it's trivially bypassed by spacing, quoting, chaining, or invoking the same effect through an allowlisted binary's scripting capability (e.g. `python3 -c "import os; os.system('rm -rf /')"`). The allowlist plus sandbox isolation is the actual defense; a blocklist on top adds a false sense of security without adding real protection.
- **Do not allowlist a scripting-capable binary (`python3`, `node`, `bash`) without recognizing it can execute arbitrary code through that binary itself.** If you need `python3` on the allowlist, the sandbox isolation (no host mount, no network) is doing the real safety work, not the allowlist — document this explicitly in `PROGRESS.md`.
- **Do not mount the host filesystem into the sandbox container "temporarily for testing."** Test with sandbox-internal files only.

### Acceptance Tests (record in PROGRESS.md)
1. Allowlisted command (`ls`) → succeeds, returns real output.
2. Non-allowlisted command (`rm`) → rejected before Docker is even invoked; confirm via logs that no container was spawned.
3. Attempt to reference a host path (e.g. `cat /etc/passwd` from the host, not the container's own) → fails because the sandbox has no host mount, not because of a path-string check.
4. Command exceeding 15s → times out cleanly, container is killed, no hang.

---

## 4b. Web Search & Fetch

### Step-by-Step Implementation
1. Create `mcp_servers/web/index.ts` exposing:
   - `web_search(query: string)` → returns a list of `{title, url, snippet}`.
   - `web_fetch(url: string)` → returns extracted, readable text — not raw HTML. Cap the returned text at roughly 2000 tokens' worth of content; truncate with a clear marker if the source is longer, don't silently cut mid-sentence without indication.
2. Register both in `tool_registry.json` as `{"risk": "read_only", "timeout_ms": 10000}`.
3. Handle these failure cases explicitly, each returning the standard `ToolError` shape:
   - Dead URL / connection refused → `reason: "fetch_failed"`, `retryable: true`.
   - HTTP 429 from the search API → `reason: "rate_limited"`, `retryable: true`.
   - Empty search results → this is a `ToolSuccess` with an empty array, not an error.

### Common Mistakes to Avoid
- **Do not return raw HTML from `web_fetch`.** It bloats the LLM's context and often includes irrelevant boilerplate (nav menus, scripts) that degrades response quality.
- **Do not treat "no results found" as an error.** An empty result set is a normal, valid response — only network/API failures are `ToolError`.

### Acceptance Tests (record in PROGRESS.md)
1. Real query → real results with correct shape.
2. Fetch a known-dead URL → `ToolError` with `reason: "fetch_failed"`, agent surfaces a clear message rather than crashing.
3. Simulate or trigger a rate-limit response → confirm `retryable: true` is set and the orchestrator's retry logic from Phase 2 actually attempts a retry.

---

## 4c. Browser Control (YouTube)

### Step-by-Step Implementation
1. Install Playwright: `npm install playwright && npx playwright install chromium`.
2. Create `mcp_servers/browser/index.ts` exposing `search_and_play_video(query: string)`.
3. Launch **one** persistent browser context when the server starts, not a new instance per call. Store it in module-level state within the server process.
4. Register in `tool_registry.json` as `{"risk": "reversible", "timeout_ms": 15000}`.
5. Handle the case where a page selector isn't found (site layout changed) — return `ToolError` with `reason: "selector_not_found"`, `retryable: false` (a selector change needs a code fix, not a retry).

### Common Mistakes to Avoid
- **Do not call `browser.launch()` inside the tool handler function.** That launches a new Chromium instance on every single call, which is slow and wasteful — launch once at server startup.
- **Do not let a selector-not-found error hang waiting for an element that will never appear.** Set an explicit Playwright `timeout` option on the selector wait, separate from (and shorter than) the outer `withTimeout`.

### Acceptance Tests (record in PROGRESS.md)
1. Real query → video actually plays; confirm via a screenshot or explicit success signal.
2. Force a selector mismatch (temporarily point at a nonexistent element) → confirm a clean `ToolError`, not a hang, and confirm the browser process is still alive for the next call.
3. Make two sequential calls → verify via process count (`ps aux | grep chrome` or equivalent) that only one browser instance exists, not two.

## Documentation to Write
Update `PROGRESS.md` → Phase 4 section with all test results for 4a, 4b, and 4c separately, plus explicit notes on: which binaries are on the allowlist and why, and confirmation that only one browser instance persists across calls.

## Do Not Proceed Until
All acceptance tests across 4a, 4b, and 4c pass with real recorded output.
