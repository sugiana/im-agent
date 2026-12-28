from __future__ import annotations

from dataclasses import dataclass
from datetime import (
    datetime,
    time,
    timedelta,
    )
import json
from pathlib import Path
import shlex
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import (
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    event,
    select,
    )
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    )

from weton import (
    const_pasaran,
    const_tgl,
    pasaran_list,
    sisa,
    )


DEFAULT_SEND_COMMAND = (
    "python3 client.py http://localhost:6543/send {channel} {to} {message}"
)
DEFAULT_SEND_TIME = "07:00"
DEFAULT_MISFIRE_GRACE_MINUTES = 60
DEFAULT_TIMEOUT = 60.0
DEFAULT_TIMEZONE = "Asia/Jakarta"
DEFAULT_LOCK_DIR = "/tmp"

VALID_SCHEDULE_TYPES = ("once", "cron", "interval", "weton")

_HARI_MAP: dict[str, tuple[int, str]] = {
    "senin": (0, "Senin"),
    "selasa": (1, "Selasa"),
    "rabu": (2, "Rabu"),
    "kamis": (3, "Kamis"),
    "jumat": (4, "Jumat"),
    "jum'at": (4, "Jumat"),
    "sabtu": (5, "Sabtu"),
    "minggu": (6, "Minggu"),
    "ahad": (6, "Minggu"),
}

_PASARAN_MAP: dict[str, tuple[int, str]] = {
    name.lower(): (pid, name)
    for pid, (name, _) in enumerate(pasaran_list)
    if name
}

_UNIT_MAP: dict[str, str] = {
    "minute": "minutes",
    "minutes": "minutes",
    "menit": "minutes",
    "hour": "hours",
    "hours": "hours",
    "jam": "hours",
    "day": "days",
    "days": "days",
    "hari": "days",
    "week": "weeks",
    "weeks": "weeks",
    "minggu": "weeks",
    "pekan": "weeks",
}

_UNIT_LABELS_ID: dict[str, str] = {
    "minutes": "menit",
    "hours": "jam",
    "days": "hari",
    "weeks": "minggu",
}

_ENGINES: dict[str, Engine] = {}


class Base(DeclarativeBase):
    pass


class Reminder(Base):
    __tablename__ = "reminders"
    __table_args__ = (
        Index("ix_reminders_active_next_run", "is_active", "next_run_at"),
        Index(
            "ix_reminders_owner_active", "channel", "recipient", "is_active"),
    )

    id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    schedule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    schedule_spec: Mapped[str] = mapped_column(Text, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True)
    last_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    def spec_dict(self) -> dict[str, Any]:
        return json.loads(self.schedule_spec)


@dataclass(frozen=True)
class SchedulerConfig:
    db_url: str
    send_command: tuple[str, ...]
    default_time: time
    misfire_grace_minutes: int
    timeout: float
    timezone: str
    lock_dir: Path


def parse_time_str(value: str | None, default: time | None = None) -> time:
    if value is None or not str(value).strip():
        if default is None:
            raise ValueError("Format jam tidak boleh kosong (gunakan HH:MM).")
        return default
    raw = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return time(parsed.hour, parsed.minute, parsed.second)
        except ValueError:
            continue
    raise ValueError(f"Format jam tidak valid: '{raw}'. Gunakan HH:MM.")


def parse_datetime_str(
    value: str,
    default_time: time,
    tz_name: str = DEFAULT_TIMEZONE,
) -> datetime:
    raw = str(value).strip()
    if not raw:
        raise ValueError("Tanggal/waktu tidak boleh kosong.")

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue

    for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            d = datetime.strptime(raw, fmt).date()
            return datetime.combine(d, default_time)
        except ValueError:
            continue

    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(
            f"Format tanggal/waktu tidak valid: '{raw}'. "
            "Gunakan YYYY-MM-DD HH:MM atau YYYY-MM-DD."
        ) from exc

    if dt.tzinfo is not None:
        dt = dt.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
    return dt.replace(microsecond=0)


def now_local(tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    return datetime.now(ZoneInfo(tz_name)).replace(tzinfo=None, microsecond=0)


def load_scheduler_config(settings: dict[str, Any]) -> SchedulerConfig:
    db_url = str(settings.get("sqlalchemy.url", "")).strip()
    if not db_url:
        raise ValueError(
            "Konfigurasi 'sqlalchemy.url' wajib diisi untuk fitur pengingat.")

    raw_send = str(
        settings.get("scheduler.send", DEFAULT_SEND_COMMAND)
    ).strip()
    send_parts = tuple(shlex.split(raw_send))
    if not send_parts:
        raise ValueError("Konfigurasi 'scheduler.send' tidak boleh kosong.")

    raw_default_time = str(
        settings.get("scheduler.default_time", DEFAULT_SEND_TIME)
    ).strip()
    default_time = parse_time_str(raw_default_time)

    raw_grace = str(
        settings.get(
            "scheduler.misfire_grace_minutes",
            DEFAULT_MISFIRE_GRACE_MINUTES,
        )
    ).strip()
    try:
        grace = int(raw_grace)
    except ValueError as exc:
        raise ValueError(
            f"Nilai 'scheduler.misfire_grace_minutes' tidak valid: {raw_grace}"
        ) from exc
    if grace < 0:
        raise ValueError(
            "Nilai 'scheduler.misfire_grace_minutes' harus >= 0.")

    raw_timeout = str(
        settings.get("scheduler.timeout", DEFAULT_TIMEOUT)
    ).strip()
    try:
        timeout = float(raw_timeout)
    except ValueError as exc:
        raise ValueError(
            f"Nilai 'scheduler.timeout' tidak valid: {raw_timeout}"
        ) from exc
    if timeout <= 0:
        raise ValueError("Nilai 'scheduler.timeout' harus > 0.")

    tz_name = str(
        settings.get("scheduler.timezone", DEFAULT_TIMEZONE)
    ).strip() or DEFAULT_TIMEZONE
    # Validate timezone name early
    ZoneInfo(tz_name)

    lock_dir = Path(
        str(settings.get("lock.dir", DEFAULT_LOCK_DIR)).strip()
        or DEFAULT_LOCK_DIR
    )

    return SchedulerConfig(
        db_url=db_url,
        send_command=send_parts,
        default_time=default_time,
        misfire_grace_minutes=grace,
        timeout=timeout,
        timezone=tz_name,
        lock_dir=lock_dir,
    )


def create_db_engine(db_url: str) -> Engine:
    if db_url.startswith("sqlite"):
        engine = create_engine(db_url, connect_args={"timeout": 30})

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _connection_record):
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=30000")
            finally:
                cursor.close()

        return engine
    return create_engine(db_url, pool_pre_ping=True)


def get_engine(db_url: str) -> Engine:
    engine = _ENGINES.get(db_url)
    if engine is None:
        engine = create_db_engine(db_url)
        _ENGINES[db_url] = engine
    return engine


def _interval_timedelta(every: int, unit: str) -> timedelta:
    if unit == "minutes":
        return timedelta(minutes=every)
    if unit == "hours":
        return timedelta(hours=every)
    if unit == "days":
        return timedelta(days=every)
    if unit == "weeks":
        return timedelta(weeks=every)
    raise ValueError(f"Unit interval tidak dikenal: {unit}")


def _pasaran_id_for_date(d) -> int:
    return sisa((d - const_tgl).days, 5) + const_pasaran


def normalize_schedule(
    schedule_type: str,
    spec_input: dict[str, Any],
    default_time: time,
    now: datetime,
    tz_name: str = DEFAULT_TIMEZONE,
) -> tuple[str, dict[str, Any], datetime]:
    stype = str(schedule_type).strip().lower()
    if stype not in VALID_SCHEDULE_TYPES:
        raise ValueError(
            f"Tipe jadwal tidak valid: '{schedule_type}'. "
            f"Pilihan: {', '.join(VALID_SCHEDULE_TYPES)}."
        )

    if stype == "once":
        raw_run_at = spec_input.get("run_at")
        if not raw_run_at:
            raise ValueError(
                "Parameter 'run_at' wajib diisi untuk jadwal 'once'.")
        t_override = parse_time_str(spec_input.get("time"), default_time)
        run_at = parse_datetime_str(str(raw_run_at), t_override, tz_name)
        if run_at <= now:
            raise ValueError(
                f"Waktu pengingat ({run_at.strftime('%Y-%m-%d %H:%M')}) "
                f"sudah lewat dari waktu sekarang "
                f"({now.strftime('%Y-%m-%d %H:%M')}). "
                "Gunakan waktu di masa depan."
            )
        spec = {"run_at": run_at.strftime("%Y-%m-%d %H:%M:%S")}
        return stype, spec, run_at

    if stype == "cron":
        expr = str(
            spec_input.get("expr") or spec_input.get("cron_expr") or ""
        ).strip()
        if not expr:
            raise ValueError(
                "Parameter 'cron_expr' wajib diisi untuk jadwal 'cron'.")
        if len(expr.split()) != 5 or not croniter.is_valid(expr):
            raise ValueError(
                f"Ekspresi cron tidak valid: '{expr}'. "
                "Gunakan format 5 field standar (menit jam tanggal bulan "
                "hari)."
            )
        spec = {"expr": expr}
        next_run = compute_next_run("cron", spec, now)
        assert next_run is not None
        return stype, spec, next_run

    if stype == "interval":
        raw_every = spec_input.get("every")
        try:
            every = int(raw_every)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "Parameter 'every' harus berupa bilangan bulat >= 1."
            ) from exc
        if every < 1:
            raise ValueError("Parameter 'every' harus >= 1.")

        raw_unit = str(spec_input.get("unit") or "").strip().lower()
        unit = _UNIT_MAP.get(raw_unit)
        if not unit:
            raise ValueError(
                f"Parameter 'unit' tidak valid: '{raw_unit}'. "
                "Gunakan minutes, hours, days, atau weeks."
            )

        delta = _interval_timedelta(every, unit)
        raw_start = spec_input.get("start_at")
        raw_time = spec_input.get("time")

        if raw_start:
            t_fallback = parse_time_str(raw_time, default_time)
            candidate = parse_datetime_str(str(raw_start), t_fallback, tz_name)
            if candidate <= now:
                steps = int((now - candidate) // delta) + 1
                candidate = candidate + steps * delta
        elif unit in ("minutes", "hours"):
            if raw_time:
                t_val = parse_time_str(raw_time, default_time)
                candidate = datetime.combine(now.date(), t_val)
                if candidate <= now:
                    steps = int((now - candidate) // delta) + 1
                    candidate = candidate + steps * delta
            else:
                candidate = now + delta
        else:
            t_val = parse_time_str(raw_time, default_time)
            candidate = datetime.combine(now.date(), t_val)
            if candidate <= now:
                candidate = candidate + delta

        spec: dict[str, Any] = {
            "every": every,
            "unit": unit,
            "anchor": candidate.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if unit in ("days", "weeks") or raw_time:
            spec["time"] = candidate.strftime("%H:%M")
        return stype, spec, candidate

    # stype == "weton"
    raw_pasaran = str(spec_input.get("pasaran") or "").strip().lower()
    if raw_pasaran not in _PASARAN_MAP:
        raise ValueError(
            f"Pasaran weton tidak valid: '{spec_input.get('pasaran')}'. "
            "Pilih: Legi, Pahing, Pon, Wage, atau Kliwon."
        )
    _, canonical_pasaran = _PASARAN_MAP[raw_pasaran]

    raw_hari = spec_input.get("hari")
    canonical_hari: str | None = None
    if raw_hari is not None and str(raw_hari).strip():
        hari_key = str(raw_hari).strip().lower()
        if hari_key not in _HARI_MAP:
            raise ValueError(
                f"Nama hari tidak valid: '{raw_hari}'. "
                "Pilih: Senin, Selasa, Rabu, Kamis, Jumat, Sabtu, atau Minggu."
            )
        _, canonical_hari = _HARI_MAP[hari_key]

    raw_offset = spec_input.get("offset_days", 0)
    if raw_offset is None or raw_offset == "":
        raw_offset = 0
    try:
        offset_days = int(raw_offset)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Parameter 'offset_days' harus berupa bilangan bulat."
        ) from exc
    if not (-34 <= offset_days <= 34):
        raise ValueError(
            "Parameter 'offset_days' harus di antara -34 sampai 34.")

    t_val = parse_time_str(spec_input.get("time"), default_time)
    spec = {
        "hari": canonical_hari,
        "pasaran": canonical_pasaran,
        "offset_days": offset_days,
        "time": t_val.strftime("%H:%M"),
    }
    next_run = compute_next_run("weton", spec, now)
    assert next_run is not None
    return stype, spec, next_run


def compute_next_run(
    schedule_type: str,
    spec: dict[str, Any],
    after_dt: datetime,
    current_next_run: datetime | None = None,
) -> datetime | None:
    if schedule_type == "once":
        return None

    if schedule_type == "cron":
        return croniter(
            spec["expr"], after_dt
        ).get_next(datetime).replace(microsecond=0)

    if schedule_type == "interval":
        delta = _interval_timedelta(int(spec["every"]), spec["unit"])
        if current_next_run is not None:
            anchor = current_next_run
        else:
            anchor = datetime.strptime(spec["anchor"], "%Y-%m-%d %H:%M:%S")
        if anchor <= after_dt:
            steps = int((after_dt - anchor) // delta) + 1
            return (anchor + steps * delta).replace(microsecond=0)
        return anchor.replace(microsecond=0)

    if schedule_type == "weton":
        target_pid, _ = _PASARAN_MAP[spec["pasaran"].lower()]
        hari_name = spec.get("hari")
        target_weekday = (
            _HARI_MAP[hari_name.lower()][0] if hari_name else None
        )
        offset_days = int(spec.get("offset_days", 0))
        t_val = parse_time_str(spec.get("time"))

        start_date = after_dt.date()
        for day_delta in range(0, 41):
            reminder_date = start_date + timedelta(days=day_delta)
            candidate = datetime.combine(reminder_date, t_val)
            if candidate <= after_dt:
                continue
            event_date = reminder_date - timedelta(days=offset_days)
            if _pasaran_id_for_date(event_date) != target_pid:
                continue
            if (
                target_weekday is not None
                and event_date.weekday() != target_weekday
            ):
                continue
            return candidate.replace(microsecond=0)
        raise RuntimeError(
            f"Tidak menemukan jadwal weton berikutnya untuk spec={spec}")

    raise ValueError(f"Tipe jadwal tidak dikenal: {schedule_type}")


def describe_schedule(schedule_type: str, spec: dict[str, Any]) -> str:
    if schedule_type == "once":
        return f"Sekali pada {spec['run_at'][:16]}"
    if schedule_type == "cron":
        return f"Berulang (cron: {spec['expr']})"
    if schedule_type == "interval":
        unit_label = _UNIT_LABELS_ID.get(spec["unit"], spec["unit"])
        desc = f"Setiap {spec['every']} {unit_label}"
        if spec.get("time"):
            desc += f" pukul {spec['time']}"
        return desc
    if schedule_type == "weton":
        weton_label = (
            f"{spec['hari']} {spec['pasaran']}"
            if spec.get("hari")
            else f"pasaran {spec['pasaran']}"
        )
        offset = int(spec.get("offset_days", 0))
        if offset == 0:
            prefix = f"Setiap {weton_label}"
        elif offset < 0:
            prefix = f"Setiap {abs(offset)} hari sebelum {weton_label}"
        else:
            prefix = f"Setiap {offset} hari setelah {weton_label}"
        return f"{prefix} pukul {spec['time']}"
    return f"{schedule_type}: {spec}"


def create_reminder(
    session: Session,
    *,
    channel: str,
    recipient: str,
    message: str,
    schedule_type: str,
    spec_input: dict[str, Any],
    default_time: time,
    now: datetime,
    tz_name: str = DEFAULT_TIMEZONE,
) -> Reminder:
    clean_message = str(message).strip()
    if not clean_message:
        raise ValueError("Isi pesan pengingat tidak boleh kosong.")

    stype, spec, next_run = normalize_schedule(
        schedule_type=schedule_type,
        spec_input=spec_input,
        default_time=default_time,
        now=now,
        tz_name=tz_name,
    )
    reminder = Reminder(
        channel=str(channel).strip(),
        recipient=str(recipient).strip(),
        message=clean_message,
        schedule_type=stype,
        schedule_spec=json.dumps(spec, ensure_ascii=False),
        next_run_at=next_run,
        last_status="pending",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    session.add(reminder)
    session.commit()
    session.refresh(reminder)
    return reminder


def list_reminders(
    session: Session,
    *,
    channel: str,
    recipient: str,
    include_inactive: bool = False,
) -> list[Reminder]:
    stmt = select(Reminder).where(
        Reminder.channel == str(channel).strip(),
        Reminder.recipient == str(recipient).strip(),
    )
    if not include_inactive:
        stmt = stmt.where(Reminder.is_active.is_(True))
    stmt = stmt.order_by(Reminder.next_run_at.asc(), Reminder.id.asc())
    return list(session.scalars(stmt).all())


def update_reminder(
    session: Session,
    *,
    reminder_id: int,
    channel: str,
    recipient: str,
    default_time: time,
    now: datetime,
    tz_name: str = DEFAULT_TIMEZONE,
    message: str | None = None,
    schedule_type: str | None = None,
    spec_input: dict[str, Any] | None = None,
    is_active: bool | None = None,
) -> Reminder | None:
    stmt = select(Reminder).where(
        Reminder.id == int(reminder_id),
        Reminder.channel == str(channel).strip(),
        Reminder.recipient == str(recipient).strip(),
    )
    reminder = session.scalar(stmt)
    if reminder is None:
        return None

    if message is not None:
        clean_message = str(message).strip()
        if not clean_message:
            raise ValueError("Isi pesan pengingat tidak boleh kosong.")
        reminder.message = clean_message

    if schedule_type is not None or spec_input is not None:
        target_type = schedule_type or reminder.schedule_type
        merged_spec = (
            dict(reminder.spec_dict())
            if target_type == reminder.schedule_type
            else {}
        )
        if spec_input:
            for k, v in spec_input.items():
                if v is not None:
                    merged_spec[k] = v
        stype, spec, next_run = normalize_schedule(
            schedule_type=target_type,
            spec_input=merged_spec,
            default_time=default_time,
            now=now,
            tz_name=tz_name,
        )
        reminder.schedule_type = stype
        reminder.schedule_spec = json.dumps(spec, ensure_ascii=False)
        reminder.next_run_at = next_run
        reminder.last_status = "pending"
        reminder.last_error = None

    if is_active is not None:
        reminder.is_active = bool(is_active)
        if reminder.is_active and reminder.next_run_at is None:
            spec = reminder.spec_dict()
            next_run = compute_next_run(reminder.schedule_type, spec, now)
            if next_run is None:
                raise ValueError(
                    "Pengingat sekali jalan yang sudah selesai tidak dapat "
                    "diaktifkan kembali tanpa waktu 'run_at' baru."
                )
            reminder.next_run_at = next_run

    reminder.updated_at = now
    session.commit()
    session.refresh(reminder)
    return reminder


def delete_reminder(
    session: Session,
    *,
    reminder_id: int,
    channel: str,
    recipient: str,
) -> Reminder | None:
    stmt = select(Reminder).where(
        Reminder.id == int(reminder_id),
        Reminder.channel == str(channel).strip(),
        Reminder.recipient == str(recipient).strip(),
    )
    reminder = session.scalar(stmt)
    if reminder is None:
        return None
    session.delete(reminder)
    session.commit()
    return reminder
