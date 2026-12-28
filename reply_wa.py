import sys
import os
import json
import re
import shlex
from time import (
    time,
    sleep,
    )
from datetime import datetime
from logging import getLogger
from subprocess import run
from pathlib import Path
from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )
from whatsapp_formatter import convert_markdown_to_whatsapp
from common_reply import send


_PLACEHOLDER_RE = re.compile(r"\{(to|message)\}")


def build_command(
    template: tuple[str, ...],
    to: str,
    message: str,
) -> list[str]:
    values = {"to": to, "message": message}
    return [
        _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], part)
        for part in template
    ]


def remove_file(name: str, reason: str):
    log.debug(f'Hapus {name} karena {reason}')
    os.remove(name)


conf_file = sys.argv[1]
setup_logging(conf_file)
cf = get_appsettings(conf_file)

max_age = int(cf['reply.max_age'])
log = getLogger()

while True:
    sleep(1)
    target_dir = Path(cf['reply.wa_dir'])
    # Urutkan berdasarkan waktu
    items = sorted(target_dir.iterdir(), key=lambda x: x.stat().st_mtime)
    if not items:
        continue
    item = items[0]
    filename = os.path.join(target_dir, item.name)
    messages = []
    with open(filename) as f:
        d = json.load(f)
        for msg in d['pesan']:
            if d['chat'] != msg['pengirim']:
                break
            messages.append(msg)
    if not messages:
        remove_file(filename, 'dikirim ke grup')
        continue
    for msg in messages:
        pengirim = msg['pengirim']
        if pengirim[0] == '+':
            pengirim = "".join(ch for ch in pengirim if ch.isdigit())
        dt = datetime.strptime(msg['waktu'], '%Y-%m-%d %H:%M')
        age = dt.now() - dt
        log.info(f'Terima {msg}')
        if age.seconds > max_age:
            reason = (
                f'usia pesan lebih dari {max_age} detik '
                f'yaitu {age.seconds} detik')
            remove_file(filename, reason)
            continue
        remove_file(filename, 'akan diproses')
        answer = send(cf, pengirim, msg['isi'], channel='wa')
        answer = convert_markdown_to_whatsapp(answer)
        d = dict(penerima=pengirim, pesan=answer)
        log.info(f'Kirim {d}')
        template = tuple(shlex.split(cf['reply.wa']))
        cmd = build_command(template, to=pengirim, message=answer)
        log.debug(f'Execute: {cmd}')
        proc = run(
            cmd, shell=False, capture_output=True, text=True, timeout=30,
            check=False)
        if proc.returncode == 0:
            log.debug(f'Result: {[proc.stdout]}')
        else:
            log.error(f'Result: {proc.returncode}, {[proc.stderr]}')
