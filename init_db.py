from __future__ import annotations

import logging
import sys

from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )
from sqlalchemy.engine import Engine

import chat_history  # noqa: F401 - register ChatMessage table on Base
import reminders  # noqa: F401 - register Reminder table on Base
from db import (
    Base,
    create_db_engine,
    get_db_url,
    )


log = logging.getLogger(__name__)


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(engine)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(
            "Penggunaan: python3 init_db.py <file_konfigurasi.ini>",
            file=sys.stderr,
        )
        return 2

    conf_file = args[0]
    setup_logging(conf_file)
    cf = get_appsettings(conf_file)
    db_url = get_db_url(cf)

    engine = create_db_engine(cf)
    try:
        init_db(engine)
        log.info("Inisialisasi database selesai: %s", db_url)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
