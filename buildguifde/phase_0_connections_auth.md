# Phase 0 — Connections Dashboard & Auth Foundation

## Status Gate
This is the first phase — no prerequisite. Before starting, confirm you have read `00_INDEX_AND_CONVENTIONS.md` in full and copied `PROGRESS_TEMPLATE.md` to `PROGRESS.md`.

## Goal
Build the reusable OAuth-connect pattern and secure credential storage that every later integration (Gmail in Phase 5, Smart Home in Phase 8) will reuse. Nothing in this phase talks to a real third-party service yet — you're building the pipe, not connecting it to water.

## Dependencies to Install
```bash
pip install keyring
npm install --save-dev electron  # if not already present
```

## Step-by-Step Implementation

1. Create `orchestrator/auth/token_store.py` with exactly these three functions:
   ```python
   def save_token(service: str, token: dict) -> None:
       """Persist a token dict for `service` in the OS keychain via the `keyring` package."""

   def get_token(service: str) -> dict | None:
       """Return the stored token dict for `service`, or None if not connected."""

   def delete_token(service: str) -> None:
       """Remove the stored token for `service`. Must not raise if nothing was stored."""
   ```
   Use `keyring.set_password("atlas", service, json.dumps(token))` and the matching `get_password`/`delete_password`. Wrap `get_password` in a try/except that returns `None` on `keyring.errors.PasswordDeleteError` or missing entry — a missing token is a normal state, not an error.

2. Create `orchestrator/auth/oauth_flow.py` with:
   ```python
   def run_oauth_flow(service_config: dict) -> dict:
       """
       service_config: {"name": str, "auth_url": str, "token_url": str,
                         "client_id": str, "redirect_uri": str, "scopes": list[str]}
       Opens the system browser to auth_url, starts a local HTTP server on the
       redirect_uri's port to catch the callback, exchanges the returned code
       for a token at token_url, calls save_token(service_config["name"], token),
       and returns the token dict.
       """
   ```
   The local callback server must shut down immediately after receiving the callback — do not leave a port open indefinitely.

3. Create `frontend/components/ConnectionCard.tsx`:
   ```typescript
   interface ConnectionCardProps {
     name: string;
     status: "connected" | "disconnected";
     onConnect: () => void;
   }
   ```
   Renders the service name, a status badge (green dot + "Connected" or gray dot + "Not Connected"), and a button that calls `onConnect`. The button is disabled while `status === "connected"` and instead shows a "Disconnect" affordance calling a separate `onDisconnect` prop — add this prop too.

4. Create `frontend/app/settings/page.tsx` rendering one `ConnectionCard` per entry in a hardcoded array: `["Gmail", "SmartHome", "Browser", "System"]`. On mount, call into the Python backend (via whatever IPC bridge your Electron setup uses) to fetch current status for each via `get_token`, and populate the cards accordingly.

5. Build a mock provider for testing this phase only: a fake `service_config` pointing at a local test HTTP server you spin up temporarily (not a real OAuth provider). Use it to exercise the full flow without needing real Gmail/Home Assistant credentials yet, which don't exist until Phase 5/8.

## Common Mistakes to Avoid
- **Do not hardcode a real Google or Home Assistant client secret here "to get ahead."** Those belong to Phase 5 and Phase 8 respectively, configured against their own OAuth apps. Phase 0 only proves the mechanism works.
- **Do not store the token as a plain JSON file on disk "temporarily."** Even in this early phase, route everything through `keyring` from the start — retrofitting secure storage later is exactly the kind of shortcut that gets forgotten.
- **Do not let `get_token` throw when nothing is stored.** A disconnected service must be a normal, checkable state (`None`), not an exception the caller has to catch everywhere.

## Self-Verification Checklist
- [ ] `save_token` / `get_token` / `delete_token` all implemented and independently callable from a Python REPL
- [ ] `get_token` returns `None` (not an exception) for a service that was never connected
- [ ] `run_oauth_flow` completes a full round trip against the mock provider and calls `save_token`
- [ ] `ConnectionCard` renders both connected and disconnected states correctly
- [ ] Settings page reads real persisted state on load, not just in-memory state from the current session

## Acceptance Tests (run these, record output in PROGRESS.md)
1. **Fresh state:** Delete any existing "atlas" keyring entries, launch the app → all cards show "disconnected".
2. **Connect flow:** Click Connect on the mock service card → within 2 seconds, card flips to "connected". Record the token that was actually stored (redact any real secret if this becomes a real provider later — for the mock it's fine to show in full).
3. **Persistence:** Fully restart the app → card still shows "connected" without re-running the OAuth flow.
4. **Manual revoke:** Call `delete_token("MockService")` directly, restart the app → card shows "disconnected", no crash, no unhandled exception in logs.

## Documentation to Write
Update `PROGRESS.md` → Phase 0 section with the four test results above (literal output), plus note which mock provider approach you used, since Phase 5 and Phase 8 will need to swap in real `service_config` values against this exact same mechanism.

## Do Not Proceed Until
All four acceptance tests pass with real recorded output, and `PROGRESS.md` Phase 0 section is filled in completely.
