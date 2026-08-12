"""HTTP layer: Basic auth, global rate limiting, retries with backoff.

Every request — including retries — passes through the shared token bucket,
so the global TPS cap holds no matter which job is running.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import logging
import random

import httpx

from .config import Settings
from .rate_limit import AsyncTokenBucket

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        body: str = "",
        error_code: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.body = body
        self.error_code = error_code


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return max(0.0, (when - dt.datetime.now(dt.timezone.utc)).total_seconds())


def extract_error_code(response: httpx.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    if isinstance(data, dict):
        code = data.get("errorCode") or data.get("error_code")
        return str(code) if code is not None else None
    return None


class ControlCenterClient:
    def __init__(
        self,
        settings: Settings,
        bucket: AsyncTokenBucket,
        *,
        client: httpx.AsyncClient | None = None,
        sleep=asyncio.sleep,
        rng=random.random,
    ):
        self._settings = settings
        self._bucket = bucket
        self._sleep = sleep
        self._rng = rng
        self._client = client or httpx.AsyncClient(
            base_url=settings.base_url,
            auth=(settings.username, settings.api_key),
            timeout=settings.http_timeout,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _backoff(self, attempt: int) -> float:
        # Exponential backoff with full jitter, capped.
        cap = min(self._settings.backoff_cap, self._settings.backoff_base * (2**attempt))
        return cap * self._rng()

    async def get_json(self, path: str, params: dict | None = None) -> dict:
        s = self._settings
        last_error = "unknown"
        for attempt in range(s.max_attempts):
            await self._bucket.acquire()
            try:
                response = await self._client.get(path, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"transport error: {exc!r}"
                delay = self._backoff(attempt)
                log.warning(
                    "GET %s failed (%s); retry %d/%d in %.1fs",
                    path, exc.__class__.__name__, attempt + 1, s.max_attempts, delay,
                )
                await self._sleep(delay)
                continue

            if response.status_code == 200:
                return response.json()

            error_code = extract_error_code(response)
            retryable = response.status_code in RETRYABLE_STATUS or (
                error_code is not None and error_code in s.throttle_error_codes
            )
            if not retryable:
                raise ApiError(
                    f"GET {path} -> HTTP {response.status_code}",
                    status_code=response.status_code,
                    body=response.text[:2000],
                    error_code=error_code,
                )

            last_error = f"HTTP {response.status_code} {response.text[:200]}"
            delay = parse_retry_after(response.headers.get("Retry-After"))
            if delay is None:
                delay = self._backoff(attempt)
            log.warning(
                "GET %s -> HTTP %d; retry %d/%d in %.1fs",
                path, response.status_code, attempt + 1, s.max_attempts, delay,
            )
            await self._sleep(delay)

        raise ApiError(f"GET {path} failed after {s.max_attempts} attempts: {last_error}")
