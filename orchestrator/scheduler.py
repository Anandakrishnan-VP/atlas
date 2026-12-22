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
                native_sent INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(notifications)").fetchall()}
        if "native_sent" not in cols:
            conn.execute("ALTER TABLE notifications ADD COLUMN native_sent INTEGER DEFAULT 1")
        conn.commit()


def push_notification(title: str, message: str, category: str = "reminder") -> Dict[str, Any]:
    _ensure_notifications_table()
    nid = f"notif_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO notifications (id, title, message, category, is_read, native_sent, created_at) VALUES (?, ?, ?, ?, 0, 0, ?)",
            (nid, title, message, category, now_iso),
        )
        conn.commit()
    return {
        "id": nid,
        "title": title,
        "message": message,
        "category": category,
        "is_read": 0,
        "native_sent": 0,
        "created_at": now_iso,
    }


def list_pending_native_notifications(limit: int = 10) -> List[Dict[str, Any]]:
    _ensure_notifications_table()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE native_sent = 0 ORDER BY created_at ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_native_notifications_shown(ids: List[str]) -> None:
    clean_ids = [str(i).strip() for i in (ids or []) if str(i).strip()]
    if not clean_ids:
        return
    _ensure_notifications_table()
    placeholders = ",".join("?" for _ in clean_ids)
    with get_conn() as conn:
        conn.execute(f"UPDATE notifications SET native_sent = 1 WHERE id IN ({placeholders})", clean_ids)
        conn.commit()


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


def clear_notifications() -> int:
    _ensure_notifications_table()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM notifications")
        conn.commit()
        return cur.rowcount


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

    @staticmethod
    def _next_recurrence_iso(current_iso: str, recurrence: str) -> str:
        now = datetime.now()
        try:
            dt = datetime.fromisoformat(str(current_iso).replace("Z", ""))
        except Exception:
            dt = now
        step_target = dt
        while step_target <= now:
            step_target += timedelta(days=1)
            if recurrence == "weekdays":
                while step_target.weekday() >= 5:  # 5=Sat, 6=Sun
                    step_target += timedelta(days=1)
        return step_target.isoformat(timespec="seconds")

    def _check_due_reminders(self) -> None:
        now_iso = datetime.now().isoformat(timespec="seconds")
        auto_delete_global = bool(load_settings().get("auto_delete_fired_reminders", False))
        with get_conn() as conn:
            due = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND remind_at <= ?",
                (now_iso,),
            ).fetchall()

            for row in due:
                rem = dict(row)
                recurrence = str(rem.get("recurrence") or "none").strip().lower()
                if recurrence in ("daily", "weekdays"):
                    next_iso = self._next_recurrence_iso(rem["remind_at"], recurrence)
                    conn.execute(
                        "UPDATE reminders SET remind_at = ?, fired_at = ?, status = 'pending' WHERE id = ?",
                        (next_iso, now_iso, rem["id"]),
                    )
                elif rem.get("auto_delete") or auto_delete_global:
                    conn.execute("DELETE FROM reminders WHERE id = ?", (rem["id"],))
                else:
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
