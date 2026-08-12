import dataclasses

import httpx
import pytest
import respx
from httpx import Response

from las_usage.http_client import ApiError, ControlCenterClient
from tests.conftest import BASE, NullBucket


class SleepRecorder:
    def __init__(self):
        self.delays = []

    async def __call__(self, delay):
        self.delays.append(delay)


def make_client(settings, sleeper=None):
    return ControlCenterClient(
        settings, NullBucket(), sleep=sleeper or SleepRecorder(), rng=lambda: 1.0
    )


@respx.mock
async def test_retries_5xx_then_succeeds(settings):
    sleeper = SleepRecorder()
    client = make_client(settings, sleeper)
    route = respx.get(f"{BASE}/devices").mock(
        side_effect=[Response(500), Response(502), Response(200, json={"ok": True})]
    )
    assert await client.get_json("/devices") == {"ok": True}
    assert route.call_count == 3
    assert len(sleeper.delays) == 2


@respx.mock
async def test_honors_retry_after_seconds(settings):
    sleeper = SleepRecorder()
    client = make_client(settings, sleeper)
    respx.get(f"{BASE}/devices").mock(
        side_effect=[
            Response(429, headers={"Retry-After": "7"}),
            Response(200, json={}),
        ]
    )
    await client.get_json("/devices")
    assert sleeper.delays == [7.0]


@respx.mock
async def test_retries_transport_errors(settings):
    client = make_client(settings)
    route = respx.get(f"{BASE}/devices").mock(
        side_effect=[httpx.ConnectError("boom"), Response(200, json={"ok": 1})]
    )
    assert await client.get_json("/devices") == {"ok": 1}
    assert route.call_count == 2


@respx.mock
async def test_auth_error_fails_fast(settings):
    client = make_client(settings)
    route = respx.get(f"{BASE}/devices").mock(return_value=Response(401, text="bad creds"))
    with pytest.raises(ApiError) as exc_info:
        await client.get_json("/devices")
    assert exc_info.value.status_code == 401
    assert route.call_count == 1


@respx.mock
async def test_gives_up_after_max_attempts(settings):
    client = make_client(settings)
    route = respx.get(f"{BASE}/devices").mock(return_value=Response(503))
    with pytest.raises(ApiError):
        await client.get_json("/devices")
    assert route.call_count == settings.max_attempts


@respx.mock
async def test_throttle_error_body_is_retried(settings):
    throttling = dataclasses.replace(
        settings, throttle_error_codes=frozenset({"1000001"})
    )
    client = make_client(throttling)
    route = respx.get(f"{BASE}/devices").mock(
        side_effect=[
            Response(400, json={"errorCode": "1000001"}),
            Response(200, json={"ok": 1}),
        ]
    )
    assert await client.get_json("/devices") == {"ok": 1}
    assert route.call_count == 2
