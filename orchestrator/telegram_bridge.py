"""
ATLAS — Telegram Remote Messaging & Approval Gateway
Role: Lets users text ATLAS from Telegram on their phone, assign multi-step tasks,
      and click inline Approve/Deny buttons when Confirmation Gate intercepts an action.
Depends on: httpx, orchestrator/graph.py, orchestrator/config_manager.py
"""

import logging
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional
import httpx

from orchestrator.config_manager import get_secret, load_settings, save_secret
from orchestrator.graph import run_agent

logger = logging.getLogger(__name__)


class TelegramBridge:
    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._offset = 0
        self._pending_gates: Dict[str, Dict[str, Any]] = {}
        self.status_message = "Idle"
        self.last_error = ""
        self.last_update_at = ""
        self.last_event = ""

    @staticmethod
    def _sanitize_error(exc: Exception) -> str:
        msg = str(exc or type(exc).__name__)
        # Never expose Telegram Bot Token URLs in status/API responses
        msg = re.sub(r"/bot[^/\s'\"?]+", "/bot<REDACTED>", msg)
        return msg.splitlines()[0][:180]

    def start_if_configured(self) -> bool:
        settings = load_settings()
        token = get_secret("TELEGRAM_BOT_TOKEN")
        if not settings.get("telegram_enabled") or not token:
            self.status_message = "Disabled or unconfigured"
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="atlas-telegram")
        self._thread.start()
        self.status_message = "Polling active"
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self.status_message = "Stopped"

    def _api(self, token: str, method: str, payload: Optional[dict] = None) -> dict:
        with httpx.Client(timeout=25.0) as client:
            r = client.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {})
            r.raise_for_status()
            return r.json()

    def _handle_text_message(self, token: str, chat_id: str, user_id: str, text: str) -> None:
        self.last_update_at = datetime.now().isoformat(timespec="seconds")
        self.last_event = f"Message from chat {chat_id}: {text.strip()[:40]}"
        allowed = get_secret("TELEGRAM_ALLOWED_USER_ID")
        # Auto-pair first user if no allow-ID was manually filled yet
        if not allowed:
            try:
                save_secret("TELEGRAM_ALLOWED_USER_ID", str(chat_id))
            except Exception as exc:
                self.last_error = f"Could not save chat ID: {self._sanitize_error(exc)}"
                logger.warning(self.last_error)
            allowed = str(chat_id)
        if str(chat_id) != str(allowed) and str(user_id) != str(allowed):
            self.last_event = f"Ignored message from unauthorized chat {chat_id}"
            return

        cmd = text.strip().lower().split("@", 1)[0]
        if cmd in ("/start", "/help", "start", "help"):
            self._api(token, "sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "🤖 ATLAS Remote Interface Connected!\n"
                    "Send any task, question, email draft request, or reminder.\n"
                    "Irreversible actions will ask your approval right here."
                ),
            })
            self.last_error = ""
            return

        res = run_agent(text)
        gate_res = res.get("gate_result") or {}
        if gate_res.get("requires_user_action"):
            gate_id = uuid.uuid4().hex[:8]
            self._pending_gates[gate_id] = {
                "prompt": text,
                "current_tool_call": res.get("current_tool_call"),
                "current_draft": res.get("current_draft"),
            }
            tool_name = (res.get("current_tool_call") or {}).get("name", "action")
            args = (res.get("current_tool_call") or {}).get("args", {})
            self._api(token, "sendMessage", {
                "chat_id": chat_id,
                "text": f"⚠️ Confirmation Gate Approval Needed\nTool: {tool_name}\nArgs: {args}",
                "reply_markup": {
                    "inline_keyboard": [[
                        {"text": "✅ Approve", "callback_data": f"approve:{gate_id}"},
                        {"text": "❌ Deny", "callback_data": f"deny:{gate_id}"},
                    ]]
                },
            })
            return

        reply_text = res["messages"][-1]["content"] if res.get("messages") else "Done."
        self._api(token, "sendMessage", {"chat_id": chat_id, "text": reply_text[:4000]})

    def _handle_callback(self, token: str, cb: dict) -> None:
        cb_id = cb.get("id")
        data = cb.get("data", "")
        chat_id = str(cb.get("message", {}).get("chat", {}).get("id", ""))
        if ":" not in data:
            return
        decision_verb, gate_id = data.split(":", 1)
        ctx = self._pending_gates.pop(gate_id, None)
        self._api(token, "answerCallbackQuery", {"callback_query_id": cb_id})
        if not ctx:
            self._api(token, "sendMessage", {"chat_id": chat_id, "text": "Approval request expired or already handled."})
            return
        approval = "approved" if decision_verb == "approve" else "denied"
        res = run_agent(
            ctx["prompt"],
            user_approval=approval,
            current_tool_call=ctx["current_tool_call"],
            current_draft=ctx["current_draft"],
        )
        reply = res["messages"][-1]["content"] if res.get("messages") else "Resolved."
        self._api(token, "sendMessage", {"chat_id": chat_id, "text": f"{'✅' if approval == 'approved' else '❌'} {reply[:3900]}"})

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            token = get_secret("TELEGRAM_BOT_TOKEN")
            if not token:
                time.sleep(5)
                continue
            try:
                updates = self._api(token, "getUpdates", {"offset": self._offset, "timeout": 15}).get("result", [])
                for upd in updates:
                    self._offset = max(self._offset, upd["update_id"] + 1)
                    if "message" in upd and upd["message"].get("text"):
                        msg = upd["message"]
                        self._handle_text_message(
                            token,
                            str(msg["chat"]["id"]),
                            str(msg.get("from", {}).get("id", "")),
                            msg["text"],
                        )
                    elif "callback_query" in upd:
                        self._handle_callback(token, upd["callback_query"])
            except Exception as exc:
                safe_err = self._sanitize_error(exc)
                self.last_error = safe_err
                self.status_message = f"Retrying ({safe_err})"
                logger.warning(f"Telegram poll error: {safe_err}")
                time.sleep(4)
            else:
                self.status_message = "Polling active"
