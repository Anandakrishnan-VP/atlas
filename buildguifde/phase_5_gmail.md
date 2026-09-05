# Phase 5 — Gmail Integration

## Status Gate
Before starting, confirm Phase 3 (confirmation gate) and Phase 0 (auth foundation) are both fully passed. This phase is where those two phases' real payoff shows up — if either was rushed, it will surface here as a security gap, not a cosmetic bug.

## Goal
Wire real Gmail OAuth through the Phase 0 mechanism, and implement a strict draft-then-send flow where the LLM can never send an email directly.

## Setup (one-time, outside the codebase)
1. Create a Google Cloud project, enable the Gmail API.
2. Create OAuth 2.0 credentials (client ID + secret) for a desktop app.
3. On the OAuth consent screen, add yourself (and any classmates/evaluators who'll test it) as test users. This avoids Google's app-verification process entirely for personal/demo use — no cost, no formal review needed.
4. Request only these scopes: `https://www.googleapis.com/auth/gmail.compose` and `.../gmail.send`. Do not request full mailbox read access — you don't need it and it makes the consent screen more alarming to test users for no benefit.

## Step-by-Step Implementation

1. Build a `service_config` dict for Gmail matching the shape `run_oauth_flow` (Phase 0) expects, using the real `auth_url`, `token_url`, `client_id`, and the scopes above. Store the client ID itself in a local config file loaded at runtime — not hardcoded into source, since this repo may end up on GitHub.

2. Create `mcp_servers/gmail/index.ts` exposing two tools:
   ```typescript
   draft_email(to: string, subject: string, body: string) -> { draft_id: string }
   send_email(draft_id: string) -> { message_id: string }
   ```
   `send_email` takes **only** a `draft_id` — it must never accept `to`/`subject`/`body` directly. This is the mechanism that structurally prevents the LLM from composing and sending in one uninterrupted step.

3. Register in `tool_registry.json`:
   ```json
   "draft_email": { "risk": "reversible", "timeout_ms": 10000 },
   "send_email": { "risk": "irreversible", "timeout_ms": 10000 }
   ```

4. In `graph.py`, the planner must be constrained (via prompt instructions, and ideally validated in code) to always call `draft_email` before it is ever allowed to propose `send_email`. Show the draft's contents in the UI as soon as it's created — before the confirmation gate even fires for the send step — so the user is reviewing real content, not an abstract "send email?" prompt.

5. Validate the recipient address format (a basic email regex is sufficient — this isn't the security boundary, it's a pre-flight sanity check) before calling `draft_email` at all, returning `ToolError` with `reason: "invalid_input"` on failure.

6. Handle expired/revoked token: catch the Gmail API's auth error response, return `ToolError` with `reason: "auth_expired"`, `retryable: false`, and surface a message telling the user to reconnect Gmail from Settings — do not attempt a silent token refresh retry loop that could mask a real revocation.

## Common Mistakes to Avoid
- **Do not give `send_email` a code path that accepts inline content "as a convenience fallback."** The moment such a path exists, the LLM will eventually use it under the right prompt, and the structural guarantee is gone. `send_email(draft_id)` only, no exceptions.
- **Do not let the confirmation gate be the only thing standing between drafting and sending.** The tool signature itself (`draft_id`-only) is a second, structural layer — defense in depth matters here because it's irreversible.
- **Do not silently retry on `auth_expired`.** A revoked/expired token needs explicit human reconnection, not an invisible retry that might paper over an intentional revocation.

## Self-Verification Checklist
- [ ] `send_email`'s function signature literally cannot accept email content — verified by reading the type signature, not just the prompt instructions
- [ ] A draft is visible in the UI before any approval prompt for sending appears
- [ ] Send is blocked by the confirmation gate exactly like the Phase 3 test tool was
- [ ] Malformed recipient is rejected before any API call is made
- [ ] Expired token produces a clear reconnect message, not a crash or silent retry loop

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Ask the agent to email a summary to a real test address you control → confirm a draft appears in the UI with correct content before any send prompt.
2. Approve the send → confirm the email actually arrives, and record the real `message_id` returned.
3. Repeat but click Deny at the send confirmation → confirm no email is sent and the draft is discarded or retained per your design (document which).
4. Manually revoke the app's access from your Google account's security settings, then attempt another send → confirm a clean "reconnect Gmail" message, not a crash.
5. Attempt to draft an email to a malformed address (`not-an-email`) → confirm it's rejected before reaching the Gmail API.

## Documentation to Write
Update `PROGRESS.md` → Phase 5 section with all five test results, the scopes actually granted (paste from the consent screen you saw), and explicit confirmation that `send_email`'s signature takes only `draft_id`.

## Do Not Proceed Until
All five acceptance tests pass with real recorded output, using a real Gmail account you control for testing — not a mock, since the OAuth consent flow and actual send behavior are exactly what this phase needs to prove.
