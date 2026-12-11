# ATLAS — Local-First Desktop AI Assistant

**ATLAS** is standalone desktop software built with **Electron**, **Python (LangGraph)**, and **Model Context Protocol (MCP)** servers. It runs as a native desktop application with a system tray, an opt-in quick-summon shortcut (`Alt+Space`), a primary offline local LLM with optional on-demand cloud API switching, explicit OS permission controls, everyday calendar/Gmail automation, and local Smart Home device control.

---

## Core Capabilities

- **Native Desktop App & Permission-Gated OS Shortcuts:**
  - Launches in its own Electron desktop window with background System Tray support (`npm start`) and builds distributable OS installers (`npm run dist` → Windows `.exe`, macOS `.dmg`, Linux `.AppImage`).
  - Opt-in **Global Summon Hotkey** (`Alt+Space`, `Ctrl+Shift+Space`, or `Ctrl+Shift+A`) and **Launch ATLAS on PC Startup** toggle prompt explicit user permission before registering with the OS.
- **Main Local AI + On-Demand Cloud API Switcher:**
  - **Main Local AI (Ollama):** Runs completely offline and free on your PC (`qwen2.5:3b`, `llama3.2:3b`, `phi4-mini`, `qwen2.5:7b`, etc.) with automatic RAM/CPU hardware fit guidance and live `%` background download tracking.
  - **Extra Cloud APIs:** Add optional **Groq**, **Google Gemini**, **OpenAI**, **Anthropic Claude**, or **OpenRouter** API keys and toggle per-message right from the chat composer, backed by 1-shot JSON tool-argument repair and clear offline fallback warnings.
- **Granular PC System Permissions, Visual Diagnostics & Safe File Tools:**
  - Controlled in **PC Health & Access**: live CPU/memory/disk/battery gauges, rolling usage timeline, Scoped Approved Folders (selected via native OS folder picker), file search, folder creation, safe file deletion routed to the **OS Recycle Bin / Trash**, application launcher, sandboxed terminal, and **OS Administrator / UAC / sudo prompts**.
  - Destructive actions, outbound emails/calls, and bulk `"all"` smart home off switches always pause at a mandatory **Action Approval Dialog**.
- **Personal Assistant, Everyday Calendar & Google Account Sync:**
  - Persistent SQLite **Daily Schedule & Calendar**, tasks, timed reminders (10-minute upcoming event alerts + morning briefings), and notes.
  - Optional two-way **Google Calendar** sync + **Gmail** reading/drafting/confirmation-gated sending with silent OAuth `refresh_token` renewal.
  - Long-term semantic memory (`ChromaDB`), offline voice I/O (`faster-whisper` + `piper-tts`), optional **Telegram** remote chat, and optional **Twilio** phone-call reminders.
- **Smart Home Control (Tuya / Smart Life / Wi-Fi Bulbs & Fans):**
  - Built-in **Smart Home** MCP server supports Wi-Fi smart bulbs (including **Havells Glamax 9W RGB**, Wipro, Syska), ceiling fans, and smart plugs via **direct Tuya LAN (`tinytuya`)**, **Smart Life / Tuya Cloud sync**, and an **offline virtual demo mode**.
  - Gated by the explicit `smarthome_control` permission switch and accessible via chat (`"Turn on bedroom bulb at 50% warm white"`) or live room cards.
- **Extensible MCP Plugins:** Toggle built-in MCP servers or attach custom `stdio` MCP tool servers directly in **Accounts & Tools**.

---

## Quick Install from GitHub

### Prerequisites
- **Python 3.11+**
- **Node.js 18+**
- *(Recommended for offline Main Local AI)* **[Ollama](https://ollama.com/)**

### Windows (PowerShell)
```powershell
git clone https://github.com/Anandakrishnan-VP/atlas.git
cd atlas
.\install.ps1
npm start
```
*(Creates an `ATLAS` shortcut on your Windows Desktop as well.)*

### macOS / Linux
```bash
git clone https://github.com/Anandakrishnan-VP/atlas.git
cd atlas
bash install.sh
npm start
```

### Build a Distributable OS Installer (`.exe` / `.dmg` / `.AppImage`)
```bash
npm run dist
```

### Run Automated Acceptance Tests
```bash
npm run test:core
```

---

## Security Architecture

- **Credential Vault:** API keys, Tuya credentials, and Google OAuth tokens (including refresh tokens) are stored in the OS native keyring (`keyring` — Windows Credential Manager, macOS Keychain, Linux Secret Service).
- **Scoped Filesystem & Safe Deletion:** File tools only access user-approved folders, and file deletion uses the OS Recycle Bin / Trash by default alongside mandatory per-file approval.
- **Fail-Closed Confirmation Gate:** Unregistered tools and `irreversible` actions (sending email, running terminal commands, deleting files/tasks/calendar events, outbound calls, turning off all smart home devices) always halt until approved.
- **Explicit Permission Model & Audit Log:** OS metrics, folder scopes, desktop app launches, global hotkeys, startup login entries, and smart home control default to OFF until enabled, with local audit logging.

---

## Project Roadmap Status

- **Phases 0–7:** Complete and verified (`keyring` OAuth + silent refresh, MCP Transport, LangGraph Orchestrator, Confirmation Gate, Terminal/Web/Browser, Gmail Copilot, ChromaDB Semantic Memory, Offline Voice Pipeline).
- **Desktop Software & Calendar Release (v2):** Native Electron shell + Tray, permission-gated `Alt+Space` summon & PC startup toggle, Granular PC Permissions & UAC Elevation, Dual-LLM switcher with Ollama pull progress & schema repair, Safe Recycle Bin deletion, Everyday Calendar + Google sync, Telegram/Twilio bridges.
- **Phase 8 (Smart Home Control):** Complete and verified (`mcp_servers/smarthome/server.py` — Tuya / Smart Life Cloud sync, `tinytuya` direct Wi-Fi LAN bulb/fan/plug control, offline simulator, permission gate, and desktop device UI).
