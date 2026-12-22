"""
ATLAS — Unified Backend Microservice (Python)
Role: Serves persistent LangGraph execution, hardware/model advisor, OS keyring
      secrets vault, Gmail OAuth self-service, MCP Hub discovery, tasks/reminders/notes,
      memories, and background scheduler/Telegram services to the Web/Electron frontend.
Depends on: http.server, threading, orchestrator/*
"""

import json
import logging
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from orchestrator.agent_runner import _process_payload
from orchestrator.auth.gmail_auth import (
    _extract_google_creds,
    connect_gmail,
    revoke_gmail_token,
    save_gmail_client_credentials,
)
from orchestrator.config_manager import (
    DATA_DIR,
    KNOWN_SECRET_KEYS,
    delete_custom_mcp_server,
    delete_secret,
    detect_hardware_profile,
    get_all_secrets_status,
    get_gmail_connection_status,
    load_mcp_servers,
    load_model_catalog,
    load_settings,
    probe_ollama,
    resolve_active_llm,
    save_custom_mcp_server,
    save_secret,
    save_settings,
    toggle_mcp_server,
)
from orchestrator.llm_client import test_llm_connection
from orchestrator.mcp_hub import get_mcp_hub
from orchestrator.deskdive_manager import (
    clear_deskdive_logs,
    get_deskdive_logs,
    get_deskdive_status,
    install_deskdive_binary,
    launch_deskdive_interactive,
    run_deskdive_doctor,
    send_deskdive_command,
    stop_active_deskdive,
)
from orchestrator.scheduler import (
    BackgroundScheduler,
    clear_notifications,
    list_notifications,
    list_pending_native_notifications,
    mark_native_notifications_shown,
    mark_notifications_read,
)
from orchestrator.permissions import (
    add_approved_folder,
    get_audit_log,
    get_common_user_folders,
    get_detailed_pc_health,
    is_process_elevated,
    load_permissions,
    remove_approved_folder,
    request_os_admin_elevation,
    save_permissions,
)
from orchestrator.telegram_bridge import TelegramBridge
from orchestrator.voice_engine import prune_audio_cache, synthesize_tts, transcribe_audio_bytes
from mcp_servers.assistant.server import (
    handle_add_task,
    handle_append_chat_message,
    handle_clear_chat_messages,
    handle_clear_fired_reminders,
    handle_complete_task,
    handle_create_calendar_event,
    handle_delete_calendar_event,
    handle_delete_reminder,
    handle_delete_task,
    handle_get_daily_briefing,
    handle_list_calendar_events,
    handle_list_chat_messages,
    handle_list_reminders,
    handle_list_tasks,
    handle_save_note,
    handle_schedule_reminder,
    handle_search_notes,
    handle_snooze_reminder,
)
from mcp_servers.smarthome.server import (
    add_manual_device,
    handle_control_smart_fan,
    handle_control_smart_light,
    handle_control_smart_switch,
    handle_list_smart_devices,
    remove_device as remove_smart_device,
    sync_tuya_devices,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("atlas-backend")

BACKEND_PORT = int(os.environ.get("ATLAS_BACKEND_PORT", "8765"))

scheduler = BackgroundScheduler()
telegram_bridge = TelegramBridge()
ollama_pull_jobs: dict = {}


class AtlasBackendHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, code: int, data: dict) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        try:
            if path == "/health":
                return self._send_json(200, {"ok": True})

            if path == "/overview":
                hw = detect_hardware_profile()
                settings = load_settings()
                active_llm = resolve_active_llm()
                gmail = get_gmail_connection_status()
                secrets = get_all_secrets_status()
                brief = handle_get_daily_briefing().get("data", {})
                notifs = list_notifications(15)
                unread = sum(1 for n in notifs if not n.get("is_read"))
                perms = load_permissions()
                return self._send_json(200, {
                    "hardware": hw,
                    "settings": settings,
                    "active_llm": active_llm,
                    "gmail": gmail,
                    "secrets": secrets,
                    "permissions": perms,
                    "is_elevated": is_process_elevated(),
                    "briefing": brief,
                    "notifications": notifs,
                    "unread_notifications": unread,
                    "telegram": {
                        "enabled": settings.get("telegram_enabled", False),
                        "status": telegram_bridge.status_message,
                        "last_error": telegram_bridge.last_error,
                        "last_update_at": telegram_bridge.last_update_at,
                        "last_event": telegram_bridge.last_event,
                    },
                    "deskdive": get_deskdive_status(),
                    "smarthome": {
                        "permitted": bool(perms.get("smarthome_control")),
                        "devices": handle_list_smart_devices().get("data", {}).get("devices", []),
                    },
                })

            if path == "/pc-health":
                return self._send_json(200, {
                    "health": get_detailed_pc_health(),
                    "permissions": load_permissions(),
                    "suggested_folders": get_common_user_folders(),
                    "audit": get_audit_log(25),
                    "is_elevated": is_process_elevated(),
                })

            if path == "/permissions":
                return self._send_json(200, {
                    "permissions": load_permissions(),
                    "suggested_folders": get_common_user_folders(),
                    "audit": get_audit_log(25),
                    "is_elevated": is_process_elevated(),
                })

            if path == "/models":
                return self._send_json(200, {
                    "catalog": load_model_catalog(),
                    "hardware": detect_hardware_profile(),
                    "active_llm": resolve_active_llm(),
                    "settings": load_settings(),
                    "secrets": get_all_secrets_status(),
                    "pull_jobs": ollama_pull_jobs,
                })

            if path == "/mcps":
                hub = get_mcp_hub()
                tools = hub.discover_all(include_builtin_comms=True)
                servers = load_mcp_servers()
                return self._send_json(200, {"servers": servers, "tools": tools})

            if path == "/tasks":
                status = qs.get("status", ["all"])[0]
                return self._send_json(200, {
                    "tasks": handle_list_tasks(status).get("data", {}).get("tasks", []),
                    "reminders": handle_list_reminders(include_fired=True).get("data", {}).get("reminders", []),
                    "events": handle_list_calendar_events("today", days=14).get("data", {}).get("events", []),
                    "notes": handle_search_notes("").get("data", {}).get("notes", []),
                    "notifications": list_notifications(25),
                })

            if path == "/calendar":
                date_arg = qs.get("date", ["today"])[0]
                days_arg = int(qs.get("days", ["14"])[0] or "14")
                return self._send_json(200, handle_list_calendar_events(date_arg, days_arg).get("data", {"events": []}))

            if path == "/smarthome":
                perms = load_permissions()
                secrets = get_all_secrets_status()
                return self._send_json(200, {
                    "permitted": bool(perms.get("smarthome_control")),
                    "tuya_configured": bool(secrets.get("TUYA_ACCESS_ID", {}).get("configured") and secrets.get("TUYA_ACCESS_SECRET", {}).get("configured")),
                    "devices": handle_list_smart_devices().get("data", {}).get("devices", []),
                })

            if path == "/deskdive":
                return self._send_json(200, get_deskdive_status())

            if path == "/deskdive/logs":
                return self._send_json(200, get_deskdive_logs())

            if path == "/notifications/pending":
                return self._send_json(200, {"notifications": list_pending_native_notifications(10)})

            if path == "/chat/history":
                lim = int(qs.get("limit", ["40"])[0] or "40")
                return self._send_json(200, {"messages": handle_list_chat_messages(lim)})

            if path == "/memories":
                query = qs.get("q", [""])[0]
                hub = get_mcp_hub()
                if query.strip():
                    res = hub.execute("query_memory", {"text": query, "top_k": 10})
                    return self._send_json(200, res.get("data", {"results": []}))
                # Direct Chroma listing when no query specified
                try:
                    from mcp_servers.memory.server import collection
                    got = collection.get(limit=50, include=["documents", "metadatas"])
                    items = []
                    for mid, doc, meta in zip(got.get("ids", []), got.get("documents", []), got.get("metadatas", [])):
                        items.append({"id": mid, "text": doc, "metadata": meta or {}})
                    return self._send_json(200, {"results": items, "count": len(items)})
                except Exception as exc:
                    return self._send_json(200, {"results": [], "error": str(exc)})

            return self._send_json(404, {"error": f"Unknown GET endpoint: {path}"})
        except Exception as exc:
            logger.exception("GET handler error")
            return self._send_json(500, {"error": str(exc)})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/stt":
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length > 25 * 1024 * 1024:
                    return self._send_json(413, {"error": "Audio payload too large (max 25 MB)."})
                raw_audio = self.rfile.read(length) if length > 0 else b""
                ctype = str(self.headers.get("Content-Type") or "").lower()
                ext = ".wav" if "wav" in ctype else (".ogg" if "ogg" in ctype else (".mp3" if "mpeg" in ctype or "mp3" in ctype else ".webm"))
                return self._send_json(200, transcribe_audio_bytes(raw_audio, suffix=ext))

            body = self._read_body()

            if path == "/tts":
                try:
                    return self._send_json(200, synthesize_tts(str(body.get("text", ""))))
                except Exception as exc:
                    return self._send_json(500, {"error": str(exc)})

            if path == "/chat":
                out = _process_payload(body)
                if not out.get("requires_permission") and not out.get("requires_approval") and not out.get("error"):
                    prompt_txt = str(body.get("prompt", "")).strip()
                    approval_txt = str(body.get("approval", "")).strip()
                    if approval_txt:
                        handle_append_chat_message("user", "Approved" if approval_txt == "approved" else "Cancelled")
                    elif prompt_txt:
                        handle_append_chat_message("user", prompt_txt)
                    reply_txt = str(out.get("response") or "").strip()
                    if reply_txt:
                        llm_meta = out.get("llm_meta") or {}
                        lbl = f"{llm_meta.get('provider')}: {llm_meta.get('model')}" if llm_meta.get("model") else str(out.get("tool_name") or "")
                        handle_append_chat_message("assistant", reply_txt, lbl, out.get("duration_ms"))
                return self._send_json(200, out)

            if path == "/chat/history/clear":
                deleted = handle_clear_chat_messages()
                return self._send_json(200, {"ok": True, "deleted_count": deleted})

            if path == "/settings":
                updated = save_settings(body)
                if "telegram_enabled" in body:
                    if updated.get("telegram_enabled"):
                        telegram_bridge.start_if_configured()
                    else:
                        telegram_bridge.stop()
                return self._send_json(200, {"settings": updated, "active_llm": resolve_active_llm()})

            if path == "/secrets":
                updates = body.get("secrets", body)
                for k, v in updates.items():
                    if k in KNOWN_SECRET_KEYS:
                        if v is None or str(v).strip() == "":
                            delete_secret(k)
                        else:
                            save_secret(k, str(v))
                if updates.get("TELEGRAM_BOT_TOKEN"):
                    telegram_bridge.start_if_configured()
                return self._send_json(200, {"secrets": get_all_secrets_status(), "active_llm": resolve_active_llm()})

            if path == "/models/test":
                res = test_llm_connection(body.get("provider"), body.get("model"))
                return self._send_json(200, res)

            if path == "/models/ollama/pull":
                import re as _re
                model_name = str(body.get("model", "")).strip()
                if not model_name:
                    return self._send_json(400, {"error": "Model name required"})
                ollama_pull_jobs[model_name] = {"status": "pulling", "percent": 0, "detail": "Starting download via Ollama..."}

                def _pull():
                    try:
                        proc = subprocess.Popen(
                            ["ollama", "pull", model_name],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                        )
                        last_line = "Downloading..."
                        assert proc.stdout
                        for line in proc.stdout:
                            clean_l = line.strip()
                            if not clean_l:
                                continue
                            last_line = clean_l[-100:]
                            m_pct = _re.search(r"(\d{1,3})%", clean_l)
                            pct = int(m_pct.group(1)) if m_pct else ollama_pull_jobs[model_name].get("percent", 0)
                            ollama_pull_jobs[model_name] = {"status": "pulling", "percent": min(100, pct), "detail": last_line}
                        code = proc.wait(timeout=1800)
                        if code == 0:
                            ollama_pull_jobs[model_name] = {"status": "ready", "percent": 100, "detail": "Model installed and ready."}
                        else:
                            ollama_pull_jobs[model_name] = {"status": "error", "percent": 0, "detail": last_line}
                    except Exception as e:
                        ollama_pull_jobs[model_name] = {"status": "error", "percent": 0, "detail": str(e)}

                threading.Thread(target=_pull, daemon=True).start()
                return self._send_json(200, {"started": True, "model": model_name})

            if path == "/gmail/credentials":
                raw_json = body.get("raw_json")
                if raw_json:
                    parsed_creds = _extract_google_creds(json.loads(raw_json) if isinstance(raw_json, str) else raw_json)
                    cid = parsed_creds.get("client_id") or ""
                    csec = parsed_creds.get("client_secret") or ""
                    ruri = parsed_creds.get("redirect_uri") or "http://localhost:8080/oauth2callback"
                else:
                    cid = str(body.get("client_id", ""))
                    csec = str(body.get("client_secret", ""))
                    ruri = str(body.get("redirect_uri", "http://localhost:8080/oauth2callback"))
                if not cid:
                    return self._send_json(400, {"error": "Google OAuth Client ID is required."})
                save_gmail_client_credentials(cid, csec, ruri)
                return self._send_json(200, {"gmail": get_gmail_connection_status()})

            if path == "/gmail/connect":
                # Run browser OAuth flow cleanly
                token = connect_gmail()
                return self._send_json(200, {"connected": bool(token.get("access_token")), "gmail": get_gmail_connection_status()})

            if path == "/gmail/disconnect":
                revoke_gmail_token()
                return self._send_json(200, {"gmail": get_gmail_connection_status()})

            if path == "/mcps/add":
                servers = save_custom_mcp_server(body)
                hub = get_mcp_hub()
                custom_reg = hub.register_custom_tools_default_risk()
                return self._send_json(200, {"servers": servers, "tools": hub.discover_all(True), "custom_registry": custom_reg})

            if path == "/mcps/toggle":
                servers = toggle_mcp_server(str(body.get("id", "")), bool(body.get("enabled", True)))
                return self._send_json(200, {"servers": servers, "tools": get_mcp_hub().discover_all(True)})

            if path == "/mcps/delete":
                servers = delete_custom_mcp_server(str(body.get("id", "")))
                return self._send_json(200, {"servers": servers, "tools": get_mcp_hub().discover_all(True)})

            if path == "/mcps/tool-risk":
                # Allow customizing risk tier ONLY for user-added external MCP tools (never core built-ins)
                from orchestrator.mcp_hub import CUSTOM_TOOL_RISK_PATH
                from orchestrator.confirmation_gate import load_tool_registry
                tname = str(body.get("tool_name", "")).strip()
                risk = str(body.get("risk", "irreversible")).strip()
                if risk not in ("read_only", "reversible", "irreversible"):
                    return self._send_json(400, {"error": "Invalid risk tier"})
                core_reg_path = Path(__file__).resolve().parent.parent / "config" / "tool_registry.json"
                core_tools = json.loads(core_reg_path.read_text(encoding="utf-8"))
                if tname in core_tools:
                    return self._send_json(403, {"error": "Core built-in tool risk policies are locked for safety."})
                custom = {}
                if CUSTOM_TOOL_RISK_PATH.exists():
                    custom = json.loads(CUSTOM_TOOL_RISK_PATH.read_text(encoding="utf-8"))
                custom[tname] = {"risk": risk, "timeout_ms": 15000}
                CUSTOM_TOOL_RISK_PATH.write_text(json.dumps(custom, indent=2), encoding="utf-8")
                return self._send_json(200, {"tool_name": tname, "risk": risk, "registry": load_tool_registry()})

            if path == "/tasks/add":
                return self._send_json(200, handle_add_task(body.get("title", ""), body.get("due_at"), body.get("priority", "medium"), body.get("category", "general")))

            if path == "/tasks/complete":
                return self._send_json(200, handle_complete_task(body.get("id", "")))

            if path == "/tasks/delete":
                return self._send_json(200, handle_delete_task(body.get("id", "")))

            if path == "/reminders/add":
                return self._send_json(
                    200,
                    handle_schedule_reminder(
                        body.get("message", ""),
                        body.get("remind_at", "in 15 minutes"),
                        body.get("channel", "app"),
                        bool(body.get("auto_delete", False)),
                        str(body.get("recurrence", "none")),
                    ),
                )

            if path == "/reminders/snooze":
                return self._send_json(
                    200,
                    handle_snooze_reminder(body.get("id", ""), int(body.get("minutes", 10) or 10)),
                )

            if path == "/reminders/delete":
                return self._send_json(200, handle_delete_reminder(body.get("id", "")))

            if path == "/reminders/clear-fired":
                return self._send_json(200, handle_clear_fired_reminders())

            if path == "/calendar/add":
                return self._send_json(
                    200,
                    handle_create_calendar_event(
                        body.get("title", ""),
                        body.get("start_time", ""),
                        body.get("end_time"),
                        body.get("location", ""),
                        body.get("description", ""),
                    ),
                )

            if path == "/calendar/delete":
                return self._send_json(200, handle_delete_calendar_event(body.get("id", "")))

            if path == "/notes/add":
                return self._send_json(200, handle_save_note(body.get("title", ""), body.get("content", ""), body.get("tags", "")))

            if path == "/notifications/read":
                mark_notifications_read()
                return self._send_json(200, {"ok": True})

            if path == "/notifications/clear":
                deleted = clear_notifications()
                return self._send_json(200, {"ok": True, "deleted_count": deleted})

            if path == "/notifications/native-shown":
                mark_native_notifications_shown(body.get("ids", []))
                return self._send_json(200, {"ok": True})

            if path == "/memories/add":
                res = get_mcp_hub().execute("store_memory", {"text": body.get("text", ""), "metadata": body.get("metadata", {"source": "user_ui"})})
                return self._send_json(200, res)

            if path == "/memories/delete":
                mid = str(body.get("id", "")).strip()
                if mid:
                    from mcp_servers.memory.server import collection
                    collection.delete(ids=[mid])
                return self._send_json(200, {"deleted": mid})

            if path == "/permissions":
                perms = save_permissions(body, actor="user_ui")
                if "desktop_vision_control" in body:
                    try:
                        get_mcp_hub().discover_all(include_builtin_comms=False)
                    except Exception:
                        pass
                return self._send_json(200, {"permissions": perms, "audit": get_audit_log(25)})

            if path == "/permissions/admin":
                res = request_os_admin_elevation(str(body.get("reason", "Enable system-level PC diagnostics and authorized admin actions")))
                return self._send_json(200, res)

            if path == "/permissions/folders/add":
                perms = add_approved_folder(str(body.get("folder", "")))
                return self._send_json(200, {"permissions": perms, "audit": get_audit_log(25)})

            if path == "/permissions/folders/remove":
                perms = remove_approved_folder(str(body.get("folder", "")))
                return self._send_json(200, {"permissions": perms, "audit": get_audit_log(25)})

            if path == "/smarthome/control":
                perms = load_permissions()
                if not perms.get("smarthome_control"):
                    return self._send_json(403, {"error": "Smart Home permission is disabled. Enable it first."})
                cat = str(body.get("category", "light")).lower()
                dname = str(body.get("device_name", "") or body.get("id", ""))
                state_val = str(body.get("state", "on"))
                if cat == "light":
                    res = handle_control_smart_light(dname, state_val, body.get("brightness"), body.get("color", ""))
                elif cat == "fan":
                    res = handle_control_smart_fan(dname, state_val, body.get("speed"))
                else:
                    res = handle_control_smart_switch(dname, state_val)
                return self._send_json(200, res)

            if path == "/smarthome/sync":
                res = sync_tuya_devices()
                return self._send_json(200, res)

            if path == "/smarthome/device/add":
                res = add_manual_device(body)
                return self._send_json(200, res)

            if path == "/smarthome/device/delete":
                res = remove_smart_device(str(body.get("id", "")))
                return self._send_json(200, res)

            if path == "/deskdive/install":
                res = install_deskdive_binary()
                if res.get("ok") and load_permissions().get("desktop_vision_control"):
                    try:
                        get_mcp_hub().discover_all(include_builtin_comms=False)
                    except Exception:
                        pass
                return self._send_json(200, res)

            if path == "/deskdive/doctor":
                return self._send_json(200, run_deskdive_doctor())

            if path == "/deskdive/launch":
                return self._send_json(200, launch_deskdive_interactive())

            if path == "/deskdive/command":
                return self._send_json(200, send_deskdive_command(str(body.get("prompt", ""))))

            if path == "/deskdive/stop":
                res = stop_active_deskdive()
                try:
                    hub = get_mcp_hub()
                    if "session_stop" in hub._tool_to_server:
                        hub.execute("session_stop", {})
                except Exception:
                    pass
                return self._send_json(200, res)

            if path == "/deskdive/logs/clear":
                return self._send_json(200, clear_deskdive_logs())

            return self._send_json(404, {"error": f"Unknown POST endpoint: {path}"})
        except Exception as exc:
            logger.exception("POST handler error")
            return self._send_json(500, {"error": str(exc)})


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    pruned = prune_audio_cache()
    if pruned:
        logger.info(f"Pruned {pruned} old cached audio file(s).")
    scheduler.start()
    telegram_bridge.start_if_configured()

    server = ThreadingHTTPServer(("127.0.0.1", BACKEND_PORT), AtlasBackendHandler)
    print(f"[ATLAS_BACKEND]: Listening on http://127.0.0.1:{BACKEND_PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        scheduler.stop()
        telegram_bridge.stop()
        server.server_close()


if __name__ == "__main__":
    main()
