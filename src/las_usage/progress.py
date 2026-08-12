"""Periodic throughput / ETA / error-count logging for long-running jobs."""
from __future__ import annotations

import logging
import time

log = logging.getLogger(__name__)


class Progress:
    def __init__(
        self,
        label: str,
        total: int | None = None,
        *,
        interval: float = 30.0,
        clock=time.monotonic,
    ):
        self.label = label
        self.total = total
        self.interval = interval
        self._clock = clock
        self._start = clock()
        self._last_log = self._start
        self.done = 0
        self.errors = 0

    def tick(self, error: bool = False) -> None:
        self.done += 1
        if error:
            self.errors += 1
        now = self._clock()
        if now - self._last_log >= self.interval:
            self._last_log = now
            self._log(now)

    def _log(self, now: float) -> None:
        elapsed = max(now - self._start, 1e-9)
        rate = self.done / elapsed
        message = f"{self.label}: {self.done} done, {self.errors} errors, {rate:.2f} calls/s"
        if self.total and rate > 0:
            remaining = max(self.total - self.done, 0)
            message += f", ETA {remaining / rate / 60:.0f} min"
        log.info(message)

    def finish(self) -> None:
        self._log(self._clock())
