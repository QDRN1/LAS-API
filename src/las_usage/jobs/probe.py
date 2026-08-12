"""Discover how many closed billing cycles the tenant's API actually serves.

The per-device history endpoint is documented at current + 2 prior cycles;
the bulk /usages endpoint's depth is undocumented and varies by instance.
Probing a few sample rate plans before a multi-hour backfill avoids
seeding thousands of tasks the API will reject.
"""
from __future__ import annotations

import datetime as dt
import logging

from .. import api, cycles, db
from ..config import Settings
from ..http_client import ApiError, ControlCenterClient
from .backfill import PROBED_DEPTH_KEY

log = logging.getLogger(__name__)


async def run(
    settings: Settings,
    client: ControlCenterClient,
    conn,
    *,
    sample_plans: int = 3,
    today: dt.date | None = None,
) -> int:
    plans = [
        row["rate_plan"]
        for row in conn.execute(
            "SELECT DISTINCT rate_plan FROM devices "
            "WHERE rate_plan IS NOT NULL ORDER BY rate_plan LIMIT ?",
            (sample_plans,),
        )
    ]
    if not plans:
        raise SystemExit("no devices in the database — run `las-usage sync-devices` first")

    cycle_dates = cycles.closed_cycle_starts(
        today or dt.date.today(), settings.cycle_start_day, settings.max_history_cycles
    )
    max_depth = 0
    for plan in plans:
        depth = 0
        for cycle in cycle_dates:
            api_cycle = api.format_cycle_date(cycle, settings.cycle_date_suffix)
            try:
                await api.get_usage_by_rate_plan(
                    client,
                    rate_plan=plan,
                    cycle_start=api_cycle,
                    page_number=1,
                    page_size=1,
                )
            except ApiError as exc:
                log.info(
                    "plan %s: cycle %s not served (%s) — depth %d",
                    plan, cycle, exc, depth,
                )
                break
            depth += 1
        else:
            log.info("plan %s: all %d probed cycles served", plan, depth)
        max_depth = max(max_depth, depth)

    db.set_meta(conn, PROBED_DEPTH_KEY, str(max_depth))
    conn.commit()
    log.info("probed reachable history: %d closed cycle(s)", max_depth)
    return max_depth
