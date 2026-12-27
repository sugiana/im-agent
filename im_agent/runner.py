from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import logging
from pathlib import Path
import re
import subprocess
import time
from typing import Iterator

from im_agent.config import AppConfig


log = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"\{(to|message)\}")


@dataclass(frozen=True)
class ExecutionResult:
    returncode: int
    stdout: str
    stderr: str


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


@contextmanager
def channel_lock(lock_path: Path) -> Iterator[None]:
    """Acquire an exclusive OS-level file lock safe for both threads and
    processes."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class ChannelRunner:
    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def send(
            self, channel_name: str, to: str, message: str) -> ExecutionResult:
        channel = self.config.channels[channel_name]
        cmd = build_command(channel.command_template, to=to, message=message)

        started_wait = time.monotonic()
        with channel_lock(channel.lock_path):
            lock_wait_ms = (time.monotonic() - started_wait) * 1000.0
            started_exec = time.monotonic()
            log.info((
                'Sending via channel=%s to="%s" message_len=%d '
                'lock_wait_ms=%.1f'),
                channel_name,
                to,
                len(message),
                lock_wait_ms,
            )
            log.debug(f'Run: {cmd}')
            proc = subprocess.run(
                cmd,
                shell=False,
                capture_output=True,
                text=True,
                timeout=self.config.timeout,
                check=False,
            )
            exec_ms = (time.monotonic() - started_exec) * 1000.0
            log.info(
                'Completed channel=%s to="%s" returncode=%d exec_ms=%.1f',
                channel_name,
                to,
                proc.returncode,
                exec_ms,
            )
            return ExecutionResult(
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
            )
