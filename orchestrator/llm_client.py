"""
ATLAS — Unified Multi-Provider LLM Client
Role: Connects LangGraph planner to Local Small LLMs (Ollama) and Cloud LLMs
      (Groq, OpenAI, Google Gemini, Anthropic Claude, OpenRouter, Custom).
Depends on: httpx, orchestrator/config_manager.py
"""

import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional
import httpx

from orchestrator.config_manager import get_secret, load_settings, resolve_active_llm

logger = logging.getLogger(__name__)


def _extract_json_tool_call(text: str, valid_tool_names: set) -> Optional[Dict[str, Any]]:
    """Fallback parser if a small local model emits JSON tool call inside text."""
    if not text:
        return None
    # Match fenced or raw JSON object containing "name" and "args"/"arguments"
    candidates = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if not candidates:
        candidates = re.findall(r"(\{[^{}]*\"name\"\s*:\s*\"[^\"]+\"[\s\S]*?\})", text)
    for raw in candidates:
        try:
            obj = json.loads(raw)
            tname = obj.get("name") or obj.get("tool")
            targs = obj.get("arguments") if isinstance(obj.get("arguments"), dict) else obj.get("args", {})
            if tname in valid_tool_names:
                return {"name": tname, "args": targs if isinstance(targs, dict) else {}}
        except Exception:
            continue
    return None


def _to_openai_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for t in tools:
        out.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
            },
        })
    return out


def _to_anthropic_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for t in tools:
        out.append({
            "name": t["name"],
            "description": t.get("description", ""),
            "input_schema": t.get("inputSchema", {"type": "object", "properties": {}}),
        })
    return out


def _build_system_prompt(user_name: str, assistant_name: str, current_draft: Optional[Dict[str, Any]]) -> str:
    now_str = datetime.now().strftime("%A, %Y-%m-%d %H:%M")
    draft_note = ""
    if current_draft and current_draft.get("draft_id"):
        draft_note = (
            f"\nAn active email draft is currently staged: draft_id={current_draft.get('draft_id')}, "
            f"to={current_draft.get('to')}, subject='{current_draft.get('subject')}'. "
            "If the user confirms sending it, call send_email with ONLY {\"draft_id\": \"...\"}."
        )
    return (
        f"You are {assistant_name}, a helpful, crisp desktop AI assistant helping {user_name}.\n"
        f"Current local date & time: {now_str}.\n"
        "Use available tools to fulfill requests accurately—never fabricate tool results, emails, calendar events, files, or tasks.\n"
        "Guidelines:\n"
        "- For calendar & schedule: use list_calendar_events, create_calendar_event, or delete_calendar_event.\n"
        "- For smart home lights, bulbs, fans, and plugs: use list_smart_devices, control_smart_light, control_smart_fan, or control_smart_switch.\n"
        "- For tasks, reminders, notes, and briefings: use Personal Assistant tools.\n"
        "- For PC health, searching files, creating folders, deleting files, or opening desktop apps: use the corresponding PC tools directly (permissions and safety gates are handled automatically by ATLAS).\n"
        "- For facts/preferences about the user: use store_memory and query_memory.\n"
        "- For emails: use list_emails / read_email to inspect, ALWAYS use draft_email before send_email.\n"
        "- Once you have enough information, give a concise, plain, helpful answer (no raw JSON dumps)."
        f"{draft_note}"
    )


def _safe_parse_tool_args(raw_args: Any) -> Dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        parsed = json.loads(raw_args)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Tool arguments must be a valid JSON object.")


def _format_openai_messages(system_prompt: str, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    formatted: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for idx, msg in enumerate(messages):
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if role == "tool":
            # Pass tool result clearly so both cloud and small local models understand cleanly
            tname = msg.get("tool_name", "tool")
            formatted.append({"role": "user", "content": f"[Tool Result from {tname}]: {content}"})
        elif role in ("user", "assistant"):
            formatted.append({"role": role, "content": str(content)})
    return formatted


def plan_with_llm(
    messages: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
    current_draft: Optional[Dict[str, Any]] = None,
    llm_mode_override: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executes one planning turn against the selected LLM (Main Local or Extra API).
    Returns either:
      {"type": "tool_call", "name": str, "args": dict, "provider": str, "model": str}
      {"type": "final", "content": str, "provider": str, "model": str}
      {"type": "error", "message": str}
    """
    active = resolve_active_llm(override_mode=llm_mode_override)
    provider = active["provider"]
    model = active["model"]
    if not active.get("ready") or provider == "deterministic":
        return {"type": "error", "message": "No active LLM provider configured."}

    settings = load_settings()
    system_prompt = _build_system_prompt(
        settings.get("user_name", "User"),
        settings.get("assistant_name", "ATLAS"),
        current_draft,
    )
    valid_names = {t["name"] for t in tools}

    try:
        if provider == "ollama":
            base_url = (settings.get("ollama_base_url") or "http://localhost:11434").rstrip("/")
            formatted_msgs = _format_openai_messages(system_prompt, messages)
            for attempt in range(2):
                payload = {
                    "model": model,
                    "messages": formatted_msgs,
                    "tools": _to_openai_tools(tools),
                    "stream": False,
                }
                with httpx.Client(timeout=60.0) as client:
                    resp = client.post(f"{base_url}/api/chat", json=payload)
                    resp.raise_for_status()
                    data = resp.json()

                msg = data.get("message", {})
                tool_calls = msg.get("tool_calls") or []
                if tool_calls:
                    fn = tool_calls[0].get("function", {})
                    try:
                        args = _safe_parse_tool_args(fn.get("arguments", {}))
                        return {"type": "tool_call", "name": fn.get("name"), "args": args, "provider": provider, "model": model}
                    except Exception as parse_err:
                        if attempt == 0:
                            formatted_msgs.append({"role": "user", "content": f"Your previous tool arguments were invalid JSON ({parse_err}). Retry with valid JSON object arguments."})
                            continue
                        raise

                content = (msg.get("content") or "").strip()
                fallback_tc = _extract_json_tool_call(content, valid_names)
                if fallback_tc:
                    return {"type": "tool_call", "name": fallback_tc["name"], "args": fallback_tc["args"], "provider": provider, "model": model}
                return {"type": "final", "content": content or "Done.", "provider": provider, "model": model}

        if provider == "anthropic":
            api_key = get_secret("ANTHROPIC_API_KEY")
            if not api_key:
                return {"type": "error", "message": "ANTHROPIC_API_KEY missing."}
            anth_msgs = []
            for m in _format_openai_messages(system_prompt, messages)[1:]:
                anth_msgs.append({"role": m["role"], "content": m["content"]})
            payload = {
                "model": model,
                "max_tokens": 1024,
                "system": system_prompt,
                "messages": anth_msgs,
                "tools": _to_anthropic_tools(tools),
            }
            with httpx.Client(timeout=35.0) as client:
                resp = client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
            text_parts = []
            for block in data.get("content", []):
                if block.get("type") == "tool_use":
                    return {
                        "type": "tool_call",
                        "name": block.get("name"),
                        "args": block.get("input", {}),
                        "provider": provider,
                        "model": model,
                    }
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
            return {"type": "final", "content": "\n".join(text_parts).strip() or "Done.", "provider": provider, "model": model}

        # OpenAI-compatible providers: groq, openai, gemini, openrouter, custom
        endpoint_map = {
            "groq": ("https://api.groq.com/openai/v1/chat/completions", get_secret("GROQ_API_KEY")),
            "openai": ("https://api.openai.com/v1/chat/completions", get_secret("OPENAI_API_KEY")),
            "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", get_secret("GEMINI_API_KEY")),
            "openrouter": ("https://openrouter.ai/api/v1/chat/completions", get_secret("OPENROUTER_API_KEY")),
            "custom": (
                f"{(get_secret('CUSTOM_LLM_BASE_URL') or '').rstrip('/')}/chat/completions",
                get_secret("CUSTOM_LLM_API_KEY") or "sk-local",
            ),
        }
        url, api_key = endpoint_map.get(provider, ("", None))
        if not url or not api_key:
            return {"type": "error", "message": f"Missing endpoint or API key for {provider}."}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        formatted_msgs = _format_openai_messages(system_prompt, messages)
        for attempt in range(2):
            payload = {
                "model": model,
                "messages": formatted_msgs,
                "tools": _to_openai_tools(tools),
                "tool_choice": "auto",
                "temperature": 0.2,
            }
            with httpx.Client(timeout=35.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

            choice_msg = data["choices"][0]["message"]
            tool_calls = choice_msg.get("tool_calls") or []
            if tool_calls:
                fn = tool_calls[0]["function"]
                try:
                    args = _safe_parse_tool_args(fn.get("arguments", "{}"))
                    return {"type": "tool_call", "name": fn["name"], "args": args, "provider": provider, "model": model}
                except Exception as parse_err:
                    if attempt == 0:
                        formatted_msgs.append({"role": "user", "content": f"Tool call JSON failed validation ({parse_err}). Return clean JSON arguments."})
                        continue
                    raise

            content = (choice_msg.get("content") or "").strip()
            fallback_tc = _extract_json_tool_call(content, valid_names)
            if fallback_tc:
                return {"type": "tool_call", "name": fallback_tc["name"], "args": fallback_tc["args"], "provider": provider, "model": model}
            return {"type": "final", "content": content or "Done.", "provider": provider, "model": model}

    except Exception as e:
        logger.warning(f"LLM planning failed on {provider}/{model}: {e}")
        return {"type": "error", "message": str(e)}


def test_llm_connection(provider: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
    """Quick connectivity check for Settings UI."""
    settings = load_settings()
    override_mode = None
    if provider == "ollama":
        override_mode = "local"
        if model:
            settings["local_model"] = model
        settings["llm_provider"] = "auto"
    elif provider and provider != "auto":
        override_mode = "api"
        settings["extra_api_provider"] = provider
        if model:
            settings["extra_api_model"] = model
        settings["llm_provider"] = "auto"

    from orchestrator import config_manager
    old_loader = config_manager.load_settings
    config_manager.load_settings = lambda: settings
    try:
        res = plan_with_llm(
            [{"role": "user", "content": "Reply strictly with OK."}],
            tools=[],
            llm_mode_override=override_mode,
        )
        if res.get("type") == "error":
            return {"ok": False, "error": res["message"]}
        return {"ok": True, "reply": res.get("content", "OK"), "provider": res.get("provider"), "model": res.get("model")}
    finally:
        config_manager.load_settings = old_loader
