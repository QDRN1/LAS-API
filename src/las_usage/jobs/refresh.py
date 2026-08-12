"""Recurring refresh: incremental device sync + latest closed cycle(s).

Designed to run from cron shortly after each cycle close. Re-fetches the
previous cycle(s) once more (--settle-cycles) because carrier usage records
can trickle in after a cycle closes.
"""
from __future__ import annotations

import datetime as dt
import logging

from .. import api, cycles, db
from ..config import Settings
from ..http_client import ApiError, ControlCenterClient
from ..progress import Progress
from . import backfill, sync_devices

log = logging.getLogger(__name__)


async def run(
    settings: Settings,
    client: ControlCenterClient,
    conn,
    *,
    with_ctd: bool = False,
    settle_cycles: int = 1,
    today: dt.date | None = None,
) -> None:
    synced = await sync_devices.run(settings, client, conn)
    log.info("device sync: %d new/changed devices", synced)

    today = today or dt.date.today()
    cycle_list = [cycles.latest_closed_cycle_start(today, settings.cycle_start_day)]
    for _ in range(max(settle_cycles, 0)):
        cycle_list.append(
            cycles.previous_cycle_start(cycle_list[-1], settings.cycle_start_day)
        )
    log.info("refreshing cycles: %s", ", ".join(c.isoformat() for c in cycle_list))
    await backfill.run_bulk(settings, client, conn, cycle_list=cycle_list, force=True)

    if with_ctd:
        current_start = cycles.cycle_start_for(today, settings.cycle_start_day).isoformat()
        iccids = [row["iccid"] for row in conn.execute("SELECT iccid FROM devices ORDER BY iccid")]
        progress = Progress("refresh[ctd]", total=len(iccids))
        for iccid in iccids:
            try:
                data = await api.get_ctd_usage(client, iccid=iccid)
            except ApiError as exc:
                log.warning("ctdUsages failed for %s: %s", iccid, exc)
                progress.tick(error=True)
                continue
            row = api.normalize_usage_record(data, cycle_start=current_start, iccid=iccid)
            db.upsert_usage(conn, row, source_endpoint="ctdUsages", is_cycle_closed=0)
            conn.commit()
            progress.tick()
        progress.finish()
