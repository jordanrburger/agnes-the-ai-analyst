from __future__ import annotations

import asyncio
import itertools
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from src.computers import service
from src.computers.config import ComputerSettings
from src.computers.errors import ComputerError
from src.computers.runner_client import (
    ComputersRunnerClient,
    ComputersRunnerError,
    ComputersRunnerUnavailable,
)


def make_settings(**over) -> ComputerSettings:
    base = {
        "backend": "incus",
        "kind": "auto",
        "image": "agnes-computer/2",
        "image_pinned": False,
        "cpus": 2,
        "memory_mb": 4096,
        "disk_gb": 20,
        "max_running": 2,
        "max_per_owner": 2,
        "pool_min_free_gb": 5,
        "idle_stop_minutes": 60,
        "terminate_idle_days": 0,
        "runner_url": "http://runner:8791",
    }
    base.update(over)
    return ComputerSettings(**base)


class FakeRepo:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.links: dict[str, dict] = {}
        self.ids = itertools.count(1)
        self.idle: list[dict] = []

    def create(self, owner_user_id, name, kind, image, cpus, memory_mb, disk_gb, is_default):
        n = next(self.ids)
        row = {
            "id": f"c{n}",
            "owner_user_id": owner_user_id,
            "name": name,
            "kind": kind,
            "status": "stopped",
            "incus_name": f"agnes-c-{n:012x}",
            "image": image,
            "cpus": cpus,
            "memory_mb": memory_mb,
            "disk_gb": disk_gb,
            "is_default": is_default,
            "access_token_ref": None,
            "last_used_at": None,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.rows[row["id"]] = row
        return dict(row)

    def get(self, computer_id):
        row = self.rows.get(computer_id)
        return dict(row) if row else None

    def get_default(self, owner):
        return next((dict(r) for r in self.rows.values() if r["owner_user_id"] == owner and r["is_default"]), None)

    def list_for_owner(self, owner):
        return [dict(r) for r in self.rows.values() if r["owner_user_id"] == owner]

    def list_all(self):
        return [dict(r) for r in self.rows.values()]

    def update(self, computer_id, **fields):
        if computer_id not in self.rows:
            raise KeyError(computer_id)
        self.rows[computer_id].update(fields)
        return dict(self.rows[computer_id])

    def admit_start(self, computer_id, max_running):
        holding = [r for r in self.rows.values() if r["status"] in ("starting", "running") and r["id"] != computer_id]
        if len(holding) >= max_running:
            return None
        return self.update(computer_id, status="starting")

    def touch(self, computer_id):
        self.rows[computer_id]["last_used_at"] = datetime.now(UTC).isoformat()

    def any_started(self):
        return any(r["last_used_at"] or r["status"] == "running" for r in self.rows.values())

    def delete(self, computer_id):
        self.rows.pop(computer_id, None)

    def assign(self, agent_id, computer_id, assigned_by):
        self.links[agent_id] = {"agent_id": agent_id, "computer_id": computer_id}

    def unassign(self, agent_id):
        self.links.pop(agent_id, None)

    def assignment(self, agent_id):
        return self.links.get(agent_id)

    def assignments_for(self, computer_id):
        return [dict(v) for v in self.links.values() if v["computer_id"] == computer_id]

    def idle_since(self, minutes):
        return [dict(r) for r in self.idle]


class FakeClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.live: list[str] = []
        self.snapshots: list[dict] = []
        self.kvm = True
        self.images: list[str] = []
        self.pool_free_gb: float | None = None
        self.launched: set[str] = set()
        self.fail_up: Exception | None = None
        self.exec_result = (0, b"", b"")

    def probe(self):
        self.calls.append(("probe",))
        return {"kvm": self.kvm, "images": self.images, "pool_free_gb": self.pool_free_gb}

    def up(self, name, spec):
        self.calls.append(("up", name, spec))
        if self.fail_up:
            raise self.fail_up
        launched = name not in self.launched
        self.launched.add(name)
        return {"name": name, "state": "running", "ipv4": None, "ready": False, "launched": launched}

    def stop(self, name):
        self.calls.append(("stop", name))
        return {}

    def rm(self, name, keep_home):
        self.calls.append(("rm", name, keep_home))
        return {}

    def list_sessions(self, name):
        return list(self.live)

    def list_snapshots(self, name):
        return [dict(s) for s in self.snapshots]

    def create_snapshot(self, name, snapshot):
        made = {"name": snapshot, "created_at": f"2026-11-08T10:00:{len(self.snapshots):02d}Z"}
        self.snapshots.append(made)
        return made

    def delete_snapshot(self, name, snapshot):
        self.calls.append(("delete_snapshot", snapshot))
        self.snapshots = [s for s in self.snapshots if s["name"] != snapshot]

    def restore_snapshot(self, name, snapshot):
        self.calls.append(("restore_snapshot", snapshot))

    def status(self, name):
        return {"state": "stopped", "ipv4": None, "ready": False, "sessions": 0}

    def exec(self, name, cmd, timeout=60):
        self.calls.append(("exec", name, cmd))
        return self.exec_result

    def names(self):
        return [c[0] for c in self.calls]


class FakeVault:
    def __init__(self):
        self.values: dict[str, str] = {}

    def get(self, name):
        return self.values.get(name)

    def upsert(self, name, value, conn=None):
        self.values[name] = value

    def insert_if_absent(self, name, value):
        return self.values.setdefault(name, value) == value

    def delete(self, name, conn=None):
        self.values.pop(name, None)


class FakeAgents:
    def __init__(self, agents):
        self.agents = agents

    def get_by_id(self, agent_id):
        return self.agents.get(agent_id)


class FakeUsers:
    def get_by_id(self, user_id):
        return {"id": user_id, "email": f"{user_id}@example.com"}


@pytest.fixture
def world(monkeypatch, tmp_path):
    repo, client, vault = FakeRepo(), FakeClient(), FakeVault()
    audits: list[dict] = []
    cfg = {"settings": make_settings()}
    monkeypatch.setattr(service, "computers_repo", lambda: repo)
    monkeypatch.setattr(service, "system_secrets_repo", lambda: vault)
    monkeypatch.setattr(service, "users_repo", lambda: FakeUsers())
    monkeypatch.setattr(service, "agents_repo", lambda: FakeAgents({"a1": {"id": "a1", "owner_user_id": "alice"}}))
    monkeypatch.setattr(service, "settings", lambda: cfg["settings"])
    monkeypatch.setattr(service, "enabled", lambda: True)
    monkeypatch.setattr(service, "runner_client", lambda: client)
    monkeypatch.setattr(service, "get_instance_id", lambda: "inst-1")
    monkeypatch.setattr(service, "user_root_dir", lambda email: tmp_path / "users" / email)
    monkeypatch.setattr(service, "write_audit", lambda **kw: audits.append(kw))

    class World:
        pass

    w = World()
    w.repo, w.client, w.vault, w.audits, w.cfg = repo, client, vault, audits, cfg
    return w


def row(w, owner="alice", status="stopped", default=False):
    r = w.repo.create(owner, "box", "vm", "agnes-computer/1", 2, 4096, 20, default)
    w.repo.rows[r["id"]]["status"] = status
    return w.repo.get(r["id"])


def test_start_refuses_at_the_servers_cap_only_when_one_is_set(world):
    row(world, "bob", "running")
    row(world, "carol", "starting")
    target = row(world, "alice")
    with pytest.raises(ComputerError) as err:
        service.start(target)
    assert err.value.code == "computer_capacity"
    assert err.value.message == (
        "The host that runs computers is already running 2 of them, as many as it allows. One starts again when "
        "another has been idle for 60 minutes, or an admin can raise the limit."
    )
    assert "up" not in world.client.names()
    with pytest.raises(ComputerError) as err:
        service.check_reset(target)
    assert err.value.code == "computer_capacity"
    world.cfg["settings"] = make_settings(max_running=0)
    service.check_reset(target)
    assert service.start(target)["status"] == "running"


def test_a_default_created_by_a_racing_request_is_reused(world, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    winner = row(world, "alice", default=True)
    reads = iter([None, winner])
    monkeypatch.setattr(world.repo, "get_default", lambda owner: next(reads))

    def lost(*args):
        raise IntegrityError("INSERT", {}, Exception("duplicate default"))

    monkeypatch.setattr(world.repo, "create", lost)
    assert service.ensure_default("alice")["id"] == winner["id"]


def test_start_builds_the_spec_and_sets_running_even_when_not_ready(world, tmp_path):
    target = row(world)
    result = service.start(target)
    assert result["status"] == "running"
    _, name, spec = next(c for c in world.client.calls if c[0] == "up")
    root = str(tmp_path / "users" / "alice@example.com")
    assert name == target["incus_name"]
    assert spec["shares"] == [{"source": root, "path": root, "readonly": False}]
    assert spec["labels"] == {"computer": target["id"], "owner": "alice", "instance": "inst-1"}
    assert len(spec["access_token"]) == 43
    assert world.vault.values[f"computers/access_token/{target['id']}"] == spec["access_token"]
    assert world.repo.rows[target["id"]]["access_token_ref"] == f"computers/access_token/{target['id']}"
    assert world.audits[-1]["action"] == "computer.start"
    service.start(world.repo.get(target["id"]))
    second = [c for c in world.client.calls if c[0] == "up"][-1][2]
    assert second["access_token"] == spec["access_token"]


def test_start_runner_failures_map_to_errors(world):
    target = row(world)
    world.client.fail_up = ComputersRunnerError(502, "incus_error", "500 disk full")
    with pytest.raises(ComputerError) as err:
        service.start(target)
    assert (err.value.status_code, err.value.code) == (502, "computers_runner_error")
    assert world.repo.rows[target["id"]]["status"] == "error"
    raced = row(world)
    world.client.status = lambda name: {"state": "running", "ipv4": None, "ready": False, "sessions": 0}
    assert service.start(raced)["status"] == "running"
    del world.client.status
    other = row(world)
    world.client.fail_up = ComputersRunnerUnavailable("down")
    with pytest.raises(ComputerError) as err:
        service.start(other)
    assert err.value.code == "computers_runner_unavailable"
    assert world.repo.rows[other["id"]]["status"] == "stopped"


def test_computer_for_run_never_returns_another_persons_computer(world):
    alices = row(world, "alice", "running", default=True)
    bobs = row(world, "bob", "running", default=True)
    world.repo.assign("a1", alices["id"], "alice")
    agent = {"id": "a1", "owner_user_id": "alice"}
    assert service.computer_for_run(agent, "alice")["id"] == alices["id"]
    assert service.computer_for_run(agent, "bob")["id"] == bobs["id"]
    assert service.computer_for_run(agent, "carol") is None
    world.repo.assign("a1", bobs["id"], "alice")
    assert service.computer_for_run(agent, "alice")["id"] == alices["id"]


def test_computer_for_run_without_an_agent_or_when_disabled(world, monkeypatch):
    mine = row(world, "alice", default=True)
    assert service.computer_for_run(None, "alice")["id"] == mine["id"]
    monkeypatch.setattr(service, "enabled", lambda: False)
    assert service.computer_for_run(None, "alice") is None
    world.repo.assign("a1", mine["id"], "alice")
    assert service.computer_for_run({"id": "a1", "owner_user_id": "alice"}, "alice") is None


AGENT = {"id": "a1", "owner_user_id": "alice", "name": "Invoice Watch"}


def test_agents_share_their_owners_computer_created_on_the_first_run(world):
    first = service.computer_for_run(AGENT, "alice")
    assert (first["name"], first["is_default"]) == ("My computer", True)
    assert world.repo.assignment("a1") is None
    assert service.computer_for_run({**AGENT, "id": "a2"}, "alice")["id"] == first["id"]
    created = [a for a in world.audits if a["action"] == "computer.create"]
    assert len(created) == 1 and created[0]["details"]["default"] is True
    assert len(world.repo.rows) == 1 and "up" not in world.client.names()


def test_a_second_computer_needs_room_under_the_persons_limit(world):
    world.cfg["settings"] = make_settings(max_per_owner=1)
    with pytest.raises(ComputerError) as err:
        service.own_computer(AGENT, "alice")
    assert (err.value.code, err.value.message) == (
        "computer_limit_per_owner",
        "You have reached your limit of 1 computer. An admin can raise it.",
    )
    mine = service.ensure_default("alice")
    with pytest.raises(ComputerError) as err:
        service.create("alice", "Second")
    assert err.value.code == "computer_limit_per_owner"
    world.cfg["settings"] = make_settings(max_per_owner=2)
    own = service.own_computer(AGENT, "alice")
    assert own["id"] != mine["id"] and (own["name"], own["is_default"]) == ("Invoice Watch", False)
    assert service.computer_for_run(AGENT, "alice")["id"] == own["id"]
    world.cfg["settings"] = make_settings(max_per_owner=1)
    assert service.computer_for_run(AGENT, "alice")["id"] == own["id"]
    assert service.computer_for_run({**AGENT, "id": "a2"}, "alice")["id"] == mine["id"]


def test_a_runner_probe_failure_does_not_break_the_run(world, monkeypatch):
    mine = row(world, "alice", default=True)

    def down():
        raise ComputersRunnerUnavailable("down")

    monkeypatch.setattr(world.client, "probe", down)
    assert service.computer_for_run(AGENT, "alice")["id"] == mine["id"]


def test_a_shared_or_default_agent_gets_no_machine_of_its_own(world):
    assert service.computer_for_run(AGENT, "bob") is None
    mine = row(world, "alice", default=True)
    assert service.computer_for_run({**AGENT, "is_default": True}, "alice")["id"] == mine["id"]
    assert len(world.repo.rows) == 1


def test_agent_computer_names_its_source(world, monkeypatch):
    mine = row(world, "alice", default=True)
    assert service.agent_computer(AGENT, "alice") == (mine, "owner_default")
    assert service.agent_computer(AGENT, "bob") == (None, "none")
    box = row(world, "alice")
    world.repo.assign("a1", box["id"], "alice")
    assert service.agent_computer(AGENT, "alice") == (box, "own")
    world.repo.assign("a2", box["id"], "alice")
    assert service.agent_computer(AGENT, "alice") == (box, "shared")
    monkeypatch.setattr(service, "enabled", lambda: False)
    assert service.agent_computer(AGENT, "alice") == (None, "none")


def test_reset_refused_while_sessions_live(world):
    target = row(world, status="running")
    world.client.live = ["s1"]
    for call in (service.reset, service.hibernate, service.remove):
        with pytest.raises(ComputerError) as err:
            call(target)
        assert err.value.code == "computer_busy"
    assert {"rm", "up", "stop"}.isdisjoint(world.client.names())


def test_reset_keeps_home_and_picks_up_the_current_image(world):
    target = row(world, status="running")
    result = service.reset(target)
    assert [c[:3] for c in world.client.calls if c[0] in ("rm", "up")] == [
        ("rm", target["incus_name"], True),
        ("up", target["incus_name"], world.client.calls[-1][2]),
    ]
    assert world.client.calls[-1][2]["image"] == "agnes-computer/2"
    assert result["image"] == "agnes-computer/2" and result["status"] == "running"


def test_remove_drops_home_vault_row_and_database_row(world):
    target = row(world, status="hibernated")
    world.vault.upsert(f"computers/access_token/{target['id']}", "x" * 43)
    service.remove(target)
    assert ("rm", target["incus_name"], False) in world.client.calls
    assert world.vault.values == {}
    assert world.repo.get(target["id"]) is None


def test_terminate_frees_the_instance_and_keeps_home_token_and_row(world):
    target = row(world, status="hibernated")
    world.vault.upsert(f"computers/access_token/{target['id']}", "x" * 43)
    result = service.terminate(target, reason="idle")
    assert ("rm", target["incus_name"], True) in world.client.calls
    assert result["status"] == "stopped" and world.repo.get(target["id"])["status"] == "stopped"
    assert world.vault.values
    audit = world.audits[-1]
    assert audit["action"] == "computer.remove"
    assert audit["details"]["reason"] == "idle" and audit["details"]["home_kept"] is True


def test_hibernate_sets_hibernated(world):
    target = row(world, status="running")
    assert service.hibernate(target)["status"] == "hibernated"


def test_snapshots_keep_newest_five_and_restore_leaves_asleep(world):
    target = row(world, status="running")
    world.client.snapshots = [
        {"name": f"snap-20261101-00000{i}", "created_at": f"2026-11-01T00:00:0{i}Z"} for i in range(5)
    ]
    made = service.take_snapshot(target)
    assert made["name"].startswith("snap-")
    assert ("delete_snapshot", "snap-20261101-000000") in world.client.calls
    assert len(service.list_snapshots(target)) == 5
    world.client.live = ["s1"]
    with pytest.raises(ComputerError) as busy:
        service.restore_snapshot(target, made["name"])
    assert busy.value.code == "computer_busy"
    world.client.live = []
    assert service.restore_snapshot(target, made["name"])["status"] == "hibernated"


def test_create_refuses_past_per_owner_limit(world):
    row(world, "alice")
    row(world, "alice")
    with pytest.raises(ComputerError) as err:
        service.create("alice", "third", None)
    assert err.value.code == "computer_limit_per_owner"


def test_create_reserves_the_default_slot(world):
    row(world, "alice")
    with pytest.raises(ComputerError) as err:
        service.create("alice", "second", None)
    assert err.value.code == "computer_limit_per_owner"
    assert service.ensure_default("alice")["is_default"]


def test_kind_resolution(world):
    world.client.kvm = False
    assert service.create("alice", "one", None)["kind"] == "container"
    world.cfg["settings"] = make_settings(kind="vm", max_per_owner=5)
    with pytest.raises(ComputerError) as err:
        service.create("alice", "two", None)
    assert err.value.code == "computer_kind_unavailable"
    world.client.kvm = True
    assert service.create("alice", "three", None)["kind"] == "vm"


def test_ensure_default_is_idempotent_and_makes_no_incus_up(world):
    first = service.ensure_default("alice")
    assert first["is_default"] and first["name"] == "My computer"
    assert service.ensure_default("alice")["id"] == first["id"]
    assert "up" not in world.client.names()


def test_disabled_refuses(world, monkeypatch):
    monkeypatch.setattr(service, "enabled", lambda: False)
    with pytest.raises(ComputerError) as err:
        service.ensure_default("alice")
    assert err.value.code == "computers_disabled"


def test_assign_checks_ownership(world):
    mine = row(world, "alice")
    theirs = row(world, "bob")
    with pytest.raises(ComputerError) as err:
        service.assign("a1", theirs["id"], "alice")
    assert err.value.code == "computer_not_found"
    with pytest.raises(ComputerError) as err:
        service.assign("a1", mine["id"], "bob")
    assert err.value.code == "computer_not_found"
    own_for_bob = row(world, "bob")
    with pytest.raises(ComputerError) as err:
        service.assign("a1", own_for_bob["id"], "bob")
    assert err.value.code == "agent_not_owned"
    service.assign("a1", mine["id"], "alice")
    assert world.repo.assignment("a1")["computer_id"] == mine["id"]
    service.unassign("a1", "alice")
    assert world.repo.assignment("a1") is None


def test_update_of_a_vanished_computer_is_not_found(world):
    gone = row(world)
    world.repo.delete(gone["id"])
    with pytest.raises(ComputerError) as err:
        service.start(gone)
    assert err.value.code == "computer_not_found"


def test_sweep_idle_hibernates_skips_busy_and_terminates_old(world):
    quiet = row(world, status="running")
    busy = row(world, status="running")
    world.repo.idle = [quiet, busy]

    original = world.client.list_sessions
    world.client.list_sessions = lambda name: ["s"] if name == busy["incus_name"] else original(name)
    old = row(world, status="hibernated")
    world.repo.rows[old["id"]]["last_used_at"] = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    world.cfg["settings"] = make_settings(terminate_idle_days=7)
    result = service.sweep_idle()
    assert result == {"hibernated": [quiet["id"]], "terminated": [old["id"]], "busy": [busy["id"]], "errors": []}
    assert world.repo.rows[old["id"]]["status"] == "stopped"
    assert world.audits[-1]["details"]["reason"] == "idle"


def test_sweep_idle_isolates_a_failing_computer(world):
    bad, good1, good2 = (row(world, status="running") for _ in range(3))
    world.repo.idle = [bad, good1, good2]
    original = world.client.stop

    def stop(name):
        if name == bad["incus_name"]:
            raise ComputersRunnerError(502, "incus_error", "boom")
        return original(name)

    world.client.stop = stop
    result = service.sweep_idle()
    assert result["hibernated"] == [good1["id"], good2["id"]]
    assert result["errors"] == [{"computer_id": bad["id"], "code": "computers_runner_error"}]


def test_status_heals_a_row_left_starting(world):
    stuck = row(world, status="starting")
    world.client.status = lambda name: {"state": "running", "ipv4": "10.0.0.2", "ready": True, "sessions": 0}
    assert service.status(stuck)["status"] == "running"
    assert world.repo.rows[stuck["id"]]["status"] == "running"


def test_status_keeps_a_failed_start_until_the_machine_runs(world):
    failed = row(world, status="error")
    world.client.status = lambda name: {"state": "stopped", "ipv4": None, "ready": False, "sessions": 0}
    assert service.status(failed)["status"] == "error"
    assert world.repo.rows[failed["id"]]["status"] == "error"
    world.client.status = lambda name: {"state": "running", "ipv4": "10.0.0.2", "ready": True, "sessions": 0}
    assert service.status(failed)["status"] == "running"


def test_services_need_a_running_computer_and_a_valid_container_name(world):
    stopped = row(world)
    with pytest.raises(ComputerError) as err:
        service.list_services(stopped)
    assert err.value.code == "computer_not_running"
    running = row(world, status="running")
    world.client.exec_result = (
        0,
        b'{"Names":"web","Image":"nginx","Status":"Up 1m","Ports":"80/tcp"}\n\n',
        b"",
    )
    assert service.list_services(running) == [{"name": "web", "image": "nginx", "status": "Up 1m", "ports": "80/tcp"}]
    with pytest.raises(ComputerError):
        service.stop_service(running, "-rf; x")
    service.stop_service(running, "web")
    assert world.client.calls[-1][2] == ["docker", "stop", "web"]


def test_view_url(world):
    target = row(world)
    assert (
        service.view_url(target, "vnc.html")
        == f"http://runner:8791/computers/{target['incus_name']}/proxy/6080/vnc.html"
    )


def test_client_speaks_the_sidecar_protocol(monkeypatch):
    monkeypatch.setattr("src.computers.runner_client.get_instance_id", lambda: "inst-1")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.url.params), request.headers["x-runner-token"]))
        if "boom" in request.url.path:
            return httpx.Response(502, json={"detail": "incus_error", "code": 500, "message": "disk full"})
        if request.url.path == "/computers":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"exit_code": 1, "stdout": "b2s=", "stderr": ""})

    client = ComputersRunnerClient("http://r:1/", "tok", transport=httpx.MockTransport(handler))
    assert client.list_computers() == []
    assert seen[-1] == ("GET", "/computers", {"instance": "inst-1"}, "tok")
    assert client.exec("n", ["true"]) == (1, b"ok", b"")
    with pytest.raises(ComputersRunnerError) as err:
        client.status("boom")
    assert err.value.status_code == 502 and "disk full" in str(err.value)
    assert client.proxy_url("n", 6080, "/a") == "http://r:1/computers/n/proxy/6080/a"

    def refuse(request):
        raise httpx.ConnectError("no")

    with pytest.raises(ComputersRunnerUnavailable):
        ComputersRunnerClient("http://r:1", "t", transport=httpx.MockTransport(refuse)).probe()


def test_session_stream_yields_decoded_frames_with_their_offsets():
    body = b'{"stream":"stdout","data":"aGk=","offset":5}\n\nnot json\n{"stream":"stderr","data":"ZXJy"}\n'
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, content=body)

    client = ComputersRunnerClient("http://r:1", "t", async_transport=httpx.MockTransport(handler))

    async def collect(**offsets):
        return [f async for f in client.session_stream("n", "s", False, **offsets)]

    assert asyncio.run(collect()) == [("stdout", b"hi", 5), ("stderr", b"err", None)]
    asyncio.run(collect(out=5, err=0))
    assert seen == [{"replay": "false"}, {"replay": "false", "out": "5", "err": "0"}]


def test_the_image_follows_the_kind_and_falls_back_to_the_newest_build_of_the_release(world, monkeypatch):
    def launched():
        return [call for call in world.client.calls if call[0] == "up"][-1][2]["image"]

    monkeypatch.setattr(service, "APP_VERSION", "2026.45.0+2026.11.200")
    world.cfg["settings"] = make_settings(image="agnes-computer/2026.45.0+2026.11.200", max_per_owner=5)
    created = service.create("alice", "box", "container")
    assert created["image"] == "agnes-computer/2026.45.0+2026.11.200/container"
    world.client.images = [
        "agnes-computer/2026.44.9/container",
        "agnes-computer/2026.45.0+2026.11.99/container",
        "agnes-computer/2026.45.0+2026.11.100/container",
        "agnes-computer/2026.45.0+2026.11.150",
    ]
    assert service.start(created)["image"] == "agnes-computer/2026.45.0+2026.11.100/container"
    world.client.images.append("agnes-computer/2026.45.0+2026.11.200/container")
    restarted = service.start(created)
    assert launched() == "agnes-computer/2026.45.0+2026.11.200/container"
    assert restarted["image"] == "agnes-computer/2026.45.0+2026.11.100/container"
    world.client.images = ["agnes-computer/2026.45.0_2026.11.250/container"]
    service.start(created)
    assert launched() == "agnes-computer/2026.45.0_2026.11.250/container"
    world.client.images = []
    world.cfg["settings"] = make_settings(image="agnes-computer/rnd", image_pinned=True, max_per_owner=5)
    assert service.start(row(world))["image"] == "agnes-computer/rnd"
    assert service.create("alice", "pinned", "container")["image"] == "agnes-computer/rnd/container"


def test_start_does_not_count_the_computer_against_itself(world):
    world.cfg["settings"] = make_settings(max_running=1)
    target = row(world, status="starting")
    stale = {**target, "status": "hibernated"}
    assert service.start(stale)["status"] == "running"


def test_a_lost_up_race_leaves_the_row_the_winner_set(world):
    target = row(world)

    def lost(name, spec):
        world.repo.rows[target["id"]]["status"] = "running"
        raise ComputersRunnerError(502, "incus_error", "500 already exists")

    world.client.up = lost
    with pytest.raises(ComputerError):
        service.start(target)
    assert world.repo.rows[target["id"]]["status"] == "running"


@pytest.mark.parametrize(
    "detail,status,code",
    [("path_refused", 400, "path_refused"), ("not_found", 404, "not_found"), ("absent", 404, "not_found")],
)
def test_sidecar_client_errors_are_not_runner_faults(world, detail, status, code):
    target = row(world, status="running")

    def refuse(name, path):
        raise ComputersRunnerError(400, detail)

    world.client.list_files = refuse
    with pytest.raises(ComputerError) as err:
        service.list_files(target, "/")
    assert (err.value.status_code, err.value.code) == (status, code)
    assert world.repo.rows[target["id"]]["status"] == "running"


def test_reset_with_the_runner_gone_after_rm_leaves_no_running_row(world):
    target = row(world, status="running")
    world.client.fail_up = ComputersRunnerUnavailable("down")
    with pytest.raises(ComputerError):
        service.reset(target)
    assert ("rm", target["incus_name"], True) in world.client.calls
    assert world.repo.rows[target["id"]]["status"] == "stopped"


def test_reset_that_loses_the_runner_frees_its_slot(world):
    world.cfg["settings"] = make_settings(max_running=1)
    target = row(world, status="hibernated")
    other = row(world, "bob")

    def gone(name, keep_home):
        raise ComputersRunnerUnavailable("down")

    world.client.rm = gone
    with pytest.raises(ComputerError) as err:
        service.reset(target)
    assert err.value.code == "computers_runner_unavailable"
    assert world.repo.rows[target["id"]]["status"] == "hibernated"
    assert service.start(other)["status"] == "running"


def test_admit_of_a_vanished_computer_is_not_found(world):
    with pytest.raises(ComputerError) as err:
        service._admit("missing")
    assert err.value.code == "computer_not_found"


def test_conversations_wait_for_the_host_until_its_runner_and_image_are_up(world, monkeypatch):
    monkeypatch.setattr(service, "_host_ready", False)
    monkeypatch.setattr(service, "_host_checked_at", None)
    monkeypatch.setattr(service, "HOST_READY_RECHECK_SECONDS", 0.0)
    probe = world.client.probe

    def down():
        raise ComputersRunnerUnavailable("down")

    world.client.probe = down
    assert service.host_ready() is False
    world.client.probe = probe
    assert service.host_ready() is False
    world.client.images = ["agnes-computer/2"]
    assert service.host_ready() is True
    world.client.probe = down
    assert service.host_ready() is True


def test_a_pinned_image_makes_the_host_ready_only_once_the_runner_lists_it(world, monkeypatch):
    monkeypatch.setattr(service, "_host_ready", False)
    monkeypatch.setattr(service, "_host_checked_at", None)
    monkeypatch.setattr(service, "HOST_READY_RECHECK_SECONDS", 0.0)
    world.cfg["settings"] = make_settings(image="agnes-computer/team", image_pinned=True, kind="container")
    assert service.host_ready() is False
    world.client.images = ["agnes-computer/team/container"]
    assert service.host_ready() is True


def test_a_host_that_already_ran_a_computer_is_ready_without_its_runner(world, monkeypatch):
    monkeypatch.setattr(service, "_host_ready", False)
    monkeypatch.setattr(service, "_host_checked_at", None)
    used = row(world, "alice", status="stopped")
    world.repo.touch(used["id"])

    def down():
        raise ComputersRunnerUnavailable("down")

    monkeypatch.setattr(world.client, "probe", down)
    assert service.host_ready() is True
