"""Typed wrappers over the Control Center REST endpoints.

Response shapes are parsed defensively (field names vary slightly across
Control Center instances) and the raw JSON is preserved on every usage row
so nothing is lost if a field is missed.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .http_client import ControlCenterClient


@dataclass
class Page:
    items: list[dict]
    page_number: int
    last_page: bool


def _first(record: dict, *keys, default=None):
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return default


def format_cycle_date(cycle_start: dt.date, suffix: str) -> str:
    return cycle_start.isoformat() + suffix


async def search_devices(
    client: ControlCenterClient,
    *,
    modified_since: str,
    page_number: int,
    page_size: int,
    account_id: str | None = None,
    status: str | None = None,
) -> Page:
    params: dict = {
        "modifiedSince": modified_since,
        "pageNumber": page_number,
        "pageSize": page_size,
    }
    if account_id:
        params["accountId"] = account_id
    if status:
        params["status"] = status
    data = await client.get_json("/devices", params=params)
    return Page(
        items=data.get("devices") or [],
        page_number=int(data.get("pageNumber") or page_number),
        last_page=bool(data.get("lastPage", True)),
    )


async def get_usage_by_rate_plan(
    client: ControlCenterClient,
    *,
    rate_plan: str,
    cycle_start: str,
    page_number: int,
    page_size: int,
) -> Page:
    data = await client.get_json(
        "/usages",
        params={
            "ratePlanName": rate_plan,
            "cycleStartDate": cycle_start,
            "pageNumber": page_number,
            "pageSize": page_size,
        },
    )
    return Page(
        items=data.get("usages") or data.get("usage") or [],
        page_number=int(data.get("pageNumber") or page_number),
        last_page=bool(data.get("lastPage", True)),
    )


async def get_usage_in_zone(
    client: ControlCenterClient, *, iccid: str, cycle_start: str
) -> dict:
    return await client.get_json(
        f"/devices/{iccid}/usageInZone", params={"cycleStartDate": cycle_start}
    )


async def get_ctd_usage(client: ControlCenterClient, *, iccid: str) -> dict:
    return await client.get_json(f"/devices/{iccid}/ctdUsages")


def normalize_usage_record(
    record: dict, *, cycle_start: str, iccid: str | None = None
) -> dict:
    """Map one API usage record to a `usage` table row.

    For ctdUsages snapshots the API reports SMS/voice as single totals, which
    land in sms_mo/voice_mo_seconds; the raw JSON keeps the original fields.
    """

    def num(*keys):
        value = _first(record, *keys)
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    seen_start = _first(record, "cycleStartDate", "cycleStart")
    seen_end = _first(record, "cycleEndDate", "cycleEnd")
    return {
        "iccid": iccid or _first(record, "iccid"),
        "cycle_start_date": str(seen_start)[:10] if seen_start else cycle_start,
        "cycle_end_date": str(seen_end)[:10] if seen_end else None,
        "rate_plan": _first(record, "ratePlan", "ratePlanName"),
        "zone": _first(record, "zone", "zoneName", default="") or "",
        "data_bytes": num("dataUsage", "ctdDataUsage", "totalDataUsage"),
        "sms_mo": num("smsMOUsage", "ctdSMSUsage"),
        "sms_mt": num("smsMTUsage"),
        "voice_mo_seconds": num("voiceMOUsage", "ctdVoiceUsage"),
        "voice_mt_seconds": num("voiceMTUsage"),
        "session_count": num("sessionCount", "ctdSessionCount"),
        "raw": record,
    }
