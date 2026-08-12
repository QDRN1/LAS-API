"""las-usage command-line interface."""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import sys

from . import db
from .config import Settings
from .http_client import ControlCenterClient
from .rate_limit import AsyncTokenBucket
from .jobs import backfill, export, probe, refresh, sync_devices

log = logging.getLogger("las_usage")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="las-usage",
        description="Collect SIM usage history from Cisco Control Center (Jasper) "
        "under a hard TPS cap.",
    )
    parser.add_argument("--env-file", default=".env", help="path to .env file")
    parser.add_argument("--db", default=None, help="override LAS_DB_PATH")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("sync-devices", help="enumerate all SIMs into the devices table")
    p.add_argument("--limit", type=int, default=None, help="stop after N devices (smoke test)")

    p = sub.add_parser("probe-history", help="discover how many closed cycles the API serves")
    p.add_argument("--plans", type=int, default=3, help="number of rate plans to sample")

    p = sub.add_parser("backfill", help="fetch usage for trailing closed billing cycles")
    p.add_argument("--months", type=int, default=None, help="closed cycles to fetch (default: LAS_MAX_HISTORY_CYCLES)")
    p.add_argument(
        "--limit", type=int, default=None,
        help="smoke test: bulk = max page fetches, per-device = max ICCIDs",
    )
    p.add_argument("--strategy", choices=["bulk", "per-device"], default="bulk")

    p = sub.add_parser("refresh", help="incremental device sync + latest closed cycle (cron-able)")
    p.add_argument("--with-ctd", action="store_true", help="also snapshot current cycle-to-date usage (1 call per SIM)")
    p.add_argument("--settle-cycles", type=int, default=1, help="re-fetch N cycles before the latest closed one")

    p = sub.add_parser("export", help="export usage to CSV")
    p.add_argument("--format", choices=["csv"], default="csv")
    p.add_argument("--out", default="-", help="output path, or - for stdout")
    p.add_argument("--cycle", default=None, help="only this cycle start date (YYYY-MM-DD)")
    p.add_argument("--totals", action="store_true", help="collapse zones into per-SIM cycle totals")

    sub.add_parser("status", help="checkpoint and coverage summary")
    return parser


def print_status(conn) -> None:
    (device_count,) = conn.execute("SELECT COUNT(*) FROM devices").fetchone()
    print(f"devices: {device_count}")
    print("\nfetch tasks:")
    for row in conn.execute(
        "SELECT task_type, status, COUNT(*) FROM fetch_tasks GROUP BY 1, 2 ORDER BY 1, 2"
    ):
        print(f"  {row[0]:14s} {row[1]:8s} {row[2]}")
    print("\nusage coverage per cycle:")
    for row in conn.execute(
        "SELECT cycle_start_date, COUNT(DISTINCT iccid), COUNT(*) FROM usage "
        "GROUP BY 1 ORDER BY 1 DESC"
    ):
        print(f"  {row[0]}  sims={row[1]}  rows={row[2]}")
    probed = db.get_meta(conn, backfill.PROBED_DEPTH_KEY)
    if probed:
        print(f"\nprobed reachable history: {probed} closed cycle(s)")


async def _run_api_command(args, settings: Settings, conn) -> int:
    bucket = AsyncTokenBucket(settings.tps_limit)
    client = ControlCenterClient(settings, bucket)
    try:
        if args.command == "sync-devices":
            count = await sync_devices.run(settings, client, conn, limit=args.limit)
            log.info("synced %d devices", count)
        elif args.command == "probe-history":
            depth = await probe.run(settings, client, conn, sample_plans=args.plans)
            log.info("API serves %d closed cycle(s) of history", depth)
        elif args.command == "backfill":
            if args.strategy == "bulk":
                await backfill.run_bulk(settings, client, conn, months=args.months, limit=args.limit)
            else:
                await backfill.run_per_device(settings, client, conn, months=args.months, limit=args.limit)
        elif args.command == "refresh":
            await refresh.run(
                settings, client, conn,
                with_ctd=args.with_ctd, settle_cycles=args.settle_cycles,
            )
        return 0
    finally:
        await client.aclose()


def main(argv=None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(args.env_file)
    if args.db:
        settings = dataclasses.replace(settings, db_path=args.db)
    conn = db.connect(settings.db_path)
    try:
        if args.command == "status":
            print_status(conn)
            return 0
        if args.command == "export":
            rows = export.run(conn, out=args.out, cycle=args.cycle, totals=args.totals)
            log.info("exported %d rows", rows)
            return 0
        return asyncio.run(_run_api_command(args, settings, conn))
    except KeyboardInterrupt:
        log.warning("interrupted — progress is checkpointed; rerun the same command to resume")
        return 130
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
