"""SQLite storage: devices, usage rows, checkpointing (fetch_tasks), meta cursors.

All writes are idempotent upserts, so re-running any phase is always safe;
the fetch_tasks table is the resume point after a crash or interrupt.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS devices (
  iccid              TEXT PRIMARY KEY,
  imsi               TEXT,
  msisdn             TEXT,
  imei               TEXT,
  status             TEXT,
  rate_plan          TEXT,
  communication_plan TEXT,
  account_id         TEXT,
  first_seen_at      TEXT NOT NULL,
  last_seen_at       TEXT NOT NULL,
  raw_json           TEXT
);
CREATE INDEX IF NOT EXISTS idx_devices_rate_plan ON devices(rate_plan);

CREATE TABLE IF NOT EXISTS usage (
  iccid            TEXT NOT NULL,
  cycle_start_date TEXT NOT NULL,
  cycle_end_date   TEXT,
  rate_plan        TEXT,
  zone             TEXT NOT NULL DEFAULT '',
  data_bytes       INTEGER,
  sms_mo           INTEGER,
  sms_mt           INTEGER,
  voice_mo_seconds INTEGER,
  voice_mt_seconds INTEGER,
  session_count    INTEGER,
  is_cycle_closed  INTEGER NOT NULL DEFAULT 0,
  source_endpoint  TEXT NOT NULL,
  fetched_at       TEXT NOT NULL,
  raw_json         TEXT,
  PRIMARY KEY (iccid, cycle_start_date, zone)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS fetch_tasks (
  task_type  TEXT NOT NULL,
  task_key   TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'pending',
  attempts   INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (task_type, task_key)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_tasks_status ON fetch_tasks(status);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_device(conn: sqlite3.Connection, dev: dict) -> None:
    row = {
        "iccid": dev.get("iccid"),
        "imsi": dev.get("imsi"),
        "msisdn": dev.get("msisdn"),
        "imei": dev.get("imei"),
        "status": dev.get("status"),
        "rate_plan": dev.get("ratePlan") or dev.get("ratePlanName"),
        "communication_plan": dev.get("communicationPlan"),
        "account_id": dev.get("accountId"),
        "now": utcnow(),
        "raw_json": json.dumps(dev, sort_keys=True),
    }
    conn.execute(
        """
        INSERT INTO devices (iccid, imsi, msisdn, imei, status, rate_plan,
                             communication_plan, account_id, first_seen_at,
                             last_seen_at, raw_json)
        VALUES (:iccid, :imsi, :msisdn, :imei, :status, :rate_plan,
                :communication_plan, :account_id, :now, :now, :raw_json)
        ON CONFLICT(iccid) DO UPDATE SET
            imsi = excluded.imsi,
            msisdn = excluded.msisdn,
            imei = excluded.imei,
            status = excluded.status,
            rate_plan = excluded.rate_plan,
            communication_plan = excluded.communication_plan,
            account_id = excluded.account_id,
            last_seen_at = excluded.last_seen_at,
            raw_json = excluded.raw_json
        """,
        row,
    )


def upsert_usage(
    conn: sqlite3.Connection,
    row: dict,
    *,
    source_endpoint: str,
    is_cycle_closed: int,
) -> None:
    payload = {
        "iccid": row["iccid"],
        "cycle_start_date": row["cycle_start_date"],
        "cycle_end_date": row.get("cycle_end_date"),
        "rate_plan": row.get("rate_plan"),
        "zone": row.get("zone") or "",
        "data_bytes": row.get("data_bytes"),
        "sms_mo": row.get("sms_mo"),
        "sms_mt": row.get("sms_mt"),
        "voice_mo_seconds": row.get("voice_mo_seconds"),
        "voice_mt_seconds": row.get("voice_mt_seconds"),
        "session_count": row.get("session_count"),
        "is_cycle_closed": is_cycle_closed,
        "source_endpoint": source_endpoint,
        "fetched_at": utcnow(),
        "raw_json": json.dumps(row.get("raw", {}), sort_keys=True),
    }
    conn.execute(
        """
        INSERT INTO usage (iccid, cycle_start_date, cycle_end_date, rate_plan,
                           zone, data_bytes, sms_mo, sms_mt, voice_mo_seconds,
                           voice_mt_seconds, session_count, is_cycle_closed,
                           source_endpoint, fetched_at, raw_json)
        VALUES (:iccid, :cycle_start_date, :cycle_end_date, :rate_plan,
                :zone, :data_bytes, :sms_mo, :sms_mt, :voice_mo_seconds,
                :voice_mt_seconds, :session_count, :is_cycle_closed,
                :source_endpoint, :fetched_at, :raw_json)
        ON CONFLICT(iccid, cycle_start_date, zone) DO UPDATE SET
            cycle_end_date = excluded.cycle_end_date,
            rate_plan = excluded.rate_plan,
            data_bytes = excluded.data_bytes,
            sms_mo = excluded.sms_mo,
            sms_mt = excluded.sms_mt,
            voice_mo_seconds = excluded.voice_mo_seconds,
            voice_mt_seconds = excluded.voice_mt_seconds,
            session_count = excluded.session_count,
            is_cycle_closed = excluded.is_cycle_closed,
            source_endpoint = excluded.source_endpoint,
            fetched_at = excluded.fetched_at,
            raw_json = excluded.raw_json
        """,
        payload,
    )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def seed_task(conn: sqlite3.Connection, task_type: str, task_key: str) -> None:
    """Register a task if unseen; an already done/errored task is left alone."""
    conn.execute(
        "INSERT INTO fetch_tasks (task_type, task_key, status, updated_at) "
        "VALUES (?, ?, 'pending', ?) ON CONFLICT(task_type, task_key) DO NOTHING",
        (task_type, task_key, utcnow()),
    )


def reset_task(conn: sqlite3.Connection, task_type: str, task_key: str) -> None:
    """Force a task back to pending (refresh mode re-fetches closed cycles)."""
    conn.execute(
        "INSERT INTO fetch_tasks (task_type, task_key, status, updated_at) "
        "VALUES (?, ?, 'pending', ?) ON CONFLICT(task_type, task_key) "
        "DO UPDATE SET status = 'pending', last_error = NULL, updated_at = excluded.updated_at",
        (task_type, task_key, utcnow()),
    )


def pending_tasks(conn: sqlite3.Connection, task_type: str) -> list[str]:
    return [
        row["task_key"]
        for row in conn.execute(
            "SELECT task_key FROM fetch_tasks "
            "WHERE task_type = ? AND status = 'pending' ORDER BY task_key",
            (task_type,),
        )
    ]


def mark_task(
    conn: sqlite3.Connection,
    task_type: str,
    task_key: str,
    status: str,
    error: str | None = None,
) -> None:
    conn.execute(
        "UPDATE fetch_tasks SET status = ?, attempts = attempts + 1, "
        "last_error = ?, updated_at = ? WHERE task_type = ? AND task_key = ?",
        (status, error, utcnow(), task_type, task_key),
    )
