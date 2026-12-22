"""
Phase 9 Acceptance Tests — Robustness Suite
Covers: reminder migration/delete/auto-delete/clear-fired/recurrence/snooze,
        native notification queue & clear, shared chat history persistence,
        audio cache pruning, DeskDive error formatting, and MCPHub HUD lock skip.
Runs completely against isolated temp directories (never mutates data/).
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))


def main() -> None:
    print("=== STARTING PHASE 9 ROBUSTNESS ACCEPTANCE TESTS ===")
    tmp_dir = Path(tempfile.mkdtemp(prefix="atlas_phase9_"))
    tmp_db = tmp_dir / "assistant.db"
    tmp_audio = tmp_dir / "audio_cache"
    tmp_audio.mkdir(parents=True, exist_ok=True)
    os.environ["ATLAS_ASSISTANT_DB"] = str(tmp_db)

    try:
        # 1. Legacy SQLite schema migration (missing auto_delete, recurrence, native_sent)
        with sqlite3.connect(str(tmp_db)) as conn:
            conn.execute(
                "CREATE TABLE reminders (id TEXT PRIMARY KEY, message TEXT NOT NULL, remind_at TEXT NOT NULL, channel TEXT DEFAULT 'app', status TEXT DEFAULT 'pending', created_at TEXT NOT NULL, fired_at TEXT)"
            )
            conn.execute(
                "CREATE TABLE notifications (id TEXT PRIMARY KEY, title TEXT NOT NULL, message TEXT NOT NULL, category TEXT DEFAULT 'reminder', is_read INTEGER DEFAULT 0, created_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO notifications VALUES ('legacy_n1', 'Old', 'Should not replay', 'reminder', 0, '2026-01-01T00:00:00')"
            )
            conn.commit()

        import mcp_servers.assistant.server as srv
        import orchestrator.scheduler as sched
        import orchestrator.voice_engine as ve
        import orchestrator.deskdive_manager as dm
        from orchestrator.mcp_hub import MCPHub

        fake_settings = {"auto_delete_fired_reminders": False}
        orig_load_settings = sched.load_settings
        sched.load_settings = lambda: dict(fake_settings)

        # Legacy notification must default native_sent=1 (no spam on upgrade)
        assert sched.list_pending_native_notifications() == []
        print("Test 1 PASS: Legacy schema migrated without replaying old notifications.")

        # 2. Reminder CRUD, auto-delete, recurrence, snooze, and clear-fired
        r_del = srv.handle_schedule_reminder("Delete me", "in 10 minutes", "app")["data"]
        assert srv.handle_delete_reminder(r_del["id"])["status"] == "success"
        assert srv.handle_delete_reminder("missing_id")["reason"] == "not_found"

        past_iso = (datetime.now() - timedelta(minutes=2)).isoformat(timespec="seconds")
        r_auto = srv.handle_schedule_reminder("Auto remove", past_iso, "app", auto_delete=True)["data"]
        r_keep = srv.handle_schedule_reminder("Keep fired", past_iso, "app", auto_delete=False)["data"]
        r_daily = srv.handle_schedule_reminder("Daily standup", past_iso, "app", auto_delete=True, recurrence="daily")["data"]
        r_wk = srv.handle_schedule_reminder("Weekday sync", past_iso, "app", recurrence="weekdays")["data"]
        assert r_daily["auto_delete"] is False, "Recurring reminder must not auto-delete"

        s = sched.BackgroundScheduler()
        s._check_due_reminders()

        all_rems = {r["id"]: r for r in srv.handle_list_reminders(include_fired=True)["data"]["reminders"]}
        assert r_auto["id"] not in all_rems
        assert all_rems[r_keep["id"]]["status"] == "fired"
        assert all_rems[r_daily["id"]]["status"] == "pending"
        assert all_rems[r_daily["id"]]["remind_at"] > past_iso
        wk_dt = datetime.fromisoformat(all_rems[r_wk["id"]]["remind_at"])
        assert wk_dt.weekday() < 5, f"Weekday recurrence landed on weekend: {wk_dt}"
        assert all_rems[r_wk["id"]]["status"] == "pending"

        sn = srv.handle_snooze_reminder(r_keep["id"], 10)
        assert sn["status"] == "success" and sn["data"]["status"] == "pending"
        # Re-fire r_keep under global auto_delete_fired_reminders=True
        with srv.get_conn() as conn:
            conn.execute("UPDATE reminders SET remind_at = ? WHERE id = ?", (past_iso, r_keep["id"]))
            conn.commit()
        fake_settings["auto_delete_fired_reminders"] = True
        s._check_due_reminders()
        all_rems2 = {r["id"]: r for r in srv.handle_list_reminders(include_fired=True)["data"]["reminders"]}
        assert r_keep["id"] not in all_rems2
        assert r_daily["id"] in all_rems2
        sched.load_settings = orig_load_settings

        # Mark one fired reminder and verify clear_fired_reminders
        r_f = srv.handle_schedule_reminder("Already fired", past_iso, "app")["data"]
        with srv.get_conn() as conn:
            conn.execute("UPDATE reminders SET status = 'fired' WHERE id = ?", (r_f["id"],))
            conn.commit()
        clr = srv.handle_clear_fired_reminders()
        assert clr["data"]["deleted_count"] == 1
        print("Test 2 PASS: Reminder delete, auto-delete, recurrence, snooze, and clear-fired verified.")

        # 3. Native notification queue + clear_notifications
        pending = sched.list_pending_native_notifications(20)
        assert len(pending) >= 4
        sched.mark_native_notifications_shown([n["id"] for n in pending])
        assert sched.list_pending_native_notifications() == []
        deleted_notifs = sched.clear_notifications()
        assert deleted_notifs >= 4 and sched.list_notifications() == []
        print("Test 3 PASS: Native notification queue and clear_notifications verified.")

        # 4. Shared SQLite chat history persistence
        assert srv.handle_clear_chat_messages() == 0
        srv.handle_append_chat_message("user", "Hello from Mini")
        srv.handle_append_chat_message("assistant", "Hi from ATLAS", "gemini: gemini-3.5-flash-lite", 320)
        hist = srv.handle_list_chat_messages(10)
        assert len(hist) == 2 and hist[0]["content"] == "Hello from Mini" and hist[1]["duration_ms"] == 320
        assert srv.handle_clear_chat_messages() == 2
        assert srv.handle_list_chat_messages(10) == []
        print("Test 4 PASS: Shared chat history append, list, and clear verified.")

        # 5. Tool registry check
        reg = json.loads((ROOT_DIR / "config" / "tool_registry.json").read_text(encoding="utf-8"))
        assert {"delete_reminder", "clear_fired_reminders", "snooze_reminder"}.issubset(reg.keys())
        print("Test 5 PASS: New reminder tools registered in tool_registry.json.")

        # 6. Audio cache pruning
        orig_audio_dir = ve.AUDIO_CACHE_DIR
        ve.AUDIO_CACHE_DIR = tmp_audio
        try:
            for i in range(4):
                old_f = tmp_audio / f"old_{i}.wav"
                old_f.write_bytes(b"0")
                ts = time.time() - (26 * 3600 + i)
                os.utime(old_f, (ts, ts))
            (tmp_audio / "fresh.wav").write_bytes(b"1")
            assert ve.prune_audio_cache(max_age_hours=24, keep_latest=30) == 4
            assert [p.name for p in tmp_audio.iterdir()] == ["fresh.wav"]
        finally:
            ve.AUDIO_CACHE_DIR = orig_audio_dir
        assert ve.transcribe_audio_bytes(b"") == {"text": "", "engine": "whisper-local"}
        print("Test 6 PASS: Audio cache pruning and empty STT guard verified.")

        # 7. DeskDive error/pause formatting
        assert "three unsuccessful verifications" in dm._format_deskdive_error("DeskDive: Paused after three unsuccessful verifications").lower()
        assert "confirmation expired" in dm._format_deskdive_error("DeskDive: Confirmation expired. The action was cancelled.").lower()
        assert "runtime.lock" in dm._format_deskdive_error("Another acting DeskDive process holds runtime.lock")
        assert "429" in dm._format_deskdive_error("HTTP 429 rate_limit_exceeded")
        rej = dm._format_deskdive_error('WARN tools: Rejected desktop tool call tool="click" reason=Invalid model response: button bad')
        assert "Rejected desktop tool call" in rej and "button bad" in rej
        print("Test 7 PASS: DeskDive error/pause formatting verified.")

        # 8. MCPHub skips deskdive MCP while Live HUD holds runtime.lock
        hub = MCPHub()
        orig_active = dm.is_deskdive_active
        dm.is_deskdive_active = lambda: True
        try:
            ids = [srv_cfg["id"] for srv_cfg in hub._sync_configs()]
            assert "deskdive" not in ids
            res = hub.execute("desktop_observe", {})
            assert res.get("status") == "error" and res.get("reason") == "hud_active"
        finally:
            dm.is_deskdive_active = orig_active
        print("Test 8 PASS: MCPHub single-writer DeskDive HUD lock guard verified.")
        print("\n=== ALL PHASE 9 ROBUSTNESS ACCEPTANCE TESTS PASSED SUCCESSFULLY ===")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
