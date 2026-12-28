from __future__ import annotations

from datetime import (
    datetime,
    time,
    timedelta,
    )
import fcntl
import json
from pathlib import Path
import sys
import tempfile
import unittest

from sqlalchemy.orm import Session

import ai_tools
from init_db import init_db
from reminders import (
    Reminder,
    compute_next_run,
    create_db_engine,
    create_reminder,
    delete_reminder,
    describe_schedule,
    list_reminders,
    load_scheduler_config,
    normalize_schedule,
    update_reminder,
    )
from run_reminders import (
    build_send_command,
    process_due_reminders,
    run_once,
    )
from weton import Weton


SENDER_HELPER = """#!/usr/bin/env python3
import json
import sys
from pathlib import Path

mode_file = Path(sys.argv[1])
log_file = Path(sys.argv[2])
channel, to, message = sys.argv[3], sys.argv[4], sys.argv[5]

mode = mode_file.read_text(encoding="utf-8").strip()
with log_file.open("a", encoding="utf-8") as fp:
    fp.write(json.dumps({
        "mode": mode,
        "channel": channel,
        "to": to,
        "message": message,
    }) + "\\n")

if mode == "ok":
    print("sent")
    sys.exit(0)
else:
    print("simulated send failure", file=sys.stderr)
    sys.exit(2)
"""


class TestScheduleNormalization(unittest.TestCase):
    def setUp(self) -> None:
        self.default_time = time(7, 0)
        # Monday, 28 Dec 2026 12:00
        self.now = datetime(2026, 12, 28, 12, 0, 0)

    def test_once_with_datetime_and_default_time_and_past_rejection(
        self,
    ) -> None:
        stype, spec, nxt = normalize_schedule(
            "once",
            {"run_at": "2026-12-29 08:30"},
            self.default_time,
            self.now,
        )
        self.assertEqual(stype, "once")
        self.assertEqual(nxt, datetime(2026, 12, 29, 8, 30, 0))
        self.assertIsNone(compute_next_run(stype, spec, nxt))

        _, _, nxt_default = normalize_schedule(
            "once",
            {"run_at": "2026-12-29"},
            self.default_time,
            self.now,
        )
        self.assertEqual(nxt_default, datetime(2026, 12, 29, 7, 0, 0))

        with self.assertRaises(ValueError):
            normalize_schedule(
                "once",
                {"run_at": "2026-12-28 11:00"},
                self.default_time,
                self.now,
            )

    def test_cron_valid_and_invalid(self) -> None:
        stype, spec, nxt = normalize_schedule(
            "cron",
            {"cron_expr": "0 8 * * 1-5"},
            self.default_time,
            self.now,
        )
        self.assertEqual(stype, "cron")
        self.assertEqual(spec, {"expr": "0 8 * * 1-5"})
        # Next weekday 08:00 after Mon Dec 28 12:00 is Tue Dec 29 08:00
        self.assertEqual(nxt, datetime(2026, 12, 29, 8, 0, 0))

        after = compute_next_run("cron", spec, nxt)
        self.assertEqual(after, datetime(2026, 12, 30, 8, 0, 0))

        with self.assertRaises(ValueError):
            normalize_schedule(
                "cron", {"cron_expr": "invalid"}, self.default_time, self.now)

    def test_interval_preserves_cadence_without_drift(self) -> None:
        stype, spec, nxt = normalize_schedule(
            "interval",
            {"every": 2, "unit": "hours", "start_at": "2026-12-28 14:00"},
            self.default_time,
            self.now,
        )
        self.assertEqual(stype, "interval")
        self.assertEqual(nxt, datetime(2026, 12, 28, 14, 0, 0))

        # Sent 5 minutes late -> still advances to 16:00, not 16:05
        next_after = compute_next_run(
            "interval",
            spec,
            after_dt=datetime(2026, 12, 28, 14, 5, 0),
            current_next_run=nxt,
        )
        self.assertEqual(next_after, datetime(2026, 12, 28, 16, 0, 0))

        # Missed by 7 hours -> jumps cleanly to 22:00
        jumped = compute_next_run(
            "interval",
            spec,
            after_dt=datetime(2026, 12, 28, 21, 10, 0),
            current_next_run=nxt,
        )
        self.assertEqual(jumped, datetime(2026, 12, 28, 22, 0, 0))

    def test_weton_sehari_sebelum_jumat_legi_and_pasaran_only(self) -> None:
        stype, spec, nxt = normalize_schedule(
            "weton",
            {"hari": "Jumat", "pasaran": "Legi", "offset_days": -1},
            self.default_time,
            self.now,
        )
        self.assertEqual(stype, "weton")
        self.assertEqual(spec["time"], "07:00")
        self.assertEqual(nxt.time(), time(7, 0))
        self.assertGreater(nxt, self.now)

        # Verify that nxt + 1 day is indeed Jumat Legi!
        event_date = nxt.date() + timedelta(days=1)
        w = Weton(event_date)
        self.assertEqual(event_date.weekday(), 4)  # Friday
        self.assertEqual(w.nama_pasaran, "Legi")

        # Next occurrence is exactly 35 days later
        nxt2 = compute_next_run("weton", spec, nxt)
        self.assertEqual(nxt2, nxt + timedelta(days=35))

        self.assertIn(
            "1 hari sebelum Jumat Legi pukul 07:00",
            describe_schedule(stype, spec),
        )

        # Pasaran-only repeats every 5 days
        _, spec_p, nxt_p = normalize_schedule(
            "weton",
            {"pasaran": "Kliwon", "time": "18:30"},
            self.default_time,
            self.now,
        )
        self.assertEqual(Weton(nxt_p.date()).nama_pasaran, "Kliwon")
        nxt_p2 = compute_next_run("weton", spec_p, nxt_p)
        self.assertEqual(nxt_p2, nxt_p + timedelta(days=5))


class TestReminderRunnerCaraA(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.db_path = self.tmp / "schedules.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.helper = self.tmp / "sender.py"
        self.helper.write_text(SENDER_HELPER, encoding="utf-8")
        self.mode_file = self.tmp / "mode.txt"
        self.mode_file.write_text("ok", encoding="utf-8")
        self.log_file = self.tmp / "sent.jsonl"

        self.settings = {
            "sqlalchemy.url": self.db_url,
            "scheduler.send": (
                f"{sys.executable} {self.helper} {self.mode_file} "
                f"{self.log_file} {{channel}} {{to}} {{message}}"
            ),
            "scheduler.default_time": "07:00",
            "scheduler.misfire_grace_minutes": "60",
            "scheduler.timeout": "10",
            "scheduler.timezone": "Asia/Jakarta",
            "lock.dir": str(self.tmp / "locks"),
        }
        self.cfg = load_scheduler_config(self.settings)
        self.engine = create_db_engine(self.db_url)
        init_db(self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()
        self.tmpdir.cleanup()

    def _read_sent(self) -> list[dict]:
        if not self.log_file.exists():
            return []
        return [
            json.loads(line)
            for line in self.log_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_build_send_command_prevents_double_substitution(self) -> None:
        cmd = build_send_command(
            ("python3", "client.py", "{channel}", "{to}", "{message}"),
            channel="wa",
            to="62812{message}",
            message='Halo "dunia"; $(id) {channel} {to}',
        )
        self.assertEqual(
            cmd,
            [
                "python3",
                "client.py",
                "wa",
                "62812{message}",
                'Halo "dunia"; $(id) {channel} {to}',
            ],
        )

    def test_once_and_recurring_success(self) -> None:
        base_now = datetime(2026, 12, 28, 6, 0, 0)
        with Session(self.engine) as session:
            r_once = create_reminder(
                session,
                channel="wa",
                recipient="628111",
                message="Rapat pagi",
                schedule_type="once",
                spec_input={"run_at": "2026-12-28 07:00"},
                default_time=self.cfg.default_time,
                now=base_now,
            )
            r_cron = create_reminder(
                session,
                channel="telegram",
                recipient="999001",
                message="Minum air",
                schedule_type="cron",
                spec_input={"cron_expr": "0 7 * * *"},
                default_time=self.cfg.default_time,
                now=base_now,
            )
            once_id, cron_id = r_once.id, r_cron.id

        # Run at 07:00 -> both due and sent
        with Session(self.engine) as session:
            summary = process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 7, 0, 0))
            self.assertEqual(
                (summary.checked, summary.sent, summary.failed,
                 summary.missed),
                (2, 2, 0, 0),
            )

            ro = session.get(Reminder, once_id)
            rc = session.get(Reminder, cron_id)
            assert ro is not None and rc is not None
            self.assertFalse(ro.is_active)
            self.assertIsNone(ro.next_run_at)
            self.assertEqual(ro.last_status, "sent")

            self.assertTrue(rc.is_active)
            self.assertEqual(rc.next_run_at, datetime(2026, 12, 29, 7, 0, 0))
            self.assertEqual(rc.last_status, "sent")

        sent = self._read_sent()
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["channel"], "wa")
        self.assertEqual(sent[1]["channel"], "telegram")

    def test_cara_a_failure_retries_within_grace_and_succeeds(self) -> None:
        base_now = datetime(2026, 12, 28, 6, 0, 0)
        with Session(self.engine) as session:
            r = create_reminder(
                session,
                channel="wa",
                recipient="628222",
                message="Cek server",
                schedule_type="cron",
                spec_input={"cron_expr": "0 7 * * *"},
                default_time=self.cfg.default_time,
                now=base_now,
            )
            rid = r.id

        # 07:00 -> fail (Cara A: keep next_run_at unchanged)
        self.mode_file.write_text("fail", encoding="utf-8")
        with Session(self.engine) as session:
            s1 = process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 7, 0, 0))
            self.assertEqual((s1.sent, s1.failed, s1.missed), (0, 1, 0))
            r1 = session.get(Reminder, rid)
            assert r1 is not None
            self.assertEqual(r1.last_status, "failed")
            self.assertIn("simulated send failure", r1.last_error or "")
            self.assertEqual(r1.next_run_at, datetime(2026, 12, 28, 7, 0, 0))
            self.assertTrue(r1.is_active)

        # 07:20 (still within 60 min grace) -> recover and succeed!
        self.mode_file.write_text("ok", encoding="utf-8")
        with Session(self.engine) as session:
            s2 = process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 7, 20, 0))
            self.assertEqual((s2.sent, s2.failed, s2.missed), (1, 0, 0))
            r2 = session.get(Reminder, rid)
            assert r2 is not None
            self.assertEqual(r2.last_status, "sent")
            self.assertIsNone(r2.last_error)
            self.assertEqual(r2.last_run_at, datetime(2026, 12, 28, 7, 20, 0))
            self.assertEqual(r2.next_run_at, datetime(2026, 12, 29, 7, 0, 0))

    def test_cara_a_expires_after_grace_window(self) -> None:
        base_now = datetime(2026, 12, 28, 6, 0, 0)
        with Session(self.engine) as session:
            r_once = create_reminder(
                session,
                channel="wa",
                recipient="628333",
                message="Sekali saja",
                schedule_type="once",
                spec_input={"run_at": "2026-12-28 07:00"},
                default_time=self.cfg.default_time,
                now=base_now,
            )
            r_rec = create_reminder(
                session,
                channel="wa",
                recipient="628333",
                message="Harian",
                schedule_type="cron",
                spec_input={"cron_expr": "0 7 * * *"},
                default_time=self.cfg.default_time,
                now=base_now,
            )
            once_id, rec_id = r_once.id, r_rec.id

        # 07:00 fail
        self.mode_file.write_text("fail", encoding="utf-8")
        with Session(self.engine) as session:
            process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 7, 0, 0))

        # 08:01 (> 60 minutes late) -> marked missed, NOT sent again
        self.mode_file.write_text("ok", encoding="utf-8")
        with Session(self.engine) as session:
            s = process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 8, 1, 0))
            self.assertEqual((s.checked, s.sent, s.failed, s.missed),
                             (2, 0, 0, 2))
            ro = session.get(Reminder, once_id)
            rr = session.get(Reminder, rec_id)
            assert ro is not None and rr is not None
            self.assertEqual(ro.last_status, "missed")
            self.assertIn("simulated send failure", ro.last_error or "")
            self.assertFalse(ro.is_active)
            self.assertIsNone(ro.next_run_at)

            self.assertEqual(rr.last_status, "missed")
            self.assertTrue(rr.is_active)
            self.assertEqual(rr.next_run_at, datetime(2026, 12, 29, 7, 0, 0))

        # Only the 2 failed attempts at 07:00 should be in log, none at 08:01
        self.assertEqual(len(self._read_sent()), 2)

    def test_exact_grace_boundary_is_still_sent(self) -> None:
        base_now = datetime(2026, 12, 28, 6, 0, 0)
        with Session(self.engine) as session:
            create_reminder(
                session,
                channel="wa",
                recipient="628444",
                message="Tepat batas",
                schedule_type="once",
                spec_input={"run_at": "2026-12-28 07:00"},
                default_time=self.cfg.default_time,
                now=base_now,
            )

        with Session(self.engine) as session:
            s = process_due_reminders(
                session, self.cfg, now=datetime(2026, 12, 28, 8, 0, 0))
            self.assertEqual((s.sent, s.missed), (1, 0))

    def test_run_once_skips_when_lock_is_held(self) -> None:
        lock_dir = self.tmp / "locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_file = lock_dir / "im_agent_reminders.lock"
        with lock_file.open("a+", encoding="utf-8") as fp:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                summary = run_once(
                    self.settings, now=datetime(2026, 12, 28, 7, 0, 0))
                self.assertTrue(summary.skipped_locked)
                self.assertEqual(summary.checked, 0)
            finally:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


class TestAiToolsReminders(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.db_url = f"sqlite:///{self.tmp / 'ai_reminders.db'}"
        self.cf = {
            "sqlalchemy.url": self.db_url,
            "scheduler.default_time": "07:00",
            "scheduler.misfire_grace_minutes": "60",
            "scheduler.timezone": "Asia/Jakarta",
        }
        engine = create_db_engine(self.db_url)
        try:
            init_db(engine)
        finally:
            engine.dispose()
        self.now = datetime(2026, 12, 28, 12, 0, 0)
        self.ctx_wa_a = {
            "cf": self.cf,
            "channel": "wa",
            "recipient": "62811111",
            "now": self.now,
        }
        self.ctx_wa_b = {
            "cf": self.cf,
            "channel": "wa",
            "recipient": "62822222",
            "now": self.now,
        }
        self.ctx_tg_a = {
            "cf": self.cf,
            "channel": "telegram",
            "recipient": "62811111",
            "now": self.now,
        }

    def tearDown(self) -> None:
        from db import dispose_engines
        dispose_engines()
        self.tmpdir.cleanup()

    def test_current_datetime_tool(self) -> None:
        out = ai_tools.run_tool(
            "current_datetime", "{}", context=self.ctx_wa_a)
        self.assertIn("2026-12-28 12:00", out)
        self.assertIn("pukul 12:00", out)
        self.assertIn("Weton:", out)

    def test_create_list_update_delete_and_owner_isolation(self) -> None:
        created = ai_tools.run_tool(
            "create_reminder",
            json.dumps({
                "message": "Persiapan besok Jumat Legi",
                "schedule_type": "weton",
                "hari": "Jumat",
                "pasaran": "Legi",
                "offset_days": -1,
            }),
            context=self.ctx_wa_a,
        )
        self.assertIn("berhasil disimpan", created)
        self.assertIn("pukul 07:00", created)
        self.assertIn("ID 1", created)

        # User A sees it as a numbered list without pipe characters
        listed_a = ai_tools.run_tool(
            "list_reminders", "{}", context=self.ctx_wa_a)
        self.assertIn("1. ID 1 - Persiapan besok Jumat Legi", listed_a)
        self.assertNotIn("|", listed_a)

        # User B (same channel) and User A (different channel) cannot see it
        listed_b = ai_tools.run_tool(
            "list_reminders", "{}", context=self.ctx_wa_b)
        self.assertIn("belum memiliki pengingat", listed_b)
        listed_tg = ai_tools.run_tool(
            "list_reminders", "{}", context=self.ctx_tg_a)
        self.assertIn("belum memiliki pengingat", listed_tg)

        # User B cannot update or delete User A's reminder
        upd_b = ai_tools.run_tool(
            "update_reminder",
            json.dumps({"reminder_id": 1, "message": "Bajak"}),
            context=self.ctx_wa_b,
        )
        self.assertIn("tidak ditemukan", upd_b)
        del_b = ai_tools.run_tool(
            "delete_reminder",
            json.dumps({"reminder_id": 1}),
            context=self.ctx_wa_b,
        )
        self.assertIn("tidak ditemukan", del_b)

        # User A updates time to 08:30
        upd_a = ai_tools.run_tool(
            "update_reminder",
            json.dumps({"reminder_id": 1, "time": "08:30"}),
            context=self.ctx_wa_a,
        )
        self.assertIn("berhasil diperbarui", upd_a)
        self.assertIn("pukul 08:30", upd_a)

        # User A deletes it
        del_a = ai_tools.run_tool(
            "delete_reminder",
            json.dumps({"reminder_id": 1}),
            context=self.ctx_wa_a,
        )
        self.assertIn("berhasil dihapus", del_a)

        listed_after = ai_tools.run_tool(
            "list_reminders", "{}", context=self.ctx_wa_a)
        self.assertIn("belum memiliki pengingat", listed_after)


if __name__ == "__main__":
    unittest.main()
