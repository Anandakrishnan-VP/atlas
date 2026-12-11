"""
ATLAS — Autonomous Reminder & Briefing Scheduler
Role: Polls due reminders in data/assistant.db and dispatches app notifications,
      Telegram alerts, or Twilio update calls (only when reminder specifically opted into call).
Depends on: sqlite3, threading, mcp_servers/assistant/server.py, orchestrator/mcp_hub.py
"""

import logging
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List

from mcp_servers.assistant.server import DB_PATH, get_conn, handle_get_daily_briefing
from orchestrator.config_manager import get_secret, load_settings
from orchestrator.mcp_hub import _execute_telegram_send, _execute_twilio_call

logger = logging.getLogger(__name__)


def _ensure_notifications_table() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                category TEXT DEFAULT 'reminder',
                is_read INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def push_notification(title: str, message: str, category: str = "reminder") -> Dict[str, Any]:
    _ensure_notifications_table()
    nid = f"notif_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO notifications (id, title, message, category, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (nid, title, message, category, now_iso),
        )
        conn.commit()
    return {"id": nid, "title": title, "message": message, "category": category, "is_read": 0, "created_at": now_iso}


def list_notifications(limit: int = 20) -> List[Dict[str, Any]]:
    _ensure_notifications_table()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def mark_notifications_read() -> None:
    _ensure_notifications_table()
    with get_conn() as conn:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")
        conn.commit()


class BackgroundScheduler:
    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_briefing_date: str | None = None
        self._notified_events: set = set()

    def start(self) -> None:
        _ensure_notifications_table()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="atlas-scheduler")
        self._thread.start()
        logger.info("Background reminder & briefing scheduler started.")

    def stop(self) -> None:
        self._stop_event.set()

    def _check_due_reminders(self) -> None:
        now_iso = datetime.now().isoformat(timespec="seconds")
        with get_conn() as conn:
            due = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND remind_at <= ?",
                (now_iso,),
            ).fetchall()

            for row in due:
                rem = dict(row)
                conn.execute(
                    "UPDATE reminders SET status = 'fired', fired_at = ? WHERE id = ?",
                    (now_iso, rem["id"]),
                )
                conn.commit()
                push_notification("Reminder Due", rem["message"], "reminder")
                channel = rem.get("channel", "app")
                if channel == "telegram" or (channel == "app" and get_secret("TELEGRAM_BOT_TOKEN") and get_secret("TELEGRAM_ALLOWED_USER_ID")):
                    _execute_telegram_send(f"⏰ Reminder: {rem['message']}")
                elif channel == "call":
                    _execute_twilio_call(f"Hello, this is ATLAS reminding you: {rem['message']}")

    def _check_daily_briefing(self) -> None:
        settings = load_settings()
        if not settings.get("briefing_enabled", True):
            return
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        target_hm = str(settings.get("daily_briefing_time", "08:30"))
        if self._last_briefing_date == today_str:
            return
        if now.strftime("%H:%M") == target_hm:
            self._last_briefing_date = today_str
            brief = handle_get_daily_briefing().get("data", {})
            tcount = brief.get("pending_tasks_count", 0)
            rcount = len(brief.get("upcoming_reminders", []))
            msg = f"{brief.get('greeting', 'Good morning')}! You have {tcount} pending task(s) and {rcount} upcoming reminder(s)."
            push_notification("Daily JARVIS Briefing", msg, "briefing")
            if get_secret("TELEGRAM_BOT_TOKEN") and get_secret("TELEGRAM_ALLOWED_USER_ID"):
                _execute_telegram_send(f"☀️ ATLAS Daily Briefing\n{msg}")

    def _check_upcoming_events(self) -> None:
        now = datetime.now()
        window_end = (now + timedelta(minutes=10)).isoformat(timespec="seconds")
        now_iso = now.isoformat(timespec="seconds")
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE start_at > ? AND start_at <= ?",
                (now_iso, window_end),
            ).fetchall()
            for row in rows:
                ev = dict(row)
                if ev["id"] in self._notified_events:
                    continue
                self._notified_events.add(ev["id"])
                msg = f"Upcoming event in <10 min: {ev['title']} ({ev['start_at'][11:16]})"
                push_notification("Calendar Event Soon", msg, "calendar")
                if get_secret("TELEGRAM_BOT_TOKEN") and get_secret("TELEGRAM_ALLOWED_USER_ID"):
                    _execute_telegram_send(f"📅 {msg}")

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._check_due_reminders()
                self._check_upcoming_events()
                self._check_daily_briefing()
            except Exception as exc:
                logger.debug(f"Scheduler cycle notice: {exc}")
            self._stop_event.wait(5.0)
