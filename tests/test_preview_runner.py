from __future__ import annotations

import base64
import json

import pytest

from services.apps_runner import preview_api

PNG = base64.b64encode(b"\x89PNG fake").decode()


class _Container:
    def __init__(self, name: str, client: _Client, labels: dict) -> None:
        self.name = name
        self.client = client
        self.labels = labels
        self.id = name

    def start(self) -> None:
        self.client.started.append(self.name)

    def remove(self, force: bool = False) -> None:
        self.client.removed.append(self.name)

    def exec_run(self, command, stdout=True, stderr=False, demux=True):
        self.client.execs.append(command)
        result = self.client.results.pop(0)
        return result.get("exit", 0), (json.dumps(result["body"]).encode(), None)


class _Network:
    def __init__(self, name: str, client: _Client) -> None:
        self.name = name
        self.client = client
        self.attrs = {"Labels": {}}

    def connect(self, container, aliases=None) -> None:
        pass

    def remove(self) -> None:
        self.client.removed.append(self.name)


class _Client:
    def __init__(self, results: list[dict]) -> None:
        self.results = results
        self.created: list[dict] = []
        self.started: list[str] = []
        self.removed: list[str] = []
        self.execs: list[list[str]] = []
        self.leftovers: list[_Container] = []
        outer = self

        class _Containers:
            def get(self, name):
                image = type("Image", (), {"id": "sha256:agnes"})()
                return type("Self", (), {"image": image})()

            def create(self, image, **kwargs):
                outer.created.append(kwargs)
                return _Container(kwargs["name"], outer, kwargs.get("labels") or {})

            def list(self, **kwargs):
                return list(outer.leftovers)

        class _Networks:
            def create(self, name, **kwargs):
                outer.created.append({"network": name, **kwargs})
                return _Network(name, outer)

            def list(self, **kwargs):
                return []

        self.containers = _Containers()
        self.networks = _Networks()


def _ok() -> dict:
    return {"body": {"ok": True, "results": [{"ready": True, "http_status": 200, "png_b64": PNG}]}}


def _payload(**extra) -> dict:
    return {
        "url": "https://hub.example.com/p/s/v/1/embed?g=pv.x",
        "allow_hosts": ["hub.example.com"],
        "allow_ports": [443],
        "block_private": False,
        "timeout_s": 45,
        "recycle_after_renders": 200,
        "recycle_after_minutes": 60,
        "limits": {"memory_mb": 768, "cpus": 0.5, "pids": 256, "tmp_mb": 128},
        **extra,
    }


@pytest.fixture
def runner(monkeypatch):
    from services.apps_runner import api

    def make(results: list[dict]) -> _Client:
        client = _Client(results)
        monkeypatch.setattr(api, "_check_token", lambda token: None)
        monkeypatch.setattr(api, "_docker", lambda: client)
        return client

    preview_api._session = None
    preview_api._used.clear()
    yield make
    preview_api._session = None
    preview_api._used.clear()


def _browsers(client: _Client) -> list[dict]:
    return [c for c in client.created if c.get("entrypoint") == ["sleep", "infinity"]]


def test_one_long_lived_locked_down_container_takes_shot_after_shot(runner):
    client = runner([_ok(), _ok()])

    first = preview_api.preview_shot(_payload(), x_runner_token="t")
    second = preview_api.preview_shot(_payload(), x_runner_token="t")

    assert first["ok"] and second["ok"] and first["generation"] == second["generation"]
    (browser,) = _browsers(client)
    assert browser["init"] is True and browser["read_only"] is True and browser["cap_drop"] == ["ALL"]
    assert (browser["mem_limit"], browser["pids_limit"]) == ("768m", 256)
    network = next(c for c in client.created if "network" in c and "internal" in c)
    assert network["internal"] is True
    assert len(client.execs) == 2 and all(cmd[:3] == ["timeout", "-s", "KILL"] for cmd in client.execs)
    assert client.removed == []


@pytest.mark.parametrize(
    "bad",
    [
        {"exit": 137, "body": {}},
        {"body": {"ok": False, "error": "browser_failed"}},
        {"body": {"ok": True, "results": [{"ready": True, "http_status": 401, "png_b64": PNG}]}},
    ],
)
def test_any_problem_throws_the_container_away_and_the_next_shot_gets_a_new_one(runner, bad):
    client = runner([bad, _ok()])

    failed = preview_api.preview_shot(_payload(), x_runner_token="t")
    after = preview_api.preview_shot(_payload(), x_runner_token="t")

    assert failed["recycled"] and client.removed
    assert after["ok"] and after["generation"] == failed["generation"] + 1
    assert len(_browsers(client)) == 2


def test_the_container_is_renewed_after_its_render_budget(runner):
    client = runner([_ok(), _ok()])

    preview_api.preview_shot(_payload(recycle_after_renders=1), x_runner_token="t")
    renewed = preview_api.preview_shot(_payload(recycle_after_renders=1), x_runner_token="t")

    assert renewed["recycled"] == ["renders"] and len(_browsers(client)) == 2


def test_reconcile_skips_while_a_shot_runs_and_keeps_the_current_container(runner):
    client = runner([_ok()])
    preview_api.preview_shot(_payload(), x_runner_token="t")

    assert preview_api._shot_lock.acquire(blocking=False)
    try:
        assert preview_api._reconcile_once(client) is None
    finally:
        preview_api._shot_lock.release()
    assert preview_api._reconcile_once(client) == 0
    assert preview_api._session is not None and client.removed == []


def test_a_sidecar_that_never_took_a_screenshot_never_reconciles_and_the_first_shot_clears_leftovers(
    runner, monkeypatch
):
    import asyncio

    from services.apps_runner import api

    client = runner([_ok()])
    client.leftovers = [_Container("agnes-preview-old", client, {preview_api.PREVIEW_LABEL: "1"})]
    docker_calls: list[int] = []
    monkeypatch.setattr(api, "_docker", lambda: docker_calls.append(1) or client)

    async def stop(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(preview_api.asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(preview_api.reconcile_loop())
    assert docker_calls == [] and client.removed == []

    preview_api.preview_shot(_payload(), x_runner_token="t")

    assert client.removed == ["agnes-preview-old"] and preview_api._used.is_set()
