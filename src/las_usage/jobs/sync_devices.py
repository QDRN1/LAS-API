"""Phase A: enumerate all SIMs into the devices table via paged GET /devices."""
from __future__ import annotations

import logging

from .. import api, db
from ..config import Settings
from ..http_client import ControlCenterClient
from ..progress import Progress

log = logging.getLogger(__name__)

EPOCH = "2000-01-01T00:00:00Z"
CURSOR_KEY = "devices_modified_since"


async def run(
    settings: Settings,
    client: ControlCenterClient,
    conn,
    *,
    limit: int | None = None,
) -> int:
    since = db.get_meta(conn, CURSOR_KEY) or EPOCH
    started_at = db.utcnow()
    progress = Progress("sync-devices")
    page_number = 1
    seen = 0
    log.info("syncing devices modified since %s", since)
    while True:
        page = await api.search_devices(
            client,
            modified_since=since,
            page_number=page_number,
            page_size=settings.page_size,
            account_id=settings.account_id,
        )
        for device in page.items:
            db.upsert_device(conn, device)
            seen += 1
            progress.tick()
            if limit and seen >= limit:
                break
        conn.commit()
        if page.last_page or not page.items or (limit and seen >= limit):
            break
        page_number += 1
    if not limit:
        # Devices modified while we were paging get picked up next run.
        db.set_meta(conn, CURSOR_KEY, started_at)
    conn.commit()
    progress.finish()
    return seen
