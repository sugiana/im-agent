import json
from datetime import (
    date,
    datetime,
    )
from calendar import (
    different_locale,
    day_name,
    day_abbr,
    month_name,
    month_abbr,
    )
from weton import Weton


def day_name_from_locale(day_id, locale='id_ID.utf8', short=False):
    with different_locale(locale):
        if short:
            return day_abbr[day_id]
        return day_name[day_id]


def get_day_name(dt: date):
    day_id = dt.weekday()
    return day_name_from_locale(day_id)


def month_name_from_locale(month_id, locale='id_ID.utf8', short=False):
    with different_locale(locale):
        if short:
            return month_abbr[month_id]
        return month_name[month_id]


def get_month_name(dt: date):
    return month_name_from_locale(dt.month)


def formatted_date(dt: date):
    day_name = get_day_name(dt)
    month_name = get_month_name(dt)
    return f'{day_name}, {dt.day} {month_name} {dt.year}'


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


def run_tool(name: str, raw_arguments: str) -> str:
    args = {}
    if raw_arguments:
        try:
            args = json.loads(raw_arguments)
        except json.JSONDecodeError:
            args = {}
    if name in ('formatted_date', 'get_weton'):
        dt_str = args.get('dt') if isinstance(args, dict) else None
        try:
            dt = parse_date(dt_str) if dt_str else date.today()
        except ValueError:
            return (
                f'Format tanggal tidak valid: {dt_str}. '
                'Gunakan format YYYY-MM-DD.')
        if name == 'formatted_date':
            return formatted_date(dt)
        return get_weton(dt)
    return f'Unknown tool: {name}'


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

TOOLS = [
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
            parameters=WETON_TOOL_PARAMS))]
