"""
ATLAS — Personal Assistant Core MCP Server
Role: Persistent SQLite personal tasks, scheduled reminders, quick notes, and daily briefings.
Tools: add_task, list_tasks, complete_task, delete_task, schedule_reminder,
       list_reminders, save_note, search_notes, get_daily_briefing
Depends on: sqlite3, json, datetime, os, sys
"""

import json
import os
import re
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    import psutil
except Exception:
    psutil = None

DEFAULT_DB_PATH = ROOT_DIR / "data" / "assistant.db"
DB_PATH = Path(os.environ.get("ATLAS_ASSISTANT_DB", str(DEFAULT_DB_PATH)))


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            priority TEXT DEFAULT 'medium',
            category TEXT DEFAULT 'general',
            due_at TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            completed_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id TEXT PRIMARY KEY,
            message TEXT NOT NULL,
            remind_at TEXT NOT NULL,
            channel TEXT DEFAULT 'app',
            status TEXT DEFAULT 'pending',
            auto_delete INTEGER DEFAULT 0,
            recurrence TEXT DEFAULT 'none',
            created_at TEXT NOT NULL,
            fired_at TEXT
        )
        """
    )
    rem_cols = {r[1] for r in conn.execute("PRAGMA table_info(reminders)").fetchall()}
    if "auto_delete" not in rem_cols:
        conn.execute("ALTER TABLE reminders ADD COLUMN auto_delete INTEGER DEFAULT 0")
    if "recurrence" not in rem_cols:
        conn.execute("ALTER TABLE reminders ADD COLUMN recurrence TEXT DEFAULT 'none'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            label TEXT DEFAULT '',
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            location TEXT DEFAULT '',
            description TEXT DEFAULT '',
            source TEXT DEFAULT 'local',
            google_event_id TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _parse_time_expr(expr: str) -> str:
    """Parses ISO strings, HH:MM, or relative expressions like 'in 15 minutes' / '+2h'."""
    now = datetime.now()
    clean = (expr or "").strip()
    if not clean:
        return (now + timedelta(minutes=15)).isoformat(timespec="seconds")

    # Direct ISO parse
    try:
        dt = datetime.fromisoformat(clean.replace("Z", ""))
        return dt.isoformat(timespec="seconds")
    except ValueError:
        pass

    # Relative patterns: "in 10m", "in 2 hours", "+30m"
    m = re.search(r"(?:in\s+|\+)?(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\b", clean, re.I)
    if m:
        amt = int(m.group(1))
        unit = m.group(2).lower()
        if unit.startswith("s"):
            return (now + timedelta(seconds=amt)).isoformat(timespec="seconds")
        if unit.startswith("m"):
            return (now + timedelta(minutes=amt)).isoformat(timespec="seconds")
        if unit.startswith("h"):
            return (now + timedelta(hours=amt)).isoformat(timespec="seconds")
        if unit.startswith("d"):
            return (now + timedelta(days=amt)).isoformat(timespec="seconds")

    # HH:MM today or tomorrow
    hm = re.match(r"^(\d{1,2}):(\d{2})$", clean)
    if hm:
        hour, minute = int(hm.group(1)), int(hm.group(2))
        target = now.replace(hour=min(23, hour), minute=min(59, minute), second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target.isoformat(timespec="seconds")

    return (now + timedelta(minutes=15)).isoformat(timespec="seconds")


def _parse_calendar_datetime(expr: str, default_hour: int = 9) -> datetime:
    """Parses human schedule strings like 'today 4pm', 'tomorrow 10:30', '2026-12-12 14:00', or ISO."""
    now = datetime.now()
    clean = (expr or "").strip()
    if not clean:
        return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)

    try:
        return datetime.fromisoformat(clean.replace("Z", "").split("+")[0])
    except ValueError:
        pass

    # Relative ("in 2 hours", "in 30 minutes")
    if re.search(r"^(?:in\s+|\+)\d+", clean, re.I):
        return datetime.fromisoformat(_parse_time_expr(clean))

    low = clean.lower()
    base_date = now.date()
    if "tomorrow" in low:
        base_date = (now + timedelta(days=1)).date()
    elif "today" in low:
        base_date = now.date()
    else:
        dm = re.search(r"(\d{4}-\d{2}-\d{2})", clean)
        if dm:
            base_date = datetime.strptime(dm.group(1), "%Y-%m-%d").date()

    # Extract time: 16:30, 4pm, 4:30 pm
    tm = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.sub(r"\d{4}-\d{2}-\d{2}", "", low))
    hour = default_hour
    minute = 0
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        ampm = tm.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    return datetime.combine(base_date, datetime.min.time()).replace(hour=min(23, hour), minute=min(59, minute))


def _google_calendar_request(method: str, url: str, body: Optional[dict] = None) -> Optional[dict]:
    """Optional Google Calendar sync using stored OAuth token + silent token refresh."""
    try:
        from orchestrator.auth.gmail_auth import get_stored_gmail_token, refresh_google_token
        import urllib.request
        import urllib.error

        token = get_stored_gmail_token()
        if not isinstance(token, dict) or not token.get("access_token"):
            return None

        def _do(tok: str) -> dict:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {tok}")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read().decode("utf-8").strip()
                return json.loads(raw) if raw else {"ok": True}

        try:
            return _do(token["access_token"])
        except urllib.error.HTTPError as he:
            if he.code == 401 and token.get("refresh_token"):
                refreshed = refresh_google_token()
                if refreshed and refreshed.get("access_token"):
                    return _do(refreshed["access_token"])
            return None
    except Exception:
        return None


def handle_create_calendar_event(
    title: str,
    start_time: str,
    end_time: Optional[str] = None,
    location: str = "",
    description: str = "",
) -> Dict[str, Any]:
    if not title or not title.strip():
        return {"status": "error", "reason": "invalid_input", "message": "Event title is required.", "retryable": False}

    start_dt = _parse_calendar_datetime(start_time)
    end_dt = _parse_calendar_datetime(end_time) if end_time else (start_dt + timedelta(hours=1))
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(hours=1)

    evt_id = f"evt_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = end_dt.isoformat(timespec="seconds")

    # Optional Google Calendar write if connected with calendar scope
    g_id = ""
    g_res = _google_calendar_request(
        "POST",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        {
            "summary": title.strip(),
            "location": (location or "").strip(),
            "description": (description or "").strip(),
            "start": {"dateTime": start_dt.astimezone().isoformat()},
            "end": {"dateTime": end_dt.astimezone().isoformat()},
        },
    )
    if isinstance(g_res, dict) and g_res.get("id"):
        g_id = str(g_res["id"])

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO events (id, title, start_at, end_at, location, description, source, google_event_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                evt_id,
                title.strip(),
                start_iso,
                end_iso,
                (location or "").strip(),
                (description or "").strip(),
                "local+google" if g_id else "local",
                g_id,
                now_iso,
            ),
        )
        conn.commit()

    return {
        "status": "success",
        "data": {
            "id": evt_id,
            "title": title.strip(),
            "start_at": start_iso,
            "end_at": end_iso,
            "location": (location or "").strip(),
            "synced_google": bool(g_id),
        },
    }


def handle_list_calendar_events(date: str = "today", days: int = 7) -> Dict[str, Any]:
    now = datetime.now()
    low = (date or "today").strip().lower()
    if low == "tomorrow":
        range_start = datetime.combine((now + timedelta(days=1)).date(), datetime.min.time())
        span = 1
    elif low == "today":
        range_start = datetime.combine(now.date(), datetime.min.time())
        span = max(1, min(int(days or 7), 30))
    else:
        try:
            parsed_d = datetime.fromisoformat(low[:10]).date()
            range_start = datetime.combine(parsed_d, datetime.min.time())
        except Exception:
            range_start = datetime.combine(now.date(), datetime.min.time())
        span = max(1, min(int(days or 7), 30))

    range_end = range_start + timedelta(days=span)
    s_iso = range_start.isoformat(timespec="seconds")
    e_iso = range_end.isoformat(timespec="seconds")

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE start_at >= ? AND start_at < ? ORDER BY start_at ASC",
            (s_iso, e_iso),
        ).fetchall()
        events = [dict(r) for r in rows]

    known_g_ids = {ev.get("google_event_id") for ev in events if ev.get("google_event_id")}

    # Merge any Google Calendar events not created locally
    import urllib.parse
    t_min = urllib.parse.quote(range_start.astimezone().isoformat())
    t_max = urllib.parse.quote(range_end.astimezone().isoformat())
    g_data = _google_calendar_request(
        "GET",
        f"https://www.googleapis.com/calendar/v3/calendars/primary/events?timeMin={t_min}&timeMax={t_max}&singleEvents=true&orderBy=startTime&maxResults=20",
    )
    if isinstance(g_data, dict) and isinstance(g_data.get("items"), list):
        for item in g_data["items"]:
            gid = item.get("id", "")
            if gid in known_g_ids:
                continue
            st = (item.get("start") or {}).get("dateTime") or (item.get("start") or {}).get("date") or ""
            en = (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date") or ""
            events.append({
                "id": f"gcal_{gid}",
                "title": item.get("summary", "(Untitled event)"),
                "start_at": st[:19],
                "end_at": en[:19],
                "location": item.get("location", ""),
                "description": item.get("description", ""),
                "source": "google_calendar",
                "google_event_id": gid,
            })

    events.sort(key=lambda e: e.get("start_at", ""))
    return {"status": "success", "data": {"events": events, "count": len(events), "range_start": s_iso, "range_end": e_iso}}


def handle_delete_calendar_event(event_id: str) -> Dict[str, Any]:
    eid = (event_id or "").strip()
    if not eid:
        return {"status": "error", "reason": "invalid_input", "message": "Missing event_id.", "retryable": False}

    if eid.startswith("gcal_"):
        gid = eid[5:]
        _google_calendar_request("DELETE", f"https://www.googleapis.com/calendar/v3/calendars/primary/events/{gid}")
        return {"status": "success", "data": {"event_id": eid, "status": "deleted"}}

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ? OR lower(title) = lower(?)", (eid, eid)).fetchone()
        if not row:
            return {"status": "error", "reason": "not_found", "message": f"Event '{eid}' not found.", "retryable": False}
        ev = dict(row)
        if ev.get("google_event_id"):
            _google_calendar_request(
                "DELETE",
                f"https://www.googleapis.com/calendar/v3/calendars/primary/events/{ev['google_event_id']}",
            )
        conn.execute("DELETE FROM events WHERE id = ?", (ev["id"],))
        conn.commit()
    return {"status": "success", "data": {"event_id": ev["id"], "title": ev["title"], "status": "deleted"}}


def handle_add_task(title: str, due_at: Optional[str] = None, priority: str = "medium", category: str = "general") -> Dict[str, Any]:
    if not title or not title.strip():
        return {"status": "error", "reason": "invalid_input", "message": "Task title cannot be empty.", "retryable": False}

    task_id = f"task_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    clean_due = _parse_time_expr(due_at) if due_at else None
    prio = priority.lower() if priority and priority.lower() in ("low", "medium", "high", "urgent") else "medium"

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO tasks (id, title, priority, category, due_at, status, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (task_id, title.strip(), prio, (category or "general").strip(), clean_due, now_iso),
        )
        conn.commit()

    return {
        "status": "success",
        "data": {
            "id": task_id,
            "title": title.strip(),
            "priority": prio,
            "category": (category or "general").strip(),
            "due_at": clean_due,
            "status": "pending",
        },
    }


def handle_list_tasks(status: str = "pending") -> Dict[str, Any]:
    with get_conn() as conn:
        if status and status != "all":
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tasks ORDER BY status DESC, created_at DESC").fetchall()
        tasks = [dict(r) for r in rows]
    return {"status": "success", "data": {"tasks": tasks, "count": len(tasks)}}


def handle_complete_task(task_id: str) -> Dict[str, Any]:
    if not task_id or not task_id.strip():
        return {"status": "error", "reason": "invalid_input", "message": "Missing task_id.", "retryable": False}
    now_iso = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'completed', completed_at = ? WHERE id = ? OR lower(title) = lower(?)",
            (now_iso, task_id.strip(), task_id.strip()),
        )
        conn.commit()
        if cur.rowcount == 0:
            return {"status": "error", "reason": "not_found", "message": f"Task '{task_id}' not found.", "retryable": False}
    return {"status": "success", "data": {"task_id": task_id.strip(), "status": "completed", "completed_at": now_iso}}


def handle_delete_task(task_id: str) -> Dict[str, Any]:
    if not task_id or not task_id.strip():
        return {"status": "error", "reason": "invalid_input", "message": "Missing task_id.", "retryable": False}
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id.strip(),))
        conn.commit()
        if cur.rowcount == 0:
            return {"status": "error", "reason": "not_found", "message": f"Task '{task_id}' not found.", "retryable": False}
    return {"status": "success", "data": {"task_id": task_id.strip(), "status": "deleted"}}


def handle_schedule_reminder(
    message: str,
    remind_at: str = "in 15 minutes",
    channel: str = "app",
    auto_delete: bool = False,
    recurrence: str = "none",
) -> Dict[str, Any]:
    if not message or not message.strip():
        return {"status": "error", "reason": "invalid_input", "message": "Reminder message cannot be empty.", "retryable": False}

    rem_id = f"rem_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    target_iso = _parse_time_expr(remind_at)
    clean_channel = channel if channel in ("app", "telegram", "call", "voice") else "app"
    clean_rec = str(recurrence or "none").strip().lower()
    if clean_rec not in ("none", "daily", "weekdays"):
        clean_rec = "none"
    auto_del_int = 1 if (auto_delete and clean_rec == "none") else 0

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO reminders (id, message, remind_at, channel, status, auto_delete, recurrence, created_at) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
            (rem_id, message.strip(), target_iso, clean_channel, auto_del_int, clean_rec, now_iso),
        )
        conn.commit()

    return {
        "status": "success",
        "data": {
            "id": rem_id,
            "message": message.strip(),
            "remind_at": target_iso,
            "channel": clean_channel,
            "status": "pending",
            "auto_delete": bool(auto_del_int),
            "recurrence": clean_rec,
        },
    }


def handle_snooze_reminder(reminder_id: str, minutes: int = 10) -> Dict[str, Any]:
    rid = (reminder_id or "").strip()
    if not rid:
        return {"status": "error", "reason": "invalid_input", "message": "Missing reminder_id.", "retryable": False}
    snooze_mins = max(1, min(int(minutes or 10), 1440))
    now = datetime.now()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? OR lower(message) = lower(?)",
            (rid, rid),
        ).fetchone()
        if not row:
            return {"status": "error", "reason": "not_found", "message": f"Reminder '{rid}' not found.", "retryable": False}
        rem = dict(row)
        try:
            current_dt = datetime.fromisoformat(str(rem["remind_at"]).replace("Z", ""))
        except Exception:
            current_dt = now
        base_dt = max(now, current_dt)
        new_iso = (base_dt + timedelta(minutes=snooze_mins)).isoformat(timespec="seconds")
        conn.execute(
            "UPDATE reminders SET remind_at = ?, status = 'pending', fired_at = NULL WHERE id = ?",
            (new_iso, rem["id"]),
        )
        conn.commit()
    return {
        "status": "success",
        "data": {
            "reminder_id": rem["id"],
            "message": rem["message"],
            "remind_at": new_iso,
            "snoozed_minutes": snooze_mins,
            "status": "pending",
        },
    }


def handle_append_chat_message(
    role: str,
    content: str,
    label: str = "",
    duration_ms: Optional[int] = None,
) -> Dict[str, Any]:
    clean_role = role if role in ("user", "assistant", "alert") else "assistant"
    clean_content = str(content or "").strip()
    if not clean_content:
        return {"ok": False}
    mid = f"msg_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now().isoformat(timespec="microseconds")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO chat_messages (id, role, content, label, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (mid, clean_role, clean_content[:8000], str(label or "")[:120], duration_ms, now_iso),
        )
        # Keep the last 200 messages cleanly bounded
        conn.execute(
            "DELETE FROM chat_messages WHERE id NOT IN (SELECT id FROM chat_messages ORDER BY created_at DESC LIMIT 200)"
        )
        conn.commit()
    return {"ok": True, "id": mid, "created_at": now_iso}


def handle_list_chat_messages(limit: int = 40) -> List[Dict[str, Any]]:
    cap = max(1, min(int(limit or 40), 200))
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM chat_messages ORDER BY created_at DESC LIMIT ?",
            (cap,),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def handle_clear_chat_messages() -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM chat_messages")
        conn.commit()
        return cur.rowcount


def handle_delete_reminder(reminder_id: str) -> Dict[str, Any]:
    rid = (reminder_id or "").strip()
    if not rid:
        return {"status": "error", "reason": "invalid_input", "message": "Missing reminder_id.", "retryable": False}
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? OR lower(message) = lower(?)",
            (rid, rid),
        ).fetchone()
        if not row:
            return {"status": "error", "reason": "not_found", "message": f"Reminder '{rid}' not found.", "retryable": False}
        rem = dict(row)
        conn.execute("DELETE FROM reminders WHERE id = ?", (rem["id"],))
        conn.commit()
    return {"status": "success", "data": {"reminder_id": rem["id"], "message": rem["message"], "status": "deleted"}}


def handle_clear_fired_reminders() -> Dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM reminders WHERE status = 'fired'")
        conn.commit()
        count = cur.rowcount
    return {"status": "success", "data": {"deleted_count": count, "status": "cleared"}}


def handle_list_reminders(include_fired: bool = False) -> Dict[str, Any]:
    with get_conn() as conn:
        if include_fired:
            rows = conn.execute("SELECT * FROM reminders ORDER BY remind_at ASC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC").fetchall()
        reminders = [dict(r) for r in rows]
    return {"status": "success", "data": {"reminders": reminders, "count": len(reminders)}}


def handle_save_note(title: str, content: str, tags: str = "") -> Dict[str, Any]:
    if not title or not content:
        return {"status": "error", "reason": "invalid_input", "message": "Both title and content are required for notes.", "retryable": False}
    note_id = f"note_{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO notes (id, title, content, tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (note_id, title.strip(), content.strip(), (tags or "").strip(), now_iso, now_iso),
        )
        conn.commit()
    return {"status": "success", "data": {"id": note_id, "title": title.strip(), "tags": tags, "created_at": now_iso}}


def handle_search_notes(query: str = "") -> Dict[str, Any]:
    q = f"%{(query or '').strip()}%"
    with get_conn() as conn:
        if not query or not query.strip():
            rows = conn.execute("SELECT * FROM notes ORDER BY updated_at DESC LIMIT 20").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? ORDER BY updated_at DESC LIMIT 20",
                (q, q, q),
            ).fetchall()
        notes = [dict(r) for r in rows]
    return {"status": "success", "data": {"notes": notes, "count": len(notes)}}


def handle_get_daily_briefing() -> Dict[str, Any]:
    now = datetime.now()
    today_start = datetime.combine(now.date(), datetime.min.time()).isoformat(timespec="seconds")
    today_end = (datetime.combine(now.date(), datetime.min.time()) + timedelta(days=1)).isoformat(timespec="seconds")
    with get_conn() as conn:
        pending_tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE status = 'pending' ORDER BY created_at DESC LIMIT 10").fetchall()]
        pending_reminders = [dict(r) for r in conn.execute("SELECT * FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC LIMIT 10").fetchall()]
        recent_notes = [dict(r) for r in conn.execute("SELECT id, title, tags, updated_at FROM notes ORDER BY updated_at DESC LIMIT 5").fetchall()]
        today_events = handle_list_calendar_events("today", days=1).get("data", {}).get("events", [])

    sys_info: Dict[str, Any] = {}
    if psutil is not None:
        vm = psutil.virtual_memory()
        sys_info = {
            "cpu_percent": psutil.cpu_percent(interval=0.1),
            "memory_used_percent": vm.percent,
        }

    return {
        "status": "success",
        "data": {
            "timestamp": now.isoformat(timespec="seconds"),
            "greeting": "Good morning" if now.hour < 12 else ("Good afternoon" if now.hour < 18 else "Good evening"),
            "pending_tasks_count": len(pending_tasks),
            "pending_tasks": pending_tasks,
            "upcoming_reminders": pending_reminders,
            "today_events_count": len(today_events),
            "today_events": today_events,
            "recent_notes": recent_notes,
            "system": sys_info,
        },
    }


TOOLS_SCHEMA = [
    {
        "name": "add_task",
        "description": "Adds a personal task or to-do item with optional due time, priority (low/medium/high/urgent), and category.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short task title."},
                "due_at": {"type": "string", "description": "Optional due time (e.g. '17:00', 'in 2 hours', or ISO date)."},
                "priority": {"type": "string", "description": "low | medium | high | urgent"},
                "category": {"type": "string", "description": "Optional category (work, personal, study)."},
            },
            "required": ["title"],
        },
    },
    {
        "name": "list_tasks",
        "description": "Lists personal tasks filtered by status ('pending', 'completed', or 'all').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Filter by status: pending | completed | all"},
            },
        },
    },
    {
        "name": "complete_task",
        "description": "Marks a task as completed by task_id or exact title.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID (e.g. task_1234abcd) or exact title."},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "delete_task",
        "description": "Permanently deletes a task by task_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID to delete permanently."},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "schedule_reminder",
        "description": "Schedules a timed reminder or proactive check-in (e.g. 'in 15 minutes', '18:30', or ISO timestamp).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Reminder message to alert the user with."},
                "remind_at": {"type": "string", "description": "When to fire (e.g. 'in 15 minutes', '08:30', or ISO string)."},
                "channel": {"type": "string", "description": "Notification channel: app | telegram | voice | call"},
                "auto_delete": {"type": "boolean", "description": "If true, automatically delete this reminder right after it fires."},
                "recurrence": {"type": "string", "description": "Optional repeat cadence: none | daily | weekdays"},
            },
            "required": ["message", "remind_at"],
        },
    },
    {
        "name": "snooze_reminder",
        "description": "Snoozes a reminder forward by a number of minutes (default 10).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reminder_id": {"type": "string", "description": "Reminder ID (e.g. rem_1234abcd) or exact reminder text."},
                "minutes": {"type": "integer", "description": "Minutes to snooze forward (default 10)."},
            },
            "required": ["reminder_id"],
        },
    },
    {
        "name": "list_reminders",
        "description": "Lists upcoming or fired reminders.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_fired": {"type": "boolean", "description": "Whether to include completed/fired reminders."},
            },
        },
    },
    {
        "name": "delete_reminder",
        "description": "Permanently deletes a reminder by reminder_id or exact message.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reminder_id": {"type": "string", "description": "Reminder ID (e.g. rem_1234abcd) or exact reminder text."},
            },
            "required": ["reminder_id"],
        },
    },
    {
        "name": "clear_fired_reminders",
        "description": "Permanently deletes all reminders that have already fired.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "save_note",
        "description": "Saves a structured personal note or summary for future reference.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Title of the note."},
                "content": {"type": "string", "description": "Full text content of the note."},
                "tags": {"type": "string", "description": "Comma-separated tags."},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "search_notes",
        "description": "Searches saved notes by keyword or tag (empty query lists recent notes).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keyword or empty to list recent notes."},
            },
        },
    },
    {
        "name": "get_daily_briefing",
        "description": "Generates a morning/daily briefing containing today's schedule events, pending tasks, upcoming reminders, and system status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_calendar_events",
        "description": "Lists scheduled calendar events from local schedule and connected Google Calendar.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "'today', 'tomorrow', or YYYY-MM-DD"},
                "days": {"type": "number", "description": "Number of days to inspect (default 7)."},
            },
        },
    },
    {
        "name": "create_calendar_event",
        "description": "Schedules a new calendar event (and syncs to Google Calendar if connected).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Event title."},
                "start_time": {"type": "string", "description": "Start time, e.g. 'today 4pm', 'tomorrow 10:30', or ISO timestamp."},
                "end_time": {"type": "string", "description": "Optional end time (defaults to 1 hour after start)."},
                "location": {"type": "string", "description": "Optional location or meeting link."},
                "description": {"type": "string", "description": "Optional notes."},
            },
            "required": ["title", "start_time"],
        },
    },
    {
        "name": "delete_calendar_event",
        "description": "Deletes a scheduled calendar event by event_id or title (confirmation-gated).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "Event ID (e.g. evt_1234abcd) or exact event title."},
            },
            "required": ["event_id"],
        },
    },
]


def dispatch_tool(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if tool_name == "add_task":
        return handle_add_task(args.get("title", ""), args.get("due_at"), args.get("priority", "medium"), args.get("category", "general"))
    if tool_name == "list_tasks":
        return handle_list_tasks(args.get("status", "pending"))
    if tool_name == "complete_task":
        return handle_complete_task(args.get("task_id", ""))
    if tool_name == "delete_task":
        return handle_delete_task(args.get("task_id", ""))
    if tool_name == "schedule_reminder":
        return handle_schedule_reminder(
            args.get("message", ""),
            args.get("remind_at", "in 15 minutes"),
            args.get("channel", "app"),
            bool(args.get("auto_delete", False)),
            str(args.get("recurrence", "none")),
        )
    if tool_name == "snooze_reminder":
        return handle_snooze_reminder(args.get("reminder_id", ""), int(args.get("minutes", 10) or 10))
    if tool_name == "list_reminders":
        return handle_list_reminders(bool(args.get("include_fired", False)))
    if tool_name == "delete_reminder":
        return handle_delete_reminder(args.get("reminder_id", ""))
    if tool_name == "clear_fired_reminders":
        return handle_clear_fired_reminders()
    if tool_name == "save_note":
        return handle_save_note(args.get("title", ""), args.get("content", ""), args.get("tags", ""))
    if tool_name == "search_notes":
        return handle_search_notes(args.get("query", ""))
    if tool_name == "get_daily_briefing":
        return handle_get_daily_briefing()
    if tool_name == "list_calendar_events":
        return handle_list_calendar_events(args.get("date", "today"), int(args.get("days", 7)))
    if tool_name == "create_calendar_event":
        return handle_create_calendar_event(args.get("title", ""), args.get("start_time", ""), args.get("end_time"), args.get("location", ""), args.get("description", ""))
    if tool_name == "delete_calendar_event":
        return handle_delete_calendar_event(args.get("event_id", ""))
    return {"status": "error", "reason": "not_found", "message": f"Tool '{tool_name}' not found on assistant server.", "retryable": False}


def main() -> None:
    sys.stderr.write(f"[ASSISTANT]: Personal Assistant MCP server active at {DB_PATH}\n")
    sys.stderr.flush()
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line_str = line.strip()
        if not line_str:
            continue
        try:
            req = json.loads(line_str)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "atlas-assistant-server", "version": "1.0.0"},
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "tools/call":
            params = req.get("params", {})
            res = dispatch_tool(params.get("name", ""), params.get("arguments", {}) or {})
            is_error = res.get("status") == "error"
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res)}],
                    "isError": is_error,
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
