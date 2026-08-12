"""Phase B: fetch usage per billing cycle, checkpointed in fetch_tasks.

Bulk strategy (default): GET /usages returns ~50 devices per call, iterated
as rate_plan x cycle x page tasks. Page N+1 is seeded lazily when page N
reports lastPage=false, so the task table stays exact for resume.

Per-device fallback: GET /devices/{iccid}/usageInZone, one call per
iccid x cycle — 12x more calls, used only if the bulk endpoint is
unavailable or unreliable on the tenant.
"""
from __future__ import annotations

import datetime as dt
import logging

from .. import api, cycles, db
from ..config import Settings
from ..http_client import ApiError, ControlCenterClient
from ..progress import Progress

log = logging.getLogger(__name__)

TASK_BULK = "rateplan_page"
TASK_DEVICE = "device_cycle"
PROBED_DEPTH_KEY = "probed_max_cycles"


def bulk_key(rate_plan: str, cycle_iso: str, page: int) -> str:
    return f"{rate_plan}|{cycle_iso}|{page:05d}"


def parse_bulk_key(key: str) -> tuple[str, str, int]:
    rate_plan, cycle_iso, page = key.rsplit("|", 2)
    return rate_plan, cycle_iso, int(page)


def device_key(iccid: str, cycle_iso: str) -> str:
    return f"{iccid}|{cycle_iso}"


def target_cycles(
    conn, settings: Settings, months: int | None, today: dt.date | None = None
) -> list[dt.date]:
    depth = months or settings.max_history_cycles
    probed = db.get_meta(conn, PROBED_DEPTH_KEY)
    if probed and int(probed) < depth:
        log.warning(
            "clamping history to %s closed cycles (probed API depth); requested %d",
            probed, depth,
        )
        depth = int(probed)
    return cycles.closed_cycle_starts(
        today or dt.date.today(), settings.cycle_start_day, depth
    )


def _rate_plans(conn) -> list[str]:
    plans = [
        row["rate_plan"]
        for row in conn.execute(
            "SELECT DISTINCT rate_plan FROM devices "
            "WHERE rate_plan IS NOT NULL ORDER BY rate_plan"
        )
    ]
    if not plans:
        raise SystemExit("no devices in the database — run `las-usage sync-devices` first")
    return plans


async def run_bulk(
    settings: Settings,
    client: ControlCenterClient,
    conn,
    *,
    months: int | None = None,
    limit: int | None = None,
    force: bool = False,
    cycle_list: list[dt.date] | None = None,
    closed: bool = True,
) -> None:
    cycle_dates = cycle_list or target_cycles(conn, settings, months)
    seed = db.reset_task if force else db.seed_task
    for rate_plan in _rate_plans(conn):
        for cycle in cycle_dates:
            seed(conn, TASK_BULK, bulk_key(rate_plan, cycle.isoformat(), 1))
    conn.commit()

    progress = Progress("backfill[bulk]")
    calls = 0
    while True:
        keys = db.pending_tasks(conn, TASK_BULK)
        if not keys:
            break
        for key in keys:
            if limit and calls >= limit:
                log.info("stopping after --limit %d page fetches", limit)
                progress.finish()
                return
            rate_plan, cycle_iso, page_number = parse_bulk_key(key)
            api_cycle = api.format_cycle_date(
                dt.date.fromisoformat(cycle_iso), settings.cycle_date_suffix
            )
            calls += 1
            try:
                page = await api.get_usage_by_rate_plan(
                    client,
                    rate_plan=rate_plan,
                    cycle_start=api_cycle,
                    page_number=page_number,
                    page_size=settings.page_size,
                )
            except ApiError as exc:
                status = "skipped" if exc.error_code in settings.history_error_codes else "error"
                db.mark_task(conn, TASK_BULK, key, status, str(exc))
                conn.commit()
                progress.tick(error=(status == "error"))
                continue
            for record in page.items:
                row = api.normalize_usage_record(record, cycle_start=cycle_iso)
                if row["iccid"]:
                    db.upsert_usage(
                        conn, row,
                        source_endpoint="usages",
                        is_cycle_closed=1 if closed else 0,
                    )
            if not page.last_page:
                seed(conn, TASK_BULK, bulk_key(rate_plan, cycle_iso, page_number + 1))
            db.mark_task(conn, TASK_BULK, key, "done")
            conn.commit()
            progress.tick()
    progress.finish()


async def run_per_device(
    settings: Settings,
    client: ControlCenterClient,
    conn,
    *,
    months: int | None = None,
    limit: int | None = None,
    force: bool = False,
    cycle_list: list[dt.date] | None = None,
) -> None:
    cycle_dates = cycle_list or target_cycles(conn, settings, months)
    query = "SELECT iccid FROM devices ORDER BY iccid"
    params: tuple = ()
    if limit:
        query += " LIMIT ?"
        params = (limit,)
    iccids = [row["iccid"] for row in conn.execute(query, params)]
    if not iccids:
        raise SystemExit("no devices in the database — run `las-usage sync-devices` first")

    seed = db.reset_task if force else db.seed_task
    for iccid in iccids:
        for cycle in cycle_dates:
            seed(conn, TASK_DEVICE, device_key(iccid, cycle.isoformat()))
    conn.commit()

    progress = Progress("backfill[per-device]", total=len(iccids) * len(cycle_dates))
    for key in db.pending_tasks(conn, TASK_DEVICE):
        iccid, cycle_iso = key.rsplit("|", 1)
        api_cycle = api.format_cycle_date(
            dt.date.fromisoformat(cycle_iso), settings.cycle_date_suffix
        )
        try:
            data = await api.get_usage_in_zone(client, iccid=iccid, cycle_start=api_cycle)
        except ApiError as exc:
            status = "skipped" if exc.error_code in settings.history_error_codes else "error"
            db.mark_task(conn, TASK_DEVICE, key, status, str(exc))
            conn.commit()
            progress.tick(error=(status == "error"))
            continue
        items = data.get("usage") or data.get("usages") or data.get("zoneUsage") or []
        if not items and isinstance(data, dict) and data.get("iccid"):
            items = [data]  # some instances return a single flat record
        for record in items:
            row = api.normalize_usage_record(record, cycle_start=cycle_iso, iccid=iccid)
            db.upsert_usage(conn, row, source_endpoint="usageInZone", is_cycle_closed=1)
        db.mark_task(conn, TASK_DEVICE, key, "done")
        conn.commit()
        progress.tick()
    progress.finish()
