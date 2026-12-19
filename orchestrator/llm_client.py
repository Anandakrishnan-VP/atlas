"""
ATLAS — Unified Multi-Provider LLM Client
Role: Connects LangGraph planner to Local Small LLMs (Ollama) and Cloud LLMs
      (Groq, OpenAI, Google Gemini, Anthropic Claude, OpenRouter, Custom).
Depends on: httpx, orchestrator/config_manager.py
"""

import base64
import io
import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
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


_DESKDIVE_VISION_TOOL_NAMES = {
    "desktop_observe",
    "desktop_smart_click",
    "desktop_act",
    "overlay_annotate",
    "deskdive_run_task",
    "session_stop",
}


def _select_tools_for_provider(
    tools: List[Dict[str, Any]],
    messages: List[Dict[str, Any]],
    provider: str,
) -> List[Dict[str, Any]]:
    if provider != "groq" or not tools:
        return tools
    last_user = next(
        (str(m.get("content", "")).lower() for m in reversed(messages) if m.get("role") == "user"),
        "",
    )
    has_screen_img = any(m.get("role") == "tool" and m.get("images") for m in messages)
    wants_gui_act = any(
        w in last_user for w in ("click", "type", "drag", "scroll", "press", "hotkey", "open ", "move ", "act", "automate", "deskdive")
    )
    if has_screen_img:
        allowed = _DESKDIVE_VISION_TOOL_NAMES if wants_gui_act else {"desktop_observe", "overlay_annotate", "session_stop"}
        desk_tools = [t for t in tools if t.get("name") in allowed]
        if desk_tools:
            return desk_tools
    if not wants_gui_act:
        # Omit the 9.7KB desktop_act schema on normal/observe-only Groq turns to stay well inside 8k TPM.
        lean = [t for t in tools if t.get("name") != "desktop_act"]
        if lean:
            return lean
    return tools


def _compact_schema(node: Any, depth: int = 0) -> Any:
    """Recursively strips verbose JSON-schema metadata to keep Groq payloads well within 8k TPM."""
    if isinstance(node, list):
        return [_compact_schema(item, depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    out: Dict[str, Any] = {}
    for k, v in node.items():
        if k in ("$schema", "title", "additionalProperties"):
            continue
        if k == "description":
            if depth <= 1 and isinstance(v, str) and v.strip():
                out[k] = v.strip()[:36]
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _compact_schema(pv, depth + 1) for pk, pv in v.items()}
        else:
            out[k] = _compact_schema(v, depth + 1)
    return out


def _to_openai_tools(tools: List[Dict[str, Any]], compact: bool = False) -> List[Dict[str, Any]]:
    out = []
    for t in tools:
        desc = str(t.get("description", "") or "").strip()
        schema = t.get("inputSchema", {"type": "object", "properties": {}})
        if compact:
            desc = desc[:55]
            schema = _compact_schema(schema)
        out.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": desc,
                "parameters": schema,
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
        "- To open or switch to an app (Chrome, Notepad, VS Code, Calculator, etc.), ALWAYS use open_application(app_name) directly — NEVER click tiny taskbar or desktop icons.\n"
        "- For live screen viewing, clicking buttons/tabs inside open apps, typing, or on-screen highlights: use desktop_smart_click(target_label) for exact button clicks, and desktop_observe / desktop_act / overlay_annotate for reading or typing.\n"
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


def _compact_image_for_vlm(b64_data: str, mime: str, max_dim: int = 896, jpeg_quality: int = 72) -> Tuple[str, str]:
    """Shrinks large desktop screenshots before cloud VLM calls so token budgets stay lean."""
    if not b64_data:
        return b64_data, mime
    try:
        from PIL import Image
        raw = base64.b64decode(b64_data)
        with Image.open(io.BytesIO(raw)) as img:
            if max(img.size) <= max_dim and len(b64_data) <= 180_000:
                return b64_data, mime
            work = img.convert("RGB") if img.mode not in ("RGB", "L") else img
            was_resized = max(work.size) > max_dim
            if was_resized:
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
                work.thumbnail((max_dim, max_dim), resample)
            buf = io.BytesIO()
            work.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
            compact_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            if was_resized or len(compact_b64) < len(b64_data):
                return compact_b64, "image/jpeg"
    except Exception:
        pass
    return b64_data, mime


def _format_openai_messages(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    allow_vision: bool = True,
    compact_vision: bool = False,
    max_images: int = 2,
) -> List[Dict[str, Any]]:
    formatted: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    # Keep images only on the most recent image-carrying tool turns (fits Groq's tight TPM cap cleanly)
    img_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool" and m.get("images")]
    allowed_img_indices = set(img_indices[-max(1, max_images):])
    for idx, msg in enumerate(messages):
        role = msg.get("role", "user")
        content = msg.get("content", "")
        imgs = (msg.get("images") or []) if idx in allowed_img_indices else []
        if role == "tool":
            tname = msg.get("tool_name", "tool")
            text_line = f"[Tool Result from {tname}]: {content}"
            if allow_vision and imgs:
                blocks: List[Dict[str, Any]] = [{"type": "text", "text": text_line}]
                for img in imgs[:1]:
                    mime = img.get("mimeType") or "image/png"
                    b64 = img.get("data") or ""
                    if b64:
                        if compact_vision or len(b64) > 280_000:
                            b64, mime = _compact_image_for_vlm(b64, mime, max_dim=896 if compact_vision else 1280)
                        blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                formatted.append({"role": "user", "content": blocks})
            else:
                formatted.append({"role": "user", "content": text_line})
        elif role in ("user", "assistant"):
            formatted.append({"role": role, "content": str(content)})
    return formatted


def _format_ollama_messages(system_prompt: str, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    formatted: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        imgs = msg.get("images") or []
        if role == "tool":
            tname = msg.get("tool_name", "tool")
            entry: Dict[str, Any] = {"role": "user", "content": f"[Tool Result from {tname}]: {content}"}
            raw_b64 = [str(i.get("data")) for i in imgs[:2] if isinstance(i, dict) and i.get("data")]
            if raw_b64:
                entry["images"] = raw_b64
            formatted.append(entry)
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
            formatted_msgs = _format_ollama_messages(system_prompt, messages)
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
            for m in _format_openai_messages(system_prompt, messages, allow_vision=True)[1:]:
                mc = m["content"]
                if isinstance(mc, list):
                    anth_blocks = []
                    for blk in mc:
                        if blk.get("type") == "image_url":
                            url_str = str(blk.get("image_url", {}).get("url", ""))
                            if ";base64," in url_str:
                                hdr, b64 = url_str.split(";base64,", 1)
                                mime = hdr.replace("data:", "") or "image/png"
                                anth_blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
                        elif blk.get("type") == "text":
                            anth_blocks.append({"type": "text", "text": blk.get("text", "")})
                    anth_msgs.append({"role": m["role"], "content": anth_blocks})
                else:
                    anth_msgs.append({"role": m["role"], "content": mc})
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

        # OpenAI-compatible providers: groq, openai, gemini, deepseek, openrouter, custom
        endpoint_map = {
            "groq": ("https://api.groq.com/openai/v1/chat/completions", get_secret("GROQ_API_KEY")),
            "openai": ("https://api.openai.com/v1/chat/completions", get_secret("OPENAI_API_KEY")),
            "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", get_secret("GEMINI_API_KEY")),
            "deepseek": ("https://api.deepseek.com/chat/completions", get_secret("DEEPSEEK_API_KEY")),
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
        is_groq_vision = provider == "groq" and any(k in model.lower() for k in ("qwen3.8", "llama-4", "vision", "vl"))
        supports_vision = provider in ("openai", "gemini", "openrouter", "custom") or is_groq_vision
        formatted_msgs = _format_openai_messages(
            system_prompt,
            messages,
            allow_vision=supports_vision,
            compact_vision=(provider == "groq"),
            max_images=1 if provider == "groq" else 2,
        )
        selected_tools = _select_tools_for_provider(tools, messages, provider)
        for attempt in range(2):
            payload = {
                "model": model,
                "messages": formatted_msgs,
                "tools": _to_openai_tools(selected_tools, compact=(provider == "groq")),
                "tool_choice": "auto",
                "temperature": 0.2,
            }
            if provider == "groq":
                payload["max_tokens"] = 768
            with httpx.Client(timeout=35.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 503):
                    if attempt == 0:
                        default_wait = 1.5 if resp.status_code == 503 else 3.0
                        try:
                            wait_sec = float(resp.headers.get("retry-after", str(default_wait)))
                        except Exception:
                            wait_sec = default_wait
                        time.sleep(min(max(wait_sec, 1.0), 6.0))
                        continue
                    if resp.status_code == 429:
                        return {
                            "type": "error",
                            "message": (
                                f"Rate limit exceeded on {provider}/{model} (HTTP 429). "
                                "Groq free tier allows ~8,000 tokens/min and 10 req/min — wait ~10-15s and retry, "
                                "or switch to a local Ollama model for unlimited screen checks."
                            ),
                        }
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
