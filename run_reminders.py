from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import (
    datetime,
    timedelta,
    )
import fcntl
import logging
from pathlib import Path
import re
import subprocess
import sys
from typing import (
    Any,
    Iterator,
    )

from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )
from sqlalchemy import select
from sqlalchemy.orm import Session

from reminders import (
    Reminder,
    SchedulerConfig,
    compute_next_run,
    create_db_engine,
    load_scheduler_config,
    now_local,
    )


log = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"\{(channel|to|message)\}")
_MAX_ERROR_LEN = 1000


@dataclass(frozen=True)
class RunSummary:
    checked: int = 0
    sent: int = 0
    failed: int = 0
    missed: int = 0
    skipped_locked: bool = False


def build_send_command(
    template: tuple[str, ...],
    channel: str,
    to: str,
    message: str,
) -> list[str]:
    values = {"channel": channel, "to": to, "message": message}
    return [
        _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], part)
        for part in template
    ]


@contextmanager
def scheduler_lock(lock_dir: Path) -> Iterator[bool]:
    lock_path = lock_dir / "im_agent_reminders.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _trim_error(text: str) -> str:
    text = text.strip()
    if len(text) > _MAX_ERROR_LEN:
        return text[: _MAX_ERROR_LEN - 3] + "..."
    return text


def _advance_or_deactivate(reminder: Reminder, after_dt: datetime) -> None:
    spec = reminder.spec_dict()
    next_run = compute_next_run(
        reminder.schedule_type,
        spec,
        after_dt=after_dt,
        current_next_run=reminder.next_run_at,
    )
    if next_run is None:
        reminder.is_active = False
        reminder.next_run_at = None
    else:
        reminder.next_run_at = next_run


def _execute_send(
    cfg: SchedulerConfig,
    reminder: Reminder,
) -> tuple[bool, str | None]:
    cmd = build_send_command(
        cfg.send_command,
        channel=reminder.channel,
        to=reminder.recipient,
        message=reminder.message,
    )
    log.debug("Execute reminder id=%d: %s", reminder.id, cmd)
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=cfg.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"Timeout setelah {cfg.timeout} detik"
    except OSError as exc:
        return False, f"OS error: {exc}"

    if proc.returncode == 0:
        return True, None

    detail = proc.stderr.strip() or proc.stdout.strip()
    if detail:
        return False, _trim_error(f"returncode={proc.returncode}: {detail}")
    return False, f"returncode={proc.returncode}"


def process_due_reminders(
    session: Session,
    cfg: SchedulerConfig,
    now: datetime | None = None,
) -> RunSummary:
    current = now if now is not None else now_local(cfg.timezone)
    grace = timedelta(minutes=cfg.misfire_grace_minutes)

    stmt = (
        select(Reminder)
        .where(
            Reminder.is_active.is_(True),
            Reminder.next_run_at.is_not(None),
            Reminder.next_run_at <= current,
        )
        .order_by(Reminder.next_run_at.asc(), Reminder.id.asc())
    )
    due_reminders = list(session.scalars(stmt).all())

    checked = len(due_reminders)
    sent = 0
    failed = 0
    missed = 0

    for reminder in due_reminders:
        assert reminder.next_run_at is not None
        late = current - reminder.next_run_at
        if late > grace:
            prev_error = (
                f" (error terakhir: {reminder.last_error})"
                if reminder.last_status == "failed" and reminder.last_error
                else ""
            )
            reason = _trim_error(
                f"Terlewat {int(late.total_seconds() // 60)} menit "
                f"(batas {cfg.misfire_grace_minutes} menit, "
                f"jadwal {reminder.next_run_at.strftime('%Y-%m-%d %H:%M')})"
                f"{prev_error}"
            )
            log.warning(
                "Reminder id=%d channel=%s to=%s missed: %s",
                reminder.id,
                reminder.channel,
                reminder.recipient,
                reason,
            )
            reminder.last_status = "missed"
            reminder.last_error = reason
            reminder.updated_at = current
            _advance_or_deactivate(reminder, after_dt=current)
            session.commit()
            missed += 1
            continue

        ok, error_msg = _execute_send(cfg, reminder)
        if ok:
            log.info(
                "Reminder id=%d channel=%s to=%s sent",
                reminder.id,
                reminder.channel,
                reminder.recipient,
            )
            reminder.last_run_at = current
            reminder.last_status = "sent"
            reminder.last_error = None
            reminder.updated_at = current
            _advance_or_deactivate(
                reminder,
                after_dt=max(reminder.next_run_at, current),
            )
            session.commit()
            sent += 1
        else:
            # Cara A: jangan majukan next_run_at agar cron menit berikutnya
            # otomatis mencoba lagi selama masih dalam batas misfire_grace.
            log.error(
                "Reminder id=%d channel=%s to=%s failed: %s",
                reminder.id,
                reminder.channel,
                reminder.recipient,
                error_msg,
            )
            reminder.last_status = "failed"
            reminder.last_error = error_msg
            reminder.updated_at = current
            session.commit()
            failed += 1

    return RunSummary(
        checked=checked,
        sent=sent,
        failed=failed,
        missed=missed,
    )


def run_once(
    settings: dict[str, Any],
    now: datetime | None = None,
) -> RunSummary:
    cfg = load_scheduler_config(settings)
    with scheduler_lock(cfg.lock_dir) as acquired:
        if not acquired:
            log.info(
                "Proses run_reminders lain masih berjalan; melewati eksekusi.")
            return RunSummary(skipped_locked=True)

        engine = create_db_engine(cfg.db_url)
        try:
            with Session(engine) as session:
                return process_due_reminders(session, cfg, now=now)
        finally:
            engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(
            "Penggunaan: python3 run_reminders.py <file_konfigurasi.ini>",
            file=sys.stderr,
        )
        return 2

    conf_file = args[0]
    setup_logging(conf_file)
    cf = get_appsettings(conf_file)
    summary = run_once(cf)
    log.debug("Ringkasan run_reminders: %s", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
