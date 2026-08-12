import datetime as dt

import pytest
import respx
from httpx import Response

from las_usage import db
from las_usage.jobs import backfill, sync_devices
from tests.conftest import BASE

CYCLES = [dt.date(2026, 7, 1), dt.date(2026, 6, 1)]


@respx.mock
async def test_sync_devices_pages_until_last(settings, conn, client):
    def respond(request):
        page = int(request.url.params["pageNumber"])
        if page == 1:
            return Response(200, json={
                "devices": [
                    {"iccid": "89010001", "ratePlan": "PlanA", "status": "ACTIVATED"},
                    {"iccid": "89010002", "ratePlan": "PlanA", "status": "ACTIVATED"},
                ],
                "pageNumber": 1,
                "lastPage": False,
            })
        return Response(200, json={
            "devices": [{"iccid": "89010003", "ratePlan": "PlanB", "status": "ACTIVATED"}],
            "pageNumber": 2,
            "lastPage": True,
        })

    route = respx.get(f"{BASE}/devices").mock(side_effect=respond)
    count = await sync_devices.run(settings, client, conn)
    assert count == 3
    assert route.call_count == 2
    assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 3
    assert db.get_meta(conn, sync_devices.CURSOR_KEY) is not None


def usage_record(iccid, plan, cycle, data=100):
    return {
        "iccid": iccid,
        "ratePlan": plan,
        "zone": "Zone1",
        "dataUsage": data,
        "smsMOUsage": 1,
        "smsMTUsage": 2,
        "voiceMOUsage": 30,
        "voiceMTUsage": 0,
        "cycleStartDate": cycle.isoformat() + "Z",
    }


def make_usages_responder(bomb_after=None):
    calls = {"n": 0}

    def respond(request):
        calls["n"] += 1
        if bomb_after is not None and calls["n"] > bomb_after:
            raise RuntimeError("simulated crash")
        plan = request.url.params["ratePlanName"]
        cycle = dt.date.fromisoformat(str(request.url.params["cycleStartDate"])[:10])
        page = int(request.url.params["pageNumber"])
        if plan == "PlanA" and page == 1:
            return Response(200, json={
                "usages": [usage_record("A1", plan, cycle), usage_record("A2", plan, cycle)],
                "pageNumber": 1,
                "lastPage": False,
            })
        if plan == "PlanA" and page == 2:
            return Response(200, json={
                "usages": [usage_record("A3", plan, cycle)],
                "pageNumber": 2,
                "lastPage": True,
            })
        return Response(200, json={
            "usages": [usage_record("B1", plan, cycle)],
            "pageNumber": 1,
            "lastPage": True,
        })

    return respond


def seed_devices(conn):
    for iccid, plan in [("A1", "PlanA"), ("A2", "PlanA"), ("A3", "PlanA"), ("B1", "PlanB")]:
        db.upsert_device(conn, {"iccid": iccid, "ratePlan": plan})
    conn.commit()


@respx.mock
async def test_bulk_backfill_completes(settings, conn, client):
    seed_devices(conn)
    route = respx.get(f"{BASE}/usages").mock(side_effect=make_usages_responder())
    await backfill.run_bulk(settings, client, conn, cycle_list=CYCLES)

    # PlanA: 2 pages x 2 cycles; PlanB: 1 page x 2 cycles = 6 calls total
    assert route.call_count == 6
    assert conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 8
    assert db.pending_tasks(conn, backfill.TASK_BULK) == []
    statuses = {row[0] for row in conn.execute("SELECT DISTINCT status FROM fetch_tasks")}
    assert statuses == {"done"}


@respx.mock
async def test_bulk_backfill_resumes_after_crash(settings, conn, client):
    seed_devices(conn)
    route = respx.get(f"{BASE}/usages").mock(side_effect=make_usages_responder(bomb_after=2))
    with pytest.raises(RuntimeError, match="simulated crash"):
        await backfill.run_bulk(settings, client, conn, cycle_list=CYCLES)

    done_before = conn.execute(
        "SELECT COUNT(*) FROM fetch_tasks WHERE status = 'done'"
    ).fetchone()[0]
    assert 0 < done_before < 6
    assert db.pending_tasks(conn, backfill.TASK_BULK) != []

    # Restart: only remaining tasks run, and the final dataset is complete.
    route.side_effect = make_usages_responder()
    await backfill.run_bulk(settings, client, conn, cycle_list=CYCLES)
    assert conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 8
    assert db.pending_tasks(conn, backfill.TASK_BULK) == []
    statuses = {row[0] for row in conn.execute("SELECT DISTINCT status FROM fetch_tasks")}
    assert statuses == {"done"}


@respx.mock
async def test_bulk_backfill_rerun_is_idempotent(settings, conn, client):
    seed_devices(conn)
    respx.get(f"{BASE}/usages").mock(side_effect=make_usages_responder())
    await backfill.run_bulk(settings, client, conn, cycle_list=CYCLES)
    await backfill.run_bulk(settings, client, conn, cycle_list=CYCLES)  # no-op resume
    assert conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 8
