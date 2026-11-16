from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services.apps_runner.memory_budget import admission, check_capacity, helper_memory_options


class DockerContainer:
    def __init__(self, identity, memory, *, running=True, paused=False, restarting=False):
        self.id = identity
        self.attrs = {
            "State": {"Running": running, "Paused": paused, "Restarting": restarting},
            "HostConfig": {"Memory": memory},
        }

    def reload(self):
        pass


class DockerContainers:
    def __init__(self, rows):
        self.rows = rows

    def list(self, all=False, ignore_removed=False):
        return list(self.rows)

    def get(self, name):
        import docker.errors

        for row in self.rows:
            if row.id == name:
                return row
        raise docker.errors.NotFound(name)


def docker_host(rows, memory=1000):
    return SimpleNamespace(containers=DockerContainers(rows), info=lambda: {"MemTotal": memory})


def test_capacity_counts_all_allocations_and_only_excludes_exact_replacement():
    rows = [
        DockerContainer("core", 200),
        DockerContainer("app", 300, paused=True),
        DockerContainer("kai", 150, restarting=True),
        DockerContainer("exited", 9000, running=False),
    ]
    client = docker_host(rows)
    check_capacity(client, 250, 100)
    with pytest.raises(ValueError):
        check_capacity(client, 251, 100)
    check_capacity(client, 500, 100, replaced_id="app")
    rows.append(DockerContainer("unknown", 0))
    with pytest.raises(ValueError):
        check_capacity(client, 1, 100)


def test_refusal_preserves_replacement_and_setting_is_read_live(tmp_path, monkeypatch):
    from app import instance_config

    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    config = {"data_apps": {"host_memory_reserve_bytes": 100}}
    monkeypatch.setattr(instance_config, "_instance_config", config)
    original = DockerContainer("existing", 200)
    client = docker_host([original, DockerContainer("other", 800)])
    with pytest.raises(HTTPException) as raised, admission(client, 200, replace_name="existing"):
        client.containers.rows.remove(original)
    assert raised.value.status_code == 503
    assert raised.value.detail == "host_memory_capacity_exceeded"
    assert client.containers.rows[0] is original
    assert helper_memory_options("64m") == {"mem_limit": "64m"}
    config["data_apps"]["host_memory_reserve_bytes"] = 0
    assert helper_memory_options("64m") == {}
    with admission(client, 200, replace_name="existing") as selected:
        assert selected is original


def test_concurrent_admissions_do_not_overcommit_shared_host(tmp_path, monkeypatch):
    from app import instance_config

    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    monkeypatch.setattr(instance_config, "_instance_config", {"data_apps": {"host_memory_reserve_bytes": 100}})
    client = docker_host([DockerContainer("core", 200)])
    entered = Event()
    contender = Event()

    def first():
        with admission(client, 500):
            entered.set()
            assert contender.wait(5)
            client.containers.rows.append(DockerContainer("first", 500))
        return "created"

    def second():
        assert entered.wait(5)
        contender.set()
        try:
            with admission(client, 500):
                client.containers.rows.append(DockerContainer("second", 500))
        except HTTPException as exc:
            return exc.status_code, exc.detail
        return "created"

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_result = executor.submit(first)
        second_result = executor.submit(second)
        assert first_result.result(10) == "created"
        assert second_result.result(10) == (503, "host_memory_capacity_exceeded")
    assert [row.id for row in client.containers.rows] == ["core", "first"]


def test_independent_runner_projects_cannot_share_enabled_budget():
    first = DockerContainer("runner-one", 100)
    second = DockerContainer("runner-two", 100)
    for container, project in [(first, "first"), (second, "second")]:
        container.attrs["Config"] = {
            "Labels": {"com.docker.compose.service": "apps-runner", "com.docker.compose.project": project}
        }
    with pytest.raises(ValueError):
        check_capacity(docker_host([first, second]), 100, 100)
    second.attrs["Config"]["Labels"]["com.docker.compose.project"] = "first"
    with pytest.raises(ValueError):
        check_capacity(docker_host([first, second]), 100, 100)
    check_capacity(docker_host([first]), 100, 100)
