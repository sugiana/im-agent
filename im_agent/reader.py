from __future__ import annotations

import logging
import subprocess
import threading

from im_agent.config import AppConfig, ReaderConfig
from im_agent.runner import channel_lock


log = logging.getLogger(__name__)


class ReaderWorker:
    """Periodically runs a one-shot reader CLI while sharing its channel
    lock."""

    def __init__(self, config: ReaderConfig) -> None:
        self.config = config
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> int | None:
        try:
            with channel_lock(self.config.lock_path):
                proc = subprocess.run(
                    list(self.config.command),
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=self.config.timeout,
                    check=False,
                )
        except subprocess.TimeoutExpired:
            log.error(
                "Reader %s (target=%s) timed out after %.1fs",
                self.config.name,
                self.config.target_channel,
                self.config.timeout,
            )
            return None
        except OSError as exc:
            log.error(
                "Reader %s (target=%s) execution error: %s",
                self.config.name,
                self.config.target_channel,
                exc,
            )
            return None
        except Exception:
            log.exception(
                "Unexpected error in reader %s (target=%s)",
                self.config.name,
                self.config.target_channel,
            )
            return None

        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            if detail:
                log.error(
                    "Reader %s (target=%s) failed returncode=%d output=%s",
                    self.config.name,
                    self.config.target_channel,
                    proc.returncode,
                    detail,
                )
            else:
                log.error(
                    "Reader %s (target=%s) failed returncode=%d",
                    self.config.name,
                    self.config.target_channel,
                    proc.returncode,
                )
        return proc.returncode

    def _loop(self) -> None:
        while not self._stop_event.wait(self.config.interval):
            self.run_once()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"reader-{self.config.target_channel}",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)


class ReaderManager:
    def __init__(self, config: AppConfig) -> None:
        self.workers: dict[str, ReaderWorker] = {
            name: ReaderWorker(reader_cfg)
            for name, reader_cfg in config.readers.items()
        }

    def start(self) -> None:
        for worker in self.workers.values():
            log.info((
                "Starting background reader=%s target=%s interval=%.1fs "
                "timeout=%.1fs"),
                worker.config.name,
                worker.config.target_channel,
                worker.config.interval,
                worker.config.timeout,
            )
            worker.start()

    def stop(self, timeout: float = 5.0) -> None:
        for worker in self.workers.values():
            worker.stop(timeout=timeout)
