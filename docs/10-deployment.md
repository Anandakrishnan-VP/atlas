# 10 — Deployment & Configuration Guide

## 1. Local Environment Requirements

- **Node.js**: Version `18.x` or `20.x` LTS
- **Python**: Version `3.10` or `3.11`
- **Package Managers**: `npm` (Node), `pip` (Python)
- **Supported Operating Systems**:
  - Windows 10/11 (`win32`)
  - macOS Monterey+ (`darwin`)
  - Ubuntu 22.04 LTS+ (`linux`)

---

## 2. Dependencies Installation

### 2.1 Python Dependencies (`requirements.txt`)
```bash
pip install keyring langgraph langchain-core langchain-community langchain-groq
```

### 2.2 Local LLM Runtime Prerequisites (Target Architecture)
- **Ollama on Windows** installed locally (`ollama`).
- Target Local Models: `ollama pull qwen2.5:7b-instruct` (Primary target) or `ollama pull llama3.1:8b-instruct` (Fallback target).
- Default local endpoint: `http://localhost:11434` (`ChatOllama`).

### 2.3 Environment Variable Configuration (`.env`)
```bash
# Active Execution Mode (Current Host Hardware Policy)
LLM_PROVIDER=groq
GROQ_API_KEY=your_groq_api_key_here

# Local LLM Target Configuration (Deferred Testing)
# LLM_PROVIDER=local
# OLLAMA_BASE_URL=http://localhost:11434
# OLLAMA_MODEL=qwen2.5:7b-instruct
```
```bash
npm install @modelcontextprotocol/sdk
npm install --save-dev electron
```

---

## 3. Configuration Management

Configuration settings are isolated from application code:

- `config/tool_registry.json`: Risk tier mapping and tool timeouts.
- `config/allowlist.json`: Permitted terminal command execution rules.
- OS Keyring (`atlas` service domain): Secure storage for OAuth refresh & access tokens.

> **Security Warning**: Plaintext API keys or tokens must never be written to configuration files or source code.
