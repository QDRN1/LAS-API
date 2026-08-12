from las_usage import db


def test_device_upsert_is_idempotent(conn):
    db.upsert_device(conn, {"iccid": "8901", "ratePlan": "PlanA", "status": "ACTIVATED"})
    db.upsert_device(conn, {"iccid": "8901", "ratePlan": "PlanB", "status": "DEACTIVATED"})
    rows = conn.execute("SELECT * FROM devices").fetchall()
    assert len(rows) == 1
    assert rows[0]["rate_plan"] == "PlanB"
    assert rows[0]["status"] == "DEACTIVATED"
    assert rows[0]["first_seen_at"] is not None


def test_usage_upsert_is_idempotent(conn):
    row = {
        "iccid": "8901",
        "cycle_start_date": "2026-07-01",
        "zone": "Zone1",
        "data_bytes": 100,
        "raw": {"dataUsage": 100},
    }
    db.upsert_usage(conn, row, source_endpoint="usages", is_cycle_closed=1)
    row["data_bytes"] = 250
    db.upsert_usage(conn, row, source_endpoint="usages", is_cycle_closed=1)
    rows = conn.execute("SELECT * FROM usage").fetchall()
    assert len(rows) == 1
    assert rows[0]["data_bytes"] == 250


def test_task_lifecycle(conn):
    db.seed_task(conn, "rateplan_page", "PlanA|2026-07-01|00001")
    assert db.pending_tasks(conn, "rateplan_page") == ["PlanA|2026-07-01|00001"]

    db.mark_task(conn, "rateplan_page", "PlanA|2026-07-01|00001", "done")
    assert db.pending_tasks(conn, "rateplan_page") == []

    # Re-seeding a done task must NOT reset it (that's what makes resume work).
    db.seed_task(conn, "rateplan_page", "PlanA|2026-07-01|00001")
    assert db.pending_tasks(conn, "rateplan_page") == []

    # reset_task forces a re-fetch (refresh mode).
    db.reset_task(conn, "rateplan_page", "PlanA|2026-07-01|00001")
    assert db.pending_tasks(conn, "rateplan_page") == ["PlanA|2026-07-01|00001"]

    row = conn.execute("SELECT attempts FROM fetch_tasks").fetchone()
    assert row["attempts"] == 1


def test_meta_roundtrip(conn):
    assert db.get_meta(conn, "cursor") is None
    db.set_meta(conn, "cursor", "2026-08-12T00:00:00Z")
    db.set_meta(conn, "cursor", "2026-08-13T00:00:00Z")
    assert db.get_meta(conn, "cursor") == "2026-08-13T00:00:00Z"
