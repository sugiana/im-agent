from __future__ import annotations

import json
import locale
from calendar import (
    day_abbr,
    day_name,
    different_locale,
    month_abbr,
    month_name,
    )
from datetime import (
    date,
    datetime,
    )
from typing import Any

from sqlalchemy.orm import Session

from reminders import (
    DEFAULT_TIMEZONE,
    Reminder,
    create_reminder as db_create_reminder,
    delete_reminder as db_delete_reminder,
    describe_schedule,
    get_engine,
    list_reminders as db_list_reminders,
    load_scheduler_config,
    now_local,
    update_reminder as db_update_reminder,
    )
from weton import Weton


_DAY_NAMES_ID = (
    "Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"
)
_MONTH_NAMES_ID = (
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


def day_name_from_locale(day_id, locale_name='id_ID.utf8', short=False):
    try:
        with different_locale(locale_name):
            if short:
                return day_abbr[day_id]
            return day_name[day_id]
    except locale.Error:
        name = _DAY_NAMES_ID[day_id]
        return name[:3] if short else name


def get_day_name(dt: date):
    day_id = dt.weekday()
    return day_name_from_locale(day_id)


def month_name_from_locale(month_id, locale_name='id_ID.utf8', short=False):
    try:
        with different_locale(locale_name):
            if short:
                return month_abbr[month_id]
            return month_name[month_id]
    except locale.Error:
        name = _MONTH_NAMES_ID[month_id]
        return name[:3] if short else name


def get_month_name(dt: date):
    return month_name_from_locale(dt.month)


def formatted_date(dt: date):
    d_name = get_day_name(dt)
    m_name = get_month_name(dt)
    return f'{d_name}, {dt.day} {m_name} {dt.year}'


def formatted_datetime(dt: datetime) -> str:
    return f"{formatted_date(dt.date())} pukul {dt.strftime('%H:%M')}"


def parse_date(dt_str: str) -> date:
    dt_str = str(dt_str).strip()
    try:
        return date.fromisoformat(dt_str)
    except ValueError:
        return datetime.strptime(dt_str, '%d-%m-%Y').date()


def get_weton(dt: date) -> str:
    w = Weton(dt)
    return (
        f'{formatted_date(dt)}: {w.nama_hari} {w.nama_pasaran} '
        f'(neptu hari {w.nilai_hari} + pasaran {w.nilai_pasaran} '
        f'= {w.nilai_weton})')


def _get_now(context: dict[str, Any] | None) -> datetime:
    if context and isinstance(context.get("now"), datetime):
        return context["now"]
    tz_name = DEFAULT_TIMEZONE
    if context and isinstance(context.get("cf"), dict):
        tz_name = str(
            context["cf"].get("scheduler.timezone", DEFAULT_TIMEZONE)
        ).strip() or DEFAULT_TIMEZONE
    return now_local(tz_name)


def _format_reminder_line(r: Reminder, number: int | None = None) -> str:
    spec = r.spec_dict()
    jadwal = describe_schedule(r.schedule_type, spec)
    next_str = (
        formatted_datetime(r.next_run_at)
        if r.next_run_at is not None
        else "tidak terjadwal"
    )
    status = "aktif" if r.is_active else "nonaktif"
    prefix = f"{number}. " if number is not None else ""
    return (
        f"{prefix}ID {r.id} - {r.message}\n"
        f"   Jadwal: {jadwal}\n"
        f"   Berikutnya: {next_str}\n"
        f"   Status: {status} ({r.last_status})"
    )


def _extract_spec_input(args: dict[str, Any]) -> dict[str, Any]:
    spec_keys = (
        "run_at",
        "cron_expr",
        "expr",
        "every",
        "unit",
        "start_at",
        "hari",
        "pasaran",
        "offset_days",
        "time",
    )
    return {
        k: args[k]
        for k in spec_keys
        if k in args and args[k] is not None
    }


def _run_reminder_tool(
    name: str,
    args: dict[str, Any],
    context: dict[str, Any] | None,
) -> str:
    if not context or not context.get("cf"):
        return "Fitur pengingat tidak tersedia: konfigurasi tidak ditemukan."
    channel = str(context.get("channel") or "").strip()
    recipient = str(context.get("recipient") or "").strip()
    if not channel or not recipient:
        return "Fitur pengingat tidak tersedia: identitas pengguna tidak ada."

    try:
        cfg = load_scheduler_config(context["cf"])
    except ValueError as exc:
        return f"Konfigurasi pengingat belum lengkap: {exc}"

    now = _get_now(context)
    engine = get_engine(context["cf"])

    with Session(engine) as session:
        if name == "create_reminder":
            try:
                reminder = db_create_reminder(
                    session,
                    channel=channel,
                    recipient=recipient,
                    message=args.get("message", ""),
                    schedule_type=args.get("schedule_type", ""),
                    spec_input=_extract_spec_input(args),
                    default_time=cfg.default_time,
                    now=now,
                    tz_name=cfg.timezone,
                )
            except ValueError as exc:
                return f"Gagal membuat pengingat: {exc}"
            return (
                f"Pengingat berhasil disimpan. "
                f"{_format_reminder_line(reminder)}"
            )

        if name == "list_reminders":
            include_inactive = bool(args.get("include_inactive", False))
            items = db_list_reminders(
                session,
                channel=channel,
                recipient=recipient,
                include_inactive=include_inactive,
            )
            if not items:
                return "Anda belum memiliki pengingat yang tersimpan."
            lines = [
                _format_reminder_line(r, number=idx)
                for idx, r in enumerate(items, start=1)
            ]
            return "Daftar pengingat Anda:\n\n" + "\n\n".join(lines)

        if name == "update_reminder":
            raw_id = args.get("reminder_id")
            try:
                reminder_id = int(raw_id)
            except (TypeError, ValueError):
                return "Parameter 'reminder_id' harus berupa angka."
            spec_input = _extract_spec_input(args)
            try:
                updated = db_update_reminder(
                    session,
                    reminder_id=reminder_id,
                    channel=channel,
                    recipient=recipient,
                    default_time=cfg.default_time,
                    now=now,
                    tz_name=cfg.timezone,
                    message=args.get("message"),
                    schedule_type=args.get("schedule_type"),
                    spec_input=spec_input or None,
                    is_active=args.get("is_active"),
                )
            except ValueError as exc:
                return f"Gagal mengubah pengingat: {exc}"
            if updated is None:
                return (
                    f"Pengingat dengan ID {reminder_id} tidak ditemukan "
                    "untuk akun Anda."
                )
            return (
                f"Pengingat berhasil diperbarui. "
                f"{_format_reminder_line(updated)}"
            )

        if name == "delete_reminder":
            raw_id = args.get("reminder_id")
            try:
                reminder_id = int(raw_id)
            except (TypeError, ValueError):
                return "Parameter 'reminder_id' harus berupa angka."
            deleted = db_delete_reminder(
                session,
                reminder_id=reminder_id,
                channel=channel,
                recipient=recipient,
            )
            if deleted is None:
                return (
                    f"Pengingat dengan ID {reminder_id} tidak ditemukan "
                    "untuk akun Anda."
                )
            return (
                f"Pengingat ID {deleted.id} (\"{deleted.message}\") "
                "berhasil dihapus."
            )

    return f"Unknown reminder tool: {name}"


def run_tool(
    name: str,
    raw_arguments: str,
    context: dict[str, Any] | None = None,
) -> str:
    args: dict[str, Any] = {}
    if raw_arguments:
        try:
            parsed = json.loads(raw_arguments)
            if isinstance(parsed, dict):
                args = parsed
        except json.JSONDecodeError:
            args = {}

    if name == "current_datetime":
        now = _get_now(context)
        return (
            f"{formatted_datetime(now)} "
            f"(ISO: {now.strftime('%Y-%m-%d %H:%M')}) | "
            f"Weton: {get_weton(now.date())}"
        )

    if name in ('formatted_date', 'get_weton'):
        dt_str = args.get('dt')
        try:
            dt = parse_date(dt_str) if dt_str else _get_now(context).date()
        except ValueError:
            return (
                f'Format tanggal tidak valid: {dt_str}. '
                'Gunakan format YYYY-MM-DD.')
        if name == 'formatted_date':
            return formatted_date(dt)
        return get_weton(dt)

    if name in (
        'create_reminder',
        'list_reminders',
        'update_reminder',
        'delete_reminder',
    ):
        return _run_reminder_tool(name, args, context)

    return f'Unknown tool: {name}'


CURRENT_DATETIME_TOOL_DESC = (
    'Mengembalikan tanggal, jam saat ini (HH:MM), format ISO '
    '(YYYY-MM-DD HH:MM), dan weton hari ini. Wajib dipanggil sebelum '
    'membuat pengingat yang menggunakan waktu relatif seperti "besok", '
    '"2 jam lagi", atau "nanti sore".'
)
CURRENT_DATETIME_TOOL_PARAMS = dict(
    type='object', properties=dict(), required=[])

DATE_TOOL_DESC = (
    'Mengembalikan nama hari dan tanggal saat ini dalam bahasa Indonesia '
    '(contoh: "Senin, 1 Januari 2024"). Wajib dipanggil ketika pengguna '
    'menanyakan hari atau tanggal sekarang.')
DATE_TOOL_PARAMS = dict(type='object', properties=dict(), required=[])

WETON_TOOL_DESC = (
    'Menghitung weton Jawa (hari, pasaran Legi/Pahing/Pon/Wage/Kliwon, '
    'serta nilai/neptu hari, pasaran, dan total weton) untuk suatu tanggal. '
    'Wajib dipanggil ketika pengguna menanyakan weton, pasaran Jawa, atau '
    'neptu suatu tanggal.')
WETON_TOOL_PARAMS = dict(
    type='object',
    properties=dict(
        dt=dict(
            type='string',
            description=(
                'Tanggal yang dicari wetonnya dalam format YYYY-MM-DD '
                '(contoh: "1945-08-17"). Kosongkan untuk tanggal hari ini.'))),
    required=[])

CREATE_REMINDER_TOOL_DESC = (
    'Membuat pengingat (sekali jalan atau berulang) untuk pengguna yang '
    'sedang mengirim pesan. Penerima dan channel otomatis diarahkan ke '
    'pengguna sendiri. Jika pengguna tidak menyebut jam, kosongkan parameter '
    '"time" agar memakai jam default sistem. Untuk jadwal weton seperti '
    '"sehari sebelum Jumat Legi", gunakan schedule_type="weton", '
    'hari="Jumat", pasaran="Legi", offset_days=-1. Untuk "malam Jumat '
    'Kliwon", gunakan hari="Jumat", pasaran="Kliwon", offset_days=-1 dengan '
    'jam malam sesuai permintaan pengguna.'
)
_REMINDER_SCHEDULE_PROPS = dict(
    message=dict(
        type='string',
        description='Isi pesan pengingat yang akan dikirimkan ke pengguna.'),
    schedule_type=dict(
        type='string',
        enum=['once', 'cron', 'interval', 'weton'],
        description=(
            'Tipe jadwal: "once" (sekali jalan), "cron" (berulang dengan '
            'ekspresi cron 5 field), "interval" (berulang tiap N menit/jam/'
            'hari/minggu), atau "weton" (berulang berdasarkan weton/pasaran '
            'Jawa, mendukung offset_days).')),
    run_at=dict(
        type='string',
        description=(
            'Untuk schedule_type="once": waktu pengiriman dalam format '
            '"YYYY-MM-DD HH:MM" atau "YYYY-MM-DD" (jika tanpa jam akan '
            'memakai jam default).')),
    cron_expr=dict(
        type='string',
        description=(
            'Untuk schedule_type="cron": ekspresi cron 5 field standar '
            '"menit jam tanggal bulan hari", contoh "0 8 * * 1-5" untuk '
            'Senin-Jumat pukul 08:00.')),
    every=dict(
        type='integer',
        description='Untuk schedule_type="interval": angka jeda (>= 1).'),
    unit=dict(
        type='string',
        enum=['minutes', 'hours', 'days', 'weeks'],
        description='Untuk schedule_type="interval": satuan waktu.'),
    start_at=dict(
        type='string',
        description=(
            'Opsional untuk schedule_type="interval": waktu mulai pertama '
            'dalam format "YYYY-MM-DD HH:MM" atau "YYYY-MM-DD".')),
    hari=dict(
        type='string',
        description=(
            'Opsional untuk schedule_type="weton": nama hari Indonesia '
            '(Senin, Selasa, Rabu, Kamis, Jumat, Sabtu, Minggu). Kosongkan '
            'jika hanya berdasarkan pasaran tiap 5 hari.')),
    pasaran=dict(
        type='string',
        enum=['Legi', 'Pahing', 'Pon', 'Wage', 'Kliwon'],
        description='Untuk schedule_type="weton": nama pasaran Jawa.'),
    offset_days=dict(
        type='integer',
        description=(
            'Opsional untuk schedule_type="weton": selisih hari dari tanggal '
            'weton target (default 0). Contoh: -1 untuk sehari sebelumnya, '
            '1 untuk sehari setelahnya.')),
    time=dict(
        type='string',
        description=(
            'Opsional: jam pengiriman dalam format "HH:MM" (24 jam). '
            'Kosongkan jika pengguna tidak menyebutkan jam agar memakai '
            'jam default konfigurasi.')),
)
CREATE_REMINDER_TOOL_PARAMS = dict(
    type='object',
    properties=_REMINDER_SCHEDULE_PROPS,
    required=['message', 'schedule_type'],
)

LIST_REMINDER_TOOL_DESC = (
    'Menampilkan daftar pengingat milik pengguna yang sedang chat. '
    'Sajikan hasilnya kepada pengguna dalam bentuk daftar bernomor '
    '(1., 2., dst.), JANGAN gunakan tabel Markdown atau karakter "|".')
LIST_REMINDER_TOOL_PARAMS = dict(
    type='object',
    properties=dict(
        include_inactive=dict(
            type='boolean',
            description=(
                'Jika true, sertakan pengingat yang sudah selesai/nonaktif. '
                'Default false.'))),
    required=[])

UPDATE_REMINDER_TOOL_DESC = (
    'Mengubah pesan, jadwal, atau status aktif pengingat milik pengguna '
    'berdasarkan ID. Panggil list_reminders terlebih dahulu jika ID belum '
    'diketahui.')
UPDATE_REMINDER_TOOL_PARAMS = dict(
    type='object',
    properties=dict(
        reminder_id=dict(
            type='integer',
            description='ID pengingat yang akan diubah.'),
        is_active=dict(
            type='boolean',
            description='Opsional: set false untuk menonaktifkan, true untuk '
            'mengaktifkan kembali.'),
        **_REMINDER_SCHEDULE_PROPS,
    ),
    required=['reminder_id'],
)

DELETE_REMINDER_TOOL_DESC = (
    'Menghapus pengingat milik pengguna berdasarkan ID. Panggil '
    'list_reminders terlebih dahulu jika ID belum diketahui.')
DELETE_REMINDER_TOOL_PARAMS = dict(
    type='object',
    properties=dict(
        reminder_id=dict(
            type='integer',
            description='ID pengingat yang akan dihapus.')),
    required=['reminder_id'],
)

TOOLS = [
    dict(
        type='function',
        function=dict(
            name='current_datetime',
            description=CURRENT_DATETIME_TOOL_DESC,
            parameters=CURRENT_DATETIME_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='formatted_date',
            description=DATE_TOOL_DESC,
            parameters=DATE_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='get_weton',
            description=WETON_TOOL_DESC,
            parameters=WETON_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='create_reminder',
            description=CREATE_REMINDER_TOOL_DESC,
            parameters=CREATE_REMINDER_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='list_reminders',
            description=LIST_REMINDER_TOOL_DESC,
            parameters=LIST_REMINDER_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='update_reminder',
            description=UPDATE_REMINDER_TOOL_DESC,
            parameters=UPDATE_REMINDER_TOOL_PARAMS)),
    dict(
        type='function',
        function=dict(
            name='delete_reminder',
            description=DELETE_REMINDER_TOOL_DESC,
            parameters=DELETE_REMINDER_TOOL_PARAMS)),
]
