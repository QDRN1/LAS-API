"""Configuration loaded from environment variables / a .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_TPS_LIMIT = 1.8


@dataclass(frozen=True)
class Settings:
    base_url: str
    username: str
    api_key: str
    tps_limit: float = DEFAULT_TPS_LIMIT
    db_path: str = "./las_usage.db"
    account_id: str | None = None
    cycle_start_day: int = 1
    max_history_cycles: int = 12
    http_timeout: float = 30.0
    cycle_date_suffix: str = "Z"
    page_size: int = 50
    max_attempts: int = 8
    backoff_base: float = 2.0
    backoff_cap: float = 300.0
    throttle_error_codes: frozenset = frozenset()
    history_error_codes: frozenset = frozenset({"10000032"})

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> "Settings":
        if env_file:
            load_dotenv(env_file)

        def required(name: str) -> str:
            value = os.environ.get(name, "").strip()
            if not value:
                raise SystemExit(f"missing required environment variable {name}")
            return value

        def codes(name: str, default: str = "") -> frozenset:
            raw = os.environ.get(name, default)
            return frozenset(c.strip() for c in raw.split(",") if c.strip())

        return cls(
            base_url=required("LAS_API_BASE_URL").rstrip("/"),
            username=required("LAS_API_USERNAME"),
            api_key=required("LAS_API_KEY"),
            tps_limit=float(os.environ.get("LAS_TPS_LIMIT", DEFAULT_TPS_LIMIT)),
            db_path=os.environ.get("LAS_DB_PATH", "./las_usage.db"),
            account_id=os.environ.get("LAS_ACCOUNT_ID") or None,
            cycle_start_day=int(os.environ.get("LAS_CYCLE_START_DAY", "1")),
            max_history_cycles=int(os.environ.get("LAS_MAX_HISTORY_CYCLES", "12")),
            http_timeout=float(os.environ.get("LAS_HTTP_TIMEOUT", "30")),
            cycle_date_suffix=os.environ.get("LAS_CYCLE_DATE_SUFFIX", "Z"),
            page_size=int(os.environ.get("LAS_PAGE_SIZE", "50")),
            throttle_error_codes=codes("LAS_THROTTLE_ERROR_CODES"),
            history_error_codes=codes("LAS_HISTORY_ERROR_CODES", "10000032"),
        )
