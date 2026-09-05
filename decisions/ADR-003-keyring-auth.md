# ADR-003: OS Keyring Integration for Credential Storage

## Status
Accepted

## Context
ATLAS integrations (Gmail OAuth, Home Assistant, external APIs) require storing access and refresh tokens. Storing tokens in plaintext JSON configuration files or environment files risks credential leakage and source code commit leakage.

## Options Considered
1. **Option A — Unencrypted Local JSON File**: Save tokens in `config/tokens.json`.
2. **Option B — Custom Encrypted File with Hardcoded Key**: AES encrypt tokens into a file.
3. **Option C — Native OS Keyring (`keyring` Python library)**: Leverage Windows Credential Manager, macOS Keychain, or Linux Secret Service via system OS APIs.

## Decision
Selected **Option C (Native OS Keyring)**.

## Reasoning
- Leverages OS-level secure storage with user-level access controls and encryption.
- Prevents accidental token leakage into git history or log files.
- standard Python `keyring` library provides a uniform API (`set_password`, `get_password`, `delete_password`).

## Trade-offs
- **Advantages**: Maximum local security; zero plaintext token storage.
- **Disadvantages**: Requires platform-specific credential store backend on Linux (`dbus`/`secret-service`).

## Consequences
- `token_store.py` wraps all token CRUD operations.
- `get_token` returns `None` gracefully when unconnected rather than throwing exceptions.
