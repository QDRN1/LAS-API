"""Async token bucket enforcing a global request-rate cap.

Capacity defaults to 1 so requests are evenly spaced with no bursts: at the
default 1.8 tokens/sec every acquire lands at least ~0.55s after the previous
one, which also respects Control Center's "one active call at a time"
guidance when combined with the single sequential worker.
"""
from __future__ import annotations

import asyncio
import time

_EPS = 1e-9


class AsyncTokenBucket:
    def __init__(
        self,
        rate: float,
        capacity: float = 1.0,
        *,
        clock=time.monotonic,
        sleep=asyncio.sleep,
    ):
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = rate
        self.capacity = capacity
        self._tokens = capacity
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
        self._last = now

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                self._refill()
                if self._tokens >= 1.0 - _EPS:
                    self._tokens -= 1.0
                    return
                await self._sleep((1.0 - self._tokens) / self.rate)
