# Phase 8 — Smart Home Control

## Status Gate
Before starting, confirm Phase 7's four acceptance tests passed, AND confirm you now physically have a smart plug (or other Home Assistant-compatible device) available to test against. Do not simulate this phase with a mock device and call it done — the whole point of deferring it to last was to test against real hardware.

## Goal
Add physical device control as the final capability, routed through the exact same confirmation-gate pattern as every other irreversible tool.

## Setup (one-time, outside the codebase)
1. Install Home Assistant (locally, e.g. via a Raspberry Pi, a Docker container, or Home Assistant OS on spare hardware).
2. Pair your smart plug with Home Assistant following the device manufacturer's integration instructions.
3. Generate a long-lived access token from Home Assistant's user profile page.

## Step-by-Step Implementation

1. Extend the Phase 0 `token_store.py`/`oauth_flow.py` pattern to store the Home Assistant long-lived token — Home Assistant's local token model is simpler than full OAuth, so `save_token("SmartHome", {"token": "...", "base_url": "http://homeassistant.local:8123"})` is sufficient; you don't need the full `run_oauth_flow` popup mechanism for this one, but do use the same `token_store` for consistency.

2. Create `mcp_servers/smart_home/index.ts` exposing:
   ```typescript
   list_devices() -> { devices: Array<{entity_id: string, name: string, state: string}> }
   set_device_state(entity_id: string, state: string) -> { entity_id: string, new_state: string }
   ```
   Both call Home Assistant's REST API (`/api/states`, `/api/services/...`) using the stored token.

3. Register in `tool_registry.json`: `list_devices` as `{"risk": "read_only", "timeout_ms": 5000}`, `set_device_state` as `{"risk": "irreversible", "timeout_ms": 5000}`.

4. Handle the offline-device case explicitly: if Home Assistant's API call times out or returns an error indicating the device is unreachable, return `ToolError` with `reason: "device_unreachable"`, `retryable: true` — do not let this hang past the 5s timeout waiting for a response that a disconnected device will never send.

## Common Mistakes to Avoid
- **Do not give `set_device_state` a special bypass of the confirmation gate "because it's just a fan."** Every irreversible tool goes through the same gate from Phase 3, with no exceptions carved out for seemingly low-stakes actions — the gate's value comes from having no exceptions.
- **Do not test only the happy path (device online, command succeeds).** The offline case is the one most likely to be skipped under end-of-project time pressure, and it's exactly the case a live demo is most likely to hit if Wi-Fi hiccups.
- **Do not poll Home Assistant continuously "to keep state fresh."** Query on demand (`list_devices` when asked, or immediately after a `set_device_state` call to confirm the change took effect) rather than running a background polling loop that adds unnecessary load and complexity.

## Self-Verification Checklist
- [ ] `list_devices` returns your real connected smart plug with correct current state
- [ ] `set_device_state` actually toggles the physical device — verified by looking at it, not just trusting the API response
- [ ] `set_device_state` is blocked by the confirmation gate exactly like every other irreversible tool, tested explicitly on this tool (not assumed from Phase 3/5's tests)
- [ ] Powering off the smart plug's Wi-Fi (or unplugging it) and then attempting `set_device_state` produces a clean `device_unreachable` error within 5 seconds, not a hang

## Acceptance Tests (run these, record output in PROGRESS.md)
1. Ask the agent to turn on the fan → confirm the approval prompt appears, approve it, and confirm the device physically turns on. Record the actual API response and the elapsed time.
2. Ask the agent to turn off the fan → deny the confirmation prompt → confirm the device state does not change.
3. Disconnect the smart plug from Wi-Fi (or power it off at the wall), then ask the agent to control it → confirm a clear "device unreachable" message within 5 seconds, not a hang.
4. Reconnect the device, ask `list_devices` → confirm it reappears with the correct current state.

## Documentation to Write
Update `PROGRESS.md` → Phase 8 section with all four test results, the actual device model/integration used, and explicit confirmation (with timestamps, as in Phase 3) that the confirmation gate fired before the physical state changed in test 1.

## Do Not Proceed Until
All four acceptance tests pass with real recorded output against real hardware. Once this phase is complete, move to the Final Integration Check in `PROGRESS_TEMPLATE.md` — the full multi-phase pipeline test.
