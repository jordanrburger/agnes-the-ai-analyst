from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from services.computers_runner import api
from services.computers_runner.incus import ExecHandle, IncusError
from services.computers_runner.spec import ComputerSpec, render

TOKEN = "t" * 40
NAME = "agnes-c-000000000001"


class FakeIncus:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.volumes: set[str] = set()
        self.instances: dict[str, dict] = {}
        self.ready_after = 0
        self.probes = 0

    async def run(self, name, cmd, **kw):
        if cmd[:2] == ["/bin/sh", "-c"]:
            self.probes += 1
            if self.probes <= self.ready_after:
                raise IncusError(500, "VM agent isn't currently running")
            uid = ((self.instances.get(name) or {}).get("config") or {}).get("user.agnes.uid", "1001")
            return 0, f"{uid}\n1002\n".encode(), b""
        return 0, b"", b""

    async def volume_exists(self, pool, name):
        self.calls.append(("volume_exists", name))
        return name in self.volumes

    async def volume_create(self, pool, name, size_gb):
        self.calls.append(("volume_create", name, size_gb))
        self.volumes.add(name)

    async def volume_delete(self, pool, name):
        self.calls.append(("volume_delete", name))
        self.volumes.discard(name)

    async def ensure_profile(self, name):
        self.calls.append(("ensure_profile", name))

    async def get(self, name):
        return self.instances.get(name)

    async def launch(self, name, image, config, devices, vm):
        self.calls.append(("launch", name, image, config, devices, vm))
        self.instances[name] = {
            "status": "Running",
            "type": "virtual-machine" if vm else "container",
            "created_at": "2026-11-05T10:00:00Z",
            "config": config,
            "state": {
                "network": {"enp5s0": {"addresses": [{"family": "inet", "scope": "global", "address": "10.9.8.7"}]}}
            },
        }

    async def start(self, name):
        self.calls.append(("start", name))
        self.instances[name]["status"] = "Running"

    async def set_devices(self, name, current, devices):
        self.calls.append(("set_devices", name, devices))
        self.instances[name]["devices"] = devices

    async def stop(self, name, force=False):
        self.calls.append(("stop", name))
        self.instances[name]["status"] = "Stopped"

    async def delete(self, name):
        self.calls.append(("delete", name))
        self.instances.pop(name, None)

    async def list(self, label, value):
        return [
            {**meta, "name": n}
            for n, meta in self.instances.items()
            if meta["config"].get(label) == value or (value == "" and label in meta["config"])
        ]

    async def info(self):
        return {"incus": "6.0", "kvm": True, "images": ["agnes-computer/1"], "pool": "agnes", "pool_free_gb": 12.5}


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("APPS_RUNNER_TOKEN", TOKEN)
    monkeypatch.setenv("DATA_DIR", "/data")
    monkeypatch.delenv("COMPUTERS_HOST_DATA_DIR", raising=False)
    inc = FakeIncus()
    monkeypatch.setattr(api.app.state, "incus", inc, raising=False)
    return inc


@pytest.fixture
def client(fake):
    return TestClient(api.app)


def spec(**over):
    body = {
        "kind": "vm",
        "image": "agnes-computer/1",
        "cpus": 2,
        "memory_mb": 4096,
        "disk_gb": 20,
        "uid": 1234,
        "access_token": "a" * 43,
        "env": {"HTTPS_PROXY": "http://proxy:3128"},
        "shares": [{"source": "/data/users/u@x.io", "path": "/data/users/u@x.io", "readonly": False}],
        "labels": {"instance": "inst-1", "owner": "u@x.io"},
    }
    body.update(over)
    return body


H = {"X-Runner-Token": TOKEN}


def test_up_creates_volume_launches_and_starts(client, fake):
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.status_code == 200, r.text
    assert r.json() == {"name": NAME, "state": "running", "ipv4": "10.9.8.7", "ready": True, "launched": True}
    names = [c[0] for c in fake.calls]
    assert names.index("volume_exists") < names.index("volume_create") < names.index("launch")
    launch = next(c for c in fake.calls if c[0] == "launch")
    _, _, image, config, devices, vm = launch
    assert vm is True and image == "agnes-computer/1"
    assert config["limits.memory"] == "4096MiB"
    assert config["user.agnes.uid"] == "1234"
    assert config["user.agnes.owner"] == "u@x.io"
    assert "COMPUTER_ACCESS_TOKEN=" + "a" * 43 in config["cloud-init.user-data"]
    assert "HTTPS_PROXY=http://proxy:3128" in config["cloud-init.user-data"]
    assert "/etc/agnes-computer/brand" not in config["cloud-init.user-data"]
    assert "/etc/agnes-computer/launcher" not in config["cloud-init.user-data"]
    assert devices["home"]["path"] == "/home/agent"
    assert devices["home"]["source"] == f"{NAME}-home"
    assert devices["root"]["size"] == "20GiB"
    assert "shift" not in devices["share0"]


def test_up_is_idempotent_and_starts_a_stopped_computer(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    fake.instances[NAME]["status"] = "Stopped"
    fake.calls.clear()
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.json()["state"] == "running" and r.json()["launched"] is False
    assert [c[0] for c in fake.calls if c[0] in ("launch", "start", "volume_create")] == ["start"]


def test_up_remounts_a_changed_share_on_a_stopped_computer_only(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    fake.instances[NAME]["devices"] = {
        "home": {"type": "disk", "path": "/home/agent", "source": f"{NAME}-home"},
        "share0": {"type": "disk", "source": "/data/users/old@x.io", "path": "/data/users/old@x.io"},
    }
    fake.instances[NAME]["status"] = "Stopped"
    fake.calls.clear()
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    names = [c[0] for c in fake.calls if c[0] in ("set_devices", "start")]
    assert names == ["set_devices", "start"]
    devices = next(c for c in fake.calls if c[0] == "set_devices")[2]
    assert devices["share0"]["source"] == "/data/users/u@x.io"
    assert devices["home"]["source"] == f"{NAME}-home"
    fake.instances[NAME]["status"] = "Stopped"
    fake.calls.clear()
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert [c[0] for c in fake.calls if c[0] in ("set_devices", "start")] == ["start"]


def test_up_tolerates_a_start_that_lost_a_race_but_left_it_running(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    fake.instances[NAME]["status"] = "Stopped"

    async def raced(name):
        fake.instances[name]["status"] = "Running"
        raise IncusError(400, "The instance is already running")

    fake.start = raced
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.status_code == 200 and r.json()["ready"] is True

    async def broken(name):
        raise IncusError(500, "Failed to start")

    fake.instances[NAME]["status"] = "Stopped"
    fake.start = broken
    assert client.post(f"/computers/{NAME}/up", json=spec(), headers=H).status_code == 502


def test_concurrent_up_calls_launch_once(fake):
    plain_get = fake.get

    async def slow_get(name):
        meta = await plain_get(name)
        await asyncio.sleep(0)
        return meta

    fake.get = slow_get

    async def both():
        body = ComputerSpec(**spec())
        return await asyncio.gather(api.up(body, NAME), api.up(body, NAME))

    first, second = asyncio.run(both())
    assert [c[0] for c in fake.calls].count("launch") == 1
    assert first["launched"] is True and second["launched"] is False


def test_up_container_kind_sets_nesting_never_privileged(client, fake):
    r = client.post(f"/computers/{NAME}/up", json=spec(kind="container"), headers=H)
    assert r.status_code == 200, r.text
    _, _, _, config, devices, vm = next(c for c in fake.calls if c[0] == "launch")
    assert vm is False
    assert config["security.nesting"] == "true"
    assert config["security.syscalls.intercept.mknod"] == "true"
    assert config["security.syscalls.intercept.setxattr"] == "true"
    assert "security.privileged" not in config
    assert devices["share0"]["shift"] == "true"
    assert "root" not in devices


def test_ipv4_null_when_none_appears(client, fake, monkeypatch):
    monkeypatch.setattr(api, "IPV4_WAIT_SECONDS", 0.0)
    fake.instances[NAME] = {"status": "Running", "type": "virtual-machine", "config": {}, "state": {"network": {}}}
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.json() == {"name": NAME, "state": "running", "ipv4": None, "ready": False, "launched": False}


def test_up_waits_for_ready(client, fake, monkeypatch):
    monkeypatch.setattr(api, "IPV4_POLL_SECONDS", 0.0)
    fake.ready_after = 6
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.json() == {"name": NAME, "state": "running", "ipv4": "10.9.8.7", "ready": True, "launched": True}
    assert fake.probes > 6
    fake.probes = 0
    fake.ready_after = 10**6
    monkeypatch.setattr(api, "IPV4_WAIT_SECONDS", 0.0)
    late = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert late.status_code == 200 and late.json()["ready"] is False and late.json()["ipv4"] == "10.9.8.7"
    assert client.get(f"/computers/{NAME}/status", headers=H).json()["ready"] is False


def test_ipv4_ignores_interfaces_of_docker_inside_the_computer(client, fake):
    def addr(ip):
        return {"addresses": [{"family": "inet", "scope": "global", "address": ip}]}

    fake.instances[NAME] = {
        "status": "Running",
        "type": "virtual-machine",
        "config": {},
        "state": {
            "network": {"docker0": addr("172.17.0.1"), "br-1a2b": addr("172.18.0.1"), "enp5s0": addr("10.77.0.94")}
        },
    }
    assert client.get(f"/computers/{NAME}/status", headers=H).json()["ipv4"] == "10.77.0.94"


def test_token_required(client):
    assert client.get("/probe").status_code == 401
    assert client.get("/probe", headers={"X-Runner-Token": "wrong"}).status_code == 401
    assert client.post(f"/computers/{NAME}/up", json=spec()).status_code == 401
    probe = client.get("/probe", headers=H).json()
    assert probe["kvm"] is True and probe["pool_free_gb"] == 12.5


def test_short_server_token_fails_closed(client, monkeypatch):
    monkeypatch.setenv("APPS_RUNNER_TOKEN", "short")
    assert client.get("/probe", headers={"X-Runner-Token": "short"}).status_code == 401


@pytest.mark.parametrize(
    "name", ["agnes-c-", "agnes-c-00000000000", "agnes-c-00000000000G", "other-000000000001", "agnes-c-0000000000011"]
)
def test_name_must_match_prefix(client, name):
    assert client.get(f"/computers/{name}/status", headers=H).status_code == 400
    assert client.post(f"/computers/{name}/up", json=spec(), headers=H).status_code == 400


@pytest.mark.parametrize(
    "source",
    [
        "data/users/x",
        "/data/../etc",
        "/etc/passwd",
        "/database/x",
        "/data",
        "/data/",
        "/data/state/x",
        "/data/users",
        "/data/users/",
        "/data/.",
        "/data//x",
        "/data/x/",
        "/data/x/./y",
    ],
)
def test_bad_share_is_rejected(client, fake, source):
    body = spec(shares=[{"source": source, "path": "/x", "readonly": False}])
    r = client.post(f"/computers/{NAME}/up", json=body, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "bad_share"
    assert not fake.calls or all(c[0] != "launch" for c in fake.calls)


def test_share_source_is_translated_to_the_host_path(client, fake, monkeypatch):
    monkeypatch.setenv("COMPUTERS_HOST_DATA_DIR", "/var/lib/docker/volumes/lab_data/_data")
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    _, _, _, _, devices, _ = next(c for c in fake.calls if c[0] == "launch")
    assert devices["share0"]["source"] == "/var/lib/docker/volumes/lab_data/_data/users/u@x.io"
    assert devices["share0"]["path"] == "/data/users/u@x.io"


def test_env_other_than_proxy_variables_is_rejected(client):
    assert client.post(f"/computers/{NAME}/up", json=spec(env={"LD_PRELOAD": "x"}), headers=H).status_code == 422
    assert client.post(f"/computers/{NAME}/up", json=spec(access_token="short"), headers=H).status_code == 422


def test_status_stop_start_cycle(client, fake):
    assert client.get(f"/computers/{NAME}/status", headers=H).json()["state"] == "absent"
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    row = client.get(f"/computers/{NAME}/status", headers=H).json()
    assert row["state"] == "running" and row["kind"] == "vm" and row["ipv4"] == "10.9.8.7"
    assert client.post(f"/computers/{NAME}/stop", headers=H).json()["state"] == "stopped"
    assert client.post(f"/computers/{NAME}/start", headers=H).json()["state"] == "running"
    assert client.post("/computers/agnes-c-0000000000ff/stop", headers=H).status_code == 404


def test_rm_keep_home_leaves_volume(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    r = client.post(f"/computers/{NAME}/rm", json={"keep_home": True}, headers=H)
    assert r.json()["state"] == "absent"
    assert NAME not in fake.instances
    assert f"{NAME}-home" in fake.volumes


def test_rm_without_keep_home_removes_volume(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    client.post(f"/computers/{NAME}/rm", json={"keep_home": False}, headers=H)
    assert f"{NAME}-home" not in fake.volumes


def test_reset_recreates_and_keeps_home(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    fake.calls.clear()
    r = client.post(f"/computers/{NAME}/reset", json=spec(), headers=H)
    assert r.json()["state"] == "running"
    order = [c[0] for c in fake.calls if c[0] in ("delete", "volume_delete", "launch")]
    assert order == ["delete", "launch"]
    assert f"{NAME}-home" in fake.volumes


def test_list_returns_only_this_instances_computers_with_labels(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    other = "agnes-c-000000000002"
    client.post(f"/computers/{other}/up", json=spec(labels={"instance": "inst-2"}), headers=H)
    rows = client.get("/computers", params={"instance": "inst-1"}, headers=H).json()
    assert [r["name"] for r in rows] == [NAME]
    assert rows[0]["labels"]["owner"] == "u@x.io"


def test_incus_error_maps_to_502(client, fake):
    async def boom(*a, **k):
        raise IncusError(500, "disk full")

    fake.launch = boom
    r = client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert r.status_code == 502
    assert r.json() == {"detail": "incus_error", "code": 500, "message": "disk full"}


def test_bad_guest_path_is_rejected(client):
    body = spec(shares=[{"source": "/data/users/a@b.c", "path": "/mnt/../x", "readonly": False}])
    assert client.post(f"/computers/{NAME}/up", json=body, headers=H).json()["detail"] == "bad_share"


def test_valid_share_is_accepted(client):
    body = spec(shares=[{"source": "/data/users/a@b.c", "path": "/data/users/a@b.c", "readonly": True}])
    assert client.post(f"/computers/{NAME}/up", json=body, headers=H).status_code == 200


def test_label_cannot_override_the_uid(client):
    assert client.post(f"/computers/{NAME}/up", json=spec(labels={"uid": "0"}), headers=H).status_code == 422


def test_render_keeps_the_spec_uid_over_labels():
    rendered = render(ComputerSpec(**spec(labels={"owner": "x"})), NAME)
    assert rendered["config"]["user.agnes.uid"] == "1234"
    assert rendered["config"]["user.agnes.owner"] == "x"


def test_render_writes_the_brand_as_one_line_in_its_own_file():
    import base64

    import yaml

    rendered = render(ComputerSpec(**spec(brand="Acme 🌍\nLD_PRELOAD=x $(id)")), NAME)
    env, brand = yaml.safe_load(rendered["config"]["cloud-init.user-data"])["write_files"]
    assert (brand["path"], brand["permissions"], brand["encoding"]) == ("/etc/agnes-computer/brand", "0644", "b64")
    assert base64.b64decode(brand["content"]).decode() == "Acme 🌍LD_PRELOAD=x $(id)\n"
    assert "Acme" not in env["content"]


def test_rm_body_is_typed(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    assert client.post(f"/computers/{NAME}/rm", json={"keep_home": "maybe"}, headers=H).status_code == 422
    assert client.post(f"/computers/{NAME}/rm", json={"keep_home": "false"}, headers=H).status_code == 200
    assert f"{NAME}-home" not in fake.volumes


class FakeSocket:
    def __init__(self, frames=()):
        self.frames = list(frames)
        self.sent = []
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.frames:
            raise StopAsyncIteration
        return self.frames.pop(0)

    async def send(self, data):
        self.sent.append(data)

    async def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, error=None):
        self.error = error

    async def wait_operation(self, operation, timeout):
        if self.error:
            raise self.error
        return {"metadata": {"return": 3}}


def _handle(error=None):
    sockets = {"0": FakeSocket(), "1": FakeSocket([b"out"]), "2": FakeSocket([b"err"]), "control": FakeSocket()}
    return ExecHandle(FakeClient(error), "/1.0/operations/x", sockets), sockets


def test_exec_handle_streams_waits_and_closes_every_socket():
    asyncio.run(_streams_waits_and_closes())


async def _streams_waits_and_closes():
    handle, sockets = _handle()
    chunks = [item async for item in handle.output()]
    assert sorted(chunks) == [("stderr", b"err"), ("stdout", b"out")]
    assert await handle.wait() == 3
    assert all(sock.closed for sock in sockets.values())
    await handle.signal(9)
    assert json.loads(sockets["control"].sent[0]) == {"command": "signal", "signal": 9}


def test_exec_handle_aclose_after_failed_wait_closes_every_socket():
    asyncio.run(_aclose_after_failed_wait())


async def _aclose_after_failed_wait():
    handle, sockets = _handle(IncusError(500, "boom"))
    with pytest.raises(IncusError):
        await handle.wait()
    await handle.aclose()
    assert all(sock.closed for sock in sockets.values())
    await asyncio.sleep(0)


def test_exec_handle_aclose_unblocks_a_consumer_waiting_in_output():
    asyncio.run(_aclose_unblocks_output())


async def _aclose_unblocks_output():
    sockets = {"0": FakeSocket(), "1": BlockedSocket(), "2": BlockedSocket(), "control": FakeSocket()}
    handle = ExecHandle(FakeClient(), "/1.0/operations/x", sockets)
    consumer = asyncio.create_task(_drain(handle))
    await asyncio.sleep(0)
    await handle.aclose()
    assert await asyncio.wait_for(consumer, 1) == []


async def _drain(handle):
    return [item async for item in handle.output()]


class BlockedSocket(FakeSocket):
    async def __anext__(self):
        await asyncio.Event().wait()


def test_exec_runs_as_the_agent_and_returns_encoded_output(client, fake):
    seen = {}

    async def run(name, cmd, **kw):
        if cmd[:2] == ["/bin/sh", "-c"]:
            return 0, b"1001\n1002\n", b""
        seen.update(cmd=cmd, **kw)
        return 3, b"out", b"err"

    fake.run = run
    r = client.post(f"/computers/{NAME}/exec", json={"cmd": ["docker", "ps"], "timeout": 5}, headers=H)
    assert r.json() == {"exit_code": 3, "stdout": "b3V0", "stderr": "ZXJy"}
    assert seen == {
        "cmd": ["/usr/bin/setpriv", "--reuid=1001", "--regid=1002", "--init-groups", "--", "docker", "ps"],
        "timeout": 5,
        "env": {"HOME": "/home/agent", "USER": "agent", "LOGNAME": "agent", "PATH": "/usr/local/bin:/usr/bin:/bin"},
    }

    async def slow(name, cmd, **kw):
        if cmd[:2] == ["/bin/sh", "-c"]:
            return 0, b"1001\n1002\n", b""
        raise IncusError(408, "command timed out after 5s")

    fake.run = slow
    r = client.post(f"/computers/{NAME}/exec", json={"cmd": ["sleep", "9"], "timeout": 5}, headers=H)
    assert (r.status_code, r.json()["detail"]) == (504, "exec_timeout")
    assert client.post(f"/computers/{NAME}/exec", json={"cmd": ["x"], "timeout": 301}, headers=H).status_code == 422


def test_stop_of_a_guest_that_already_stopped_is_not_an_error(client, fake):
    client.post(f"/computers/{NAME}/up", json=spec(), headers=H)
    fake.instances[NAME]["status"] = "Stopped"
    fake.calls.clear()
    r = client.post(f"/computers/{NAME}/stop", headers=H)
    assert r.status_code == 200 and r.json()["state"] == "stopped"
    assert all(call[0] != "stop" for call in fake.calls)


def test_ensure_profile_isolates_the_nic_only():
    from services.computers_runner.incus import Incus

    posted = []

    async def scenario():
        incus = Incus("/nonexistent.sock")

        async def call(method, path, **kw):
            if method == "GET" and path.endswith("/agnes-computer"):
                raise IncusError(404, "not found")
            if method == "GET":
                return {
                    "metadata": {
                        "devices": {
                            "eth0": {"type": "nic", "network": "incusbr0"},
                            "root": {"type": "disk", "pool": "agnes"},
                        }
                    }
                }
            posted.append(kw["body"])
            return {}

        incus._call = call
        await incus.ensure_profile("agnes-computer")

    asyncio.run(scenario())
    devices = posted[0]["devices"]
    assert devices["eth0"]["security.port_isolation"] == "true"
    assert "security.port_isolation" not in devices["root"]


def test_run_timeout_survives_a_failing_kill_signal():
    from services.computers_runner.incus import Incus

    class Hung:
        async def close_stdin(self):
            pass

        async def output(self):
            await asyncio.Event().wait()
            yield ("stdout", b"")

        async def signal(self, signum):
            raise OSError("control socket closed")

        async def wait(self):
            return -1

        async def aclose(self):
            pass

    async def scenario():
        incus = Incus("/nonexistent.sock")

        async def fake_exec(name, cmd, **kw):
            return Hung()

        incus.exec = fake_exec
        await incus.run(NAME, ["sleep", "9"], timeout=0.05)

    with pytest.raises(IncusError) as info:
        asyncio.run(scenario())
    assert info.value.code == 408
