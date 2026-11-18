import asyncio
import uuid

import anyio.to_thread
import pytest

from src.observability import worker_load
from tests.db_pg._parity_sweep_util import build_seeded_client

ENDPOINT = "/api/admin/telemetry/worker-load"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    worker_load.reset()
    yield client, {"Authorization": f"Bearer {admin_token}"}
    worker_load._deactivate()
    worker_load.reset()


def _burn(rounds: int) -> int:
    return sum(i * i for i in range(rounds))


def test_measured_requests_reach_the_report_by_route_template(env, monkeypatch):
    from app import switches

    client, admin = env
    to_thread, run_sync = asyncio.to_thread, anyio.to_thread.run_sync
    raw_path = f"/api/no-such-route-{uuid.uuid4().hex}"
    assert client.get(ENDPOINT, headers=admin).status_code == 404

    worker_load._activate()
    try:
        for _ in range(3):
            assert client.get("/api/me/profile", headers=admin).status_code == 200
        assert client.get(raw_path, headers=admin).status_code == 404
    finally:
        worker_load._deactivate()
    assert (asyncio.to_thread, anyio.to_thread.run_sync) == (to_thread, run_sync)
    assert worker_load.flush()

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == worker_load.SWITCH or real(name))
    report = client.get(f"{ENDPOINT}?window=15m", headers=admin).json()
    routes = {(r["method"], r["route"]): r for r in report["routes"]}
    profile = routes[("GET", "/api/me/profile")]
    assert profile["requests"] == 3
    assert profile["wall_ms_sum"] > 0 and profile["loop_cpu_ms_sum"] > 0 and profile["thread_cpu_ms_sum"] > 0
    assert raw_path not in {r["route"] for r in report["routes"]}
    assert sum(r["requests"] for r in report["routes"]) == 4
    (worker,) = report["workers"]
    assert worker["requests"] == 4
    assert worker["pool_acquires"] > 0 and worker["pool_timeouts"] == 0
    assert 0 < worker["pool_in_use_max"] <= worker["pool_capacity"]


def test_interleaved_requests_are_each_charged_their_own_cpu(env):
    async def handle(rounds: int) -> None:
        for _ in range(5):
            _burn(rounds)
            await asyncio.sleep(0)
            await asyncio.to_thread(_burn, rounds)
            await anyio.to_thread.run_sync(_burn, rounds)

    async def serve(rounds: int) -> worker_load.Request:
        request = worker_load.begin()
        await worker_load.RouteSteps(handle(rounds), request)
        return request

    async def scenario() -> list[worker_load.Request]:
        return await asyncio.gather(asyncio.create_task(serve(200_000)), asyncio.create_task(serve(0)))

    worker_load._activate()
    try:
        heavy, light = asyncio.run(scenario())
    finally:
        worker_load._deactivate()
    assert heavy.loop_cpu > 10 * light.loop_cpu
    assert heavy.thread_cpu > 10 * light.thread_cpu
