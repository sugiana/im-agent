from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shlex
from typing import Any, Mapping


CHANNEL_PREFIX = "channel."
READ_CHANNEL_PREFIX = "read_"
DEFAULT_TIMEOUT = 30.0
DEFAULT_READER_INTERVAL = 5.0
DEFAULT_READER_TIMEOUT = 10.0
DEFAULT_LOCK_DIR = "/tmp"
_SAFE_LOCK_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class ChannelConfig:
    name: str
    command_template: tuple[str, ...]
    lock_path: Path


@dataclass(frozen=True)
class ReaderConfig:
    name: str
    target_channel: str
    command: tuple[str, ...]
    lock_path: Path
    interval: float
    timeout: float


@dataclass(frozen=True)
class AppConfig:
    channels: dict[str, ChannelConfig]
    readers: dict[str, ReaderConfig]
    timeout: float
    lock_dir: Path


def _parse_positive_float(
    raw: Any,
    *,
    setting_name: str,
    default: float,
) -> float:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {setting_name} value: {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{setting_name} must be positive, got: {value}")
    return value


def _sanitize_lock_name(channel_name: str) -> str:
    return _SAFE_LOCK_NAME_RE.sub("_", channel_name)


def _lock_path_for(lock_dir: Path, channel_name: str) -> Path:
    return lock_dir / f"im-agent-{_sanitize_lock_name(channel_name)}.lock"


def load_config(settings: Mapping[str, Any]) -> AppConfig:
    timeout = _parse_positive_float(
        settings.get("command.timeout"),
        setting_name="command.timeout",
        default=DEFAULT_TIMEOUT,
    )
    default_reader_interval = _parse_positive_float(
        settings.get("reader.interval"),
        setting_name="reader.interval",
        default=DEFAULT_READER_INTERVAL,
    )
    default_reader_timeout = _parse_positive_float(
        settings.get("reader.timeout"),
        setting_name="reader.timeout",
        default=DEFAULT_READER_TIMEOUT,
    )
    raw_lock_dir = str(settings.get("lock.dir", DEFAULT_LOCK_DIR)).strip()
    lock_dir = Path(raw_lock_dir or DEFAULT_LOCK_DIR)

    channels: dict[str, ChannelConfig] = {}
    readers: dict[str, ReaderConfig] = {}

    for key, raw_value in settings.items():
        if not key.startswith(CHANNEL_PREFIX):
            continue
        channel_name = key[len(CHANNEL_PREFIX):].strip()
        if not channel_name:
            raise ValueError(f"Empty channel name in setting {key!r}")

        command_str = str(raw_value or "").strip()
        if not command_str:
            raise ValueError(
                f"Empty command template for channel {channel_name!r}")

        tokens = tuple(shlex.split(command_str))
        if not tokens:
            raise ValueError(
                f"Empty command tokens for channel {channel_name!r}")

        if channel_name.startswith(READ_CHANNEL_PREFIX):
            target_channel = channel_name[len(READ_CHANNEL_PREFIX):].strip()
            if not target_channel:
                raise ValueError(
                    f"Empty target channel in reader setting {key!r}")

            interval_key = f"reader.{target_channel}.interval"
            timeout_key = f"reader.{target_channel}.timeout"
            reader_interval = _parse_positive_float(
                settings.get(interval_key),
                setting_name=interval_key,
                default=default_reader_interval,
            )
            reader_timeout = _parse_positive_float(
                settings.get(timeout_key),
                setting_name=timeout_key,
                default=default_reader_timeout,
            )
            readers[channel_name] = ReaderConfig(
                name=channel_name,
                target_channel=target_channel,
                command=tokens,
                lock_path=_lock_path_for(lock_dir, target_channel),
                interval=reader_interval,
                timeout=reader_timeout,
            )
            continue

        channels[channel_name] = ChannelConfig(
            name=channel_name,
            command_template=tokens,
            lock_path=_lock_path_for(lock_dir, channel_name),
        )

    return AppConfig(
        channels=channels,
        readers=readers,
        timeout=timeout,
        lock_dir=lock_dir,
    )
