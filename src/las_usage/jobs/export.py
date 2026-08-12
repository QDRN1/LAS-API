"""CSV export of collected usage, optionally collapsed across zones."""
from __future__ import annotations

import csv
import sys

TOTALS_QUERY = """
SELECT u.iccid,
       u.cycle_start_date,
       MIN(u.cycle_end_date) AS cycle_end_date,
       d.rate_plan,
       d.status,
       SUM(COALESCE(u.data_bytes, 0)) AS data_bytes,
       SUM(COALESCE(u.sms_mo, 0)) AS sms_mo,
       SUM(COALESCE(u.sms_mt, 0)) AS sms_mt,
       SUM(COALESCE(u.voice_mo_seconds, 0)) AS voice_mo_seconds,
       SUM(COALESCE(u.voice_mt_seconds, 0)) AS voice_mt_seconds
FROM usage u LEFT JOIN devices d USING (iccid)
{where}
GROUP BY u.iccid, u.cycle_start_date
ORDER BY u.cycle_start_date, u.iccid
"""

DETAIL_QUERY = """
SELECT u.iccid, u.cycle_start_date, u.cycle_end_date, u.rate_plan, u.zone,
       u.data_bytes, u.sms_mo, u.sms_mt, u.voice_mo_seconds, u.voice_mt_seconds,
       u.session_count, u.is_cycle_closed, u.source_endpoint, u.fetched_at,
       d.status
FROM usage u LEFT JOIN devices d USING (iccid)
{where}
ORDER BY u.cycle_start_date, u.iccid, u.zone
"""


def run(conn, *, out: str = "-", cycle: str | None = None, totals: bool = False) -> int:
    where = ""
    params: list = []
    if cycle:
        where = "WHERE u.cycle_start_date = ?"
        params.append(cycle)
    query = (TOTALS_QUERY if totals else DETAIL_QUERY).format(where=where)
    cursor = conn.execute(query, params)

    stream = sys.stdout if out == "-" else open(out, "w", newline="")
    rows = 0
    try:
        writer = csv.writer(stream)
        writer.writerow([column[0] for column in cursor.description])
        for row in cursor:
            writer.writerow(tuple(row))
            rows += 1
    finally:
        if stream is not sys.stdout:
            stream.close()
    return rows
