from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from services.apps_runner import render_api

JOB = "b" * 32


def _created(seconds_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class _Container:
    def __init__(self, name: str, job: str, age: float, client: _Client) -> None:
        self.name = name
        self.labels = {render_api.RENDER_LABEL: "1", render_api.JOB_LABEL: job}
        self.attrs = {"Created": _created(age)}
        self.client = client
        self.id = name

    def remove(self, force: bool = False) -> None:
        self.client.removed.append(self.name)

    def start(self) -> None:
        self.client.started.append(self.name)

    def wait(self, timeout: float) -> dict:
        return {"StatusCode": 0}

    def kill(self) -> None:
        pass

    def logs(self, stdout: bool = True, stderr: bool = False) -> bytes:
        return json.dumps({"ok": True, "results": []}).encode()


class _Network:
    def __init__(self, name: str, job: str, age: float, client: _Client) -> None:
        self.name = name
        self.attrs = {"Labels": {render_api.RENDER_LABEL: "1", render_api.JOB_LABEL: job}, "Created": _created(age)}
        self.client = client

    def reload(self) -> None:
        pass

    def connect(self, container, aliases=None) -> None:
        self.client.connected.append((container.name, tuple(aliases or ())))

    def disconnect(self, container, force: bool = False) -> None:
        pass

    def remove(self) -> None:
        self.client.removed.append(self.name)


class _Client:
    def __init__(self) -> None:
        self.removed: list[str] = []
        self.started: list[str] = []
        self.connected: list[tuple] = []
        self.created: list[dict] = []
        self.listed_containers: list[_Container] = []
        self.listed_networks: list[_Network] = []
        outer = self

        class _Containers:
            def list(self, **kwargs):
                return list(outer.listed_containers)

            def get(self, name):
                image = type("Image", (), {"id": "sha256:agnes"})()
                return type("Self", (), {"image": image})()

            def create(self, image, **kwargs):
                outer.created.append({"image": image, **kwargs})
                return _Container(kwargs["name"], JOB, 0, outer)

        class _Networks:
            def list(self, **kwargs):
                return list(outer.listed_networks)

            def create(self, name, **kwargs):
                outer.created.append({"network": name, **kwargs})
                return _Network(name, JOB, 0, outer)

        self.containers = _Containers()
        self.networks = _Networks()


@pytest.fixture(autouse=True)
def _no_active_jobs():
    render_api._active.clear()
    yield
    render_api._active.clear()


def test_reconcile_keeps_live_and_starting_jobs_and_removes_leftovers():
    client = _Client()
    render_api._active.add("live")
    client.listed_containers = [
        _Container("live-browser", "live", 120, client),
        _Container("starting-proxy", "other", 10, client),
        _Container("orphan-browser", "gone", 120, client),
        _Container("ancient-browser", "live", render_api._HARD_LIFETIME_SECONDS + 5, client),
    ]
    client.listed_networks = [
        _Network("starting-net", "other", 10, client),
        _Network("orphan-net", "gone", 120, client),
    ]

    render_api.reconcile(client)

    assert sorted(client.removed) == ["ancient-browser", "orphan-browser", "orphan-net"]


def test_the_runner_never_runs_more_renders_than_the_instance_allows():
    render_api._claim("1" * 32, 2)
    render_api._claim("2" * 32, 2)

    with pytest.raises(HTTPException) as busy:
        render_api._claim("3" * 32, 2)
    assert busy.value.detail == "render_runner_busy"
    render_api._release("1" * 32)
    render_api._claim("3" * 32, 2)


def _payload(**extra) -> dict:
    return {
        "job_id": JOB,
        "targets": [{"label": "desktop", "width": 1280, "height": 800, "url": "https://hub.example.com/p/s/v/1/embed"}],
        "allow_hosts": ["hub.example.com"],
        "allow_ports": [443],
        "block_private": False,
        "timeout_s": 60,
        "capacity": 2,
        "limits": {"memory_mb": 768, "cpus": 0.5, "pids": 256, "tmp_mb": 128},
        **extra,
    }


def test_a_render_runs_isolated_with_its_limits_and_leaves_nothing_behind(monkeypatch):
    from services.apps_runner import api

    client = _Client()
    monkeypatch.setattr(api, "_check_token", lambda token: None)
    monkeypatch.setattr(api, "_docker", lambda: client)

    result = render_api.render_run(_payload(), x_runner_token="t")

    assert result["ok"] is True
    network = next(c for c in client.created if "network" in c)
    proxy = next(c for c in client.created if c.get("name", "").endswith("-proxy"))
    browser = next(c for c in client.created if c.get("name") == f"agnes-render-{JOB}")
    assert network["internal"] is True
    assert proxy["network"] == "bridge" and proxy["environment"]["EGRESS_ALLOW_PORTS"] == "443"
    assert proxy["entrypoint"][:3] == ["timeout", "-s", "KILL"]
    assert browser["network"] == network["network"] and browser["entrypoint"][:3] == ["timeout", "-s", "KILL"]
    assert browser["read_only"] is True and browser["cap_drop"] == ["ALL"]
    assert (browser["mem_limit"], browser["pids_limit"], browser["nano_cpus"]) == ("768m", 256, int(0.5 * 1e9))
    assert browser["environment"] == {"HOME": "/tmp"}
    assert set(client.removed) == {f"agnes-render-{JOB}", f"agnes-render-{JOB}-proxy", f"agnes-render-{JOB}"}
    assert render_api._active == set()


@pytest.mark.parametrize(
    "bad",
    [{"capacity": 99}, {"limits": {"memory_mb": 99999}}, {"allow_ports": [0]}, {"allow_hosts": ["bad host"]}],
)
def test_out_of_range_specs_are_refused(monkeypatch, bad):
    from services.apps_runner import api

    monkeypatch.setattr(api, "_check_token", lambda token: None)
    monkeypatch.setattr(api, "_docker", lambda: _Client())

    with pytest.raises(HTTPException) as refused:
        render_api.render_run(_payload(**bad), x_runner_token="t")
    assert refused.value.status_code == 400


def test_the_runner_forwards_the_capture_reserve_and_the_job_deadline():
    import time

    deadline = time.time() + 50

    spec = render_api._validate(_payload(capture_reserve_s=30, deadline_at=deadline))["spec"]

    assert spec["capture_reserve_s"] == 30
    assert spec["deadline_at"] == deadline
    assert render_api._validate(_payload(live_data=True))["spec"]["live_data"] is True
    assert render_api._validate(_payload(live_data="yes"))["spec"]["live_data"] is False
    assert render_api._validate(_payload())["spec"]["capture_reserve_s"] == 10


@pytest.mark.parametrize("bad", [{"capture_reserve_s": 99}, {"deadline_at": "soon"}, {"deadline_at": 1.0}])
def test_an_out_of_range_reserve_or_deadline_is_refused(bad):
    with pytest.raises(HTTPException) as refused:
        render_api._validate(_payload(**bad))
    assert refused.value.status_code == 400
