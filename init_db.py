from __future__ import annotations

import logging
import sys

from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )
from sqlalchemy.engine import Engine

from reminders import (
    Base,
    create_db_engine,
    load_scheduler_config,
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
    cfg = load_scheduler_config(cf)

    engine = create_db_engine(cfg.db_url)
    try:
        init_db(engine)
        log.info("Inisialisasi database selesai: %s", cfg.db_url)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
