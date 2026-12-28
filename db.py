from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import (
    engine_from_config,
    event,
    )
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase


DEFAULT_TIMEZONE = "Asia/Jakarta"

_ENGINES: dict[tuple[tuple[str, str], ...], Engine] = {}


class Base(DeclarativeBase):
    pass


def now_local(tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    return datetime.now(ZoneInfo(tz_name)).replace(tzinfo=None, microsecond=0)


def _normalize_settings(
    settings: dict[str, Any] | str,
    prefix: str = "sqlalchemy.",
) -> dict[str, Any]:
    if isinstance(settings, str):
        return {f"{prefix}url": settings}
    return dict(settings)


def get_db_url(
    settings: dict[str, Any],
    prefix: str = "sqlalchemy.",
) -> str:
    key = f"{prefix}url"
    db_url = str(settings.get(key, "")).strip()
    if not db_url:
        raise ValueError(f"Konfigurasi '{key}' wajib diisi.")
    return db_url


def create_db_engine(
    settings: dict[str, Any] | str,
    prefix: str = "sqlalchemy.",
) -> Engine:
    cfg = _normalize_settings(settings, prefix=prefix)
    db_url = get_db_url(cfg, prefix=prefix)

    kwargs: dict[str, Any] = {}
    if db_url.startswith("sqlite"):
        kwargs["connect_args"] = {"timeout": 30}
    elif f"{prefix}pool_pre_ping" not in cfg:
        kwargs["pool_pre_ping"] = True

    engine = engine_from_config(cfg, prefix=prefix, **kwargs)

    if db_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _connection_record):
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=30000")
            finally:
                cursor.close()

    return engine


def _engine_cache_key(
    cfg: dict[str, Any],
    prefix: str = "sqlalchemy.",
) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(
            (k, str(v).strip())
            for k, v in cfg.items()
            if k.startswith(prefix)
        )
    )


def get_engine(
    settings: dict[str, Any] | str,
    prefix: str = "sqlalchemy.",
) -> Engine:
    cfg = _normalize_settings(settings, prefix=prefix)
    get_db_url(cfg, prefix=prefix)
    key = _engine_cache_key(cfg, prefix=prefix)
    engine = _ENGINES.get(key)
    if engine is None:
        engine = create_db_engine(cfg, prefix=prefix)
        _ENGINES[key] = engine
    return engine


def dispose_engines() -> None:
    while _ENGINES:
        _, engine = _ENGINES.popitem()
        engine.dispose()
