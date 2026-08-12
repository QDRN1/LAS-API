import pytest

from las_usage import db as dbmod
from las_usage.config import Settings
from las_usage.http_client import ControlCenterClient

BASE = "https://restapi.test/rws/api/v1"


class NullBucket:
    async def acquire(self):
        return None


async def _no_sleep(_delay):
    return None


@pytest.fixture
def settings(tmp_path):
    return Settings(
        base_url=BASE,
        username="user",
        api_key="key",
        db_path=str(tmp_path / "test.db"),
        backoff_base=0.01,
        backoff_cap=0.05,
    )


@pytest.fixture
def conn(settings):
    connection = dbmod.connect(settings.db_path)
    yield connection
    connection.close()


@pytest.fixture
def client(settings):
    return ControlCenterClient(settings, NullBucket(), sleep=_no_sleep, rng=lambda: 1.0)
