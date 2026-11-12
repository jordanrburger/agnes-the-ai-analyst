import configparser
import fcntl
import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import socket
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

_SPEC = importlib.util.spec_from_file_location("host_runtime", "scripts/ops/agnes-chat-runtime-reconcile.py")
host = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(host)
IMAGE = "registry.example/agnes@sha256:" + "a" * 64
TAG = "agnes-chat-sandbox:native-" + "b" * 64


@pytest.fixture
def machine(tmp_path, monkeypatch):
    root = tmp_path / "host"
    app = root / "app"
    state = root / "data/state"
    app.mkdir(parents=True)
    state.mkdir(parents=True)
    (app / "scripts/ops").mkdir(parents=True)
    (app / "native_runtime").mkdir()
    shutil.copyfile("scripts/ops/native_runtime/configure_runtime.py", app / "native_runtime/configure_runtime.py")
    for name in ("agnes-chat-runtime-reconcile.py", "agnes-native-runtime-bundle.py"):
        (app / "scripts/ops" / name).write_text("release-file")
    services = {
        "app": {"image": "legacy", "restart": "always"},
        "apps-runner": {"image": "legacy", "restart": "unless-stopped", "profiles": ["apps"]},
        "caddy": {"image": "caddy", "restart": "unless-stopped", "profiles": ["tls"]},
    }
    for entry in services.values():
        entry["mem_limit"] = 64 * 1024**2
    networks = {
        "default": {"name": "agnes_default"},
        "agnes-apps": {"name": "agnes-apps"},
        "agnes-apps-internal": {"name": "agnes-apps-internal", "internal": True},
        "agnes-kai-sandbox": {"name": "agnes-kai-sandbox"},
    }
    (app / "docker-compose.yml").write_text(
        yaml.safe_dump({"name": "agnes", "services": services, "networks": networks})
    )
    (app / "docker-compose.kai-agent.yml").write_text(
        yaml.safe_dump(
            {"services": {name: {"image": "kai", "restart": "always"} for name in ("kai-agent", "kai-agent-pg")}}
        )
    )
    (app / "docker-compose.tls.yml").write_text("services: {}\n")
    (app / "Caddyfile").write_text("tls")
    (app / "agnes-auto-upgrade.sh").write_text("#!/bin/sh\nexit 0\n")
    (state / "certs").mkdir()
    for name in ("fullchain.pem", "privkey.pem"):
        (state / "certs" / name).write_text("certificate")
    original_env = "AGNES_TAG=stable\nCOMPOSE_FILE=docker-compose.yml:docker-compose.kai-agent.yml\nAGNES_CHAT_PROVIDER=kai-agent\nAPPS_RUNNER_TOKEN=preserved-secret\n"
    (app / ".env").write_text(original_env)
    (state / "instance.yaml").write_text(yaml.safe_dump({"chat": {"provider": "docker", "docker_image": TAG}}))
    socket_dir = tempfile.TemporaryDirectory(prefix="runtime-", dir="/tmp")
    sock_path = Path(socket_dir.name) / "docker.sock"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(sock_path))
    rows = {}
    for name in ("app", "caddy", "kai-agent", "kai-agent-pg"):
        rows[name] = {
            "Id": name,
            "Config": {"Labels": {"com.docker.compose.project": "agnes", "com.docker.compose.service": name}},
            "State": {"Running": False, "Health": {"Status": "healthy"}},
            "HostConfig": {"RestartPolicy": {"Name": "always", "MaximumRetryCount": 0}},
        }
    calls = []
    allocation_probe = {"enabled": False, "started": False, "observations": []}
    host_info = {"MemTotal": 1024**3, "NCPU": 4}
    for row in rows.values():
        row["HostConfig"]["Memory"] = 64 * 1024**2
    units = {name: "masked" for name in ("docker.service", "docker.socket", "google-startup-scripts.service")}
    failures = set()

    original_lstat = Path.lstat

    def host_lstat(path, *args, **kwargs):
        info = original_lstat(path, *args, **kwargs)
        if path.is_relative_to(root) or path in root.parents:
            values = list(info)
            values[4] = os.geteuid()
            if path in root.parents:
                values[0] &= ~0o022
            if path == app / ".env" and path.read_text() == original_env:
                values[4] = 999
            return os.stat_result(values)
        return info

    def run(args, **kwargs):
        calls.append(list(args))
        if allocation_probe["enabled"]:
            phase = (
                "up"
                if "up" in args
                else "standalone"
                if args[:2] == ["docker", "start"]
                else "health"
                if args[:2] == ["docker", "ps"] and allocation_probe["started"]
                else None
            )
            if phase:
                descriptor = os.open(state / "host-memory-admission.lock", os.O_RDWR)
                try:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        blocked = True
                    else:
                        blocked = False
                    allocation_probe["observations"].append((phase, blocked))
                finally:
                    os.close(descriptor)
                if phase == "up":
                    allocation_probe["started"] = True
        if any(item in args for item in failures):
            return SimpleNamespace(returncode=1, stdout="", stderr="failed")
        output = ""
        if args[:2] == ["docker", "compose"]:
            config = {"name": "agnes", "services": {}, "networks": {}}
            profiles = []
            for i, arg in enumerate(args):
                if arg == "-f":
                    document = yaml.safe_load(Path(args[i + 1]).read_text())
                    config["networks"].update(document.get("networks", {}))
                    for name, entry in document.get("services", {}).items():
                        config["services"].setdefault(name, {}).update(entry)
                if arg == "--profile":
                    profiles.append(args[i + 1])
            if "--format" in args:
                output = json.dumps(config)
            if "up" in args:
                targets = args[args.index("-d") + 1 :]
                for name, entry in config["services"].items():
                    if targets and name not in targets:
                        continue
                    if not targets and entry.get("profiles") and not set(entry["profiles"]) & set(profiles):
                        continue
                    rows.setdefault(
                        name,
                        {
                            "Id": name,
                            "Name": "/" + name,
                            "Config": {
                                "Image": entry.get("image", "legacy"),
                                "Labels": {"com.docker.compose.project": "agnes", "com.docker.compose.service": name},
                            },
                            "State": {},
                            "HostConfig": {},
                        },
                    )
                    rows[name]["State"] = {"Running": True, "Health": {"Status": "healthy"}}
                    rows[name]["HostConfig"]["Memory"] = entry.get(
                        "mem_limit", rows[name]["HostConfig"].get("Memory", 0)
                    )
                    rows[name]["HostConfig"]["RestartPolicy"] = {
                        "Name": entry.get("restart", "no"),
                        "MaximumRetryCount": 0,
                    }
        elif args[:2] == ["docker", "info"]:
            output = json.dumps(host_info)
        elif args[:3] == ["docker", "image", "inspect"]:
            output = json.dumps([{"Config": {"Labels": {"agnes.native-runtime.bundle": "1"}}}])
        elif args[:2] == ["docker", "ps"]:
            output = "\n".join(
                key
                for key, row in rows.items()
                if "--filter" not in args
                or row["Config"].get("Labels", {}).get("com.docker.compose.project") == "agnes"
            )
        elif args[:2] == ["docker", "inspect"]:
            output = json.dumps([rows[key] for key in args[2:]])
        elif args[:2] == ["docker", "update"]:
            rows[args[-1]]["HostConfig"]["RestartPolicy"]["Name"] = args[2].split("=", 1)[1]
        elif args[:2] == ["docker", "start"]:
            rows[args[-1]]["State"]["Running"] = True
        elif args[:2] == ["docker", "stop"]:
            rows[args[-1]]["State"]["Running"] = False
        elif args[:3] == ["docker", "network", "inspect"]:
            output = json.dumps(
                [
                    {
                        "Name": name,
                        "Driver": "bridge",
                        "Internal": networks[name].get("internal", False),
                        "IPAM": {"Config": [{"Subnet": f"172.{20 + list(networks).index(name)}.0.0/16"}]},
                    }
                    for name in args[3:]
                ]
            )
        elif args[:2] == ["systemctl", "unmask"]:
            for name in args[2:]:
                units[name] = "loaded"
        elif args[:2] == ["systemctl", "show"]:
            output = "inactive" if "--property=ActiveState" in args else units.get(args[-1], "loaded")
        return SimpleNamespace(returncode=0, stdout=output, stderr="")

    monkeypatch.setattr(Path, "lstat", host_lstat)
    monkeypatch.setattr(host.subprocess, "run", run)
    monkeypatch.setattr(host, "ROOT_UID", os.geteuid())
    data = SimpleNamespace(
        app=app,
        state=state,
        socket=sock_path,
        rows=rows,
        calls=calls,
        units=units,
        failures=failures,
        root=root,
        original_env=original_env,
        host_info=host_info,
        allocation_probe=allocation_probe,
    )
    yield data
    sock.close()
    socket_dir.cleanup()


def plan_for(machine):
    plan = host.prepare(
        machine.app, machine.state, IMAGE, docker_socket=machine.socket, captured_ids=list(machine.rows)
    )
    plan["systemd_root"] = machine.root / "systemd"
    plan["upgrade_path"] = machine.root / "usr/local/bin/agnes-auto-upgrade.sh"
    plan["record"].update(boot_hold_units=list(machine.units), active_units=["cron.service"])
    return plan


def test_controlled_switch_preserves_https_and_disables_kai_across_boot(machine):
    machine.units["example-bootstrap.timer"] = "masked"
    plan = plan_for(machine)
    assert (machine.app / ".env").read_text() == machine.original_env
    assert not (machine.app / "runtime-control").exists()
    host.apply(plan, verify_stopped=lambda: None)
    record = host.read_record(machine.app)
    assert record["profiles"] == ["tls", "apps"]
    assert machine.rows["caddy"]["State"]["Running"]
    assert machine.rows["app"]["HostConfig"]["RestartPolicy"]["Name"] == "always"
    assert machine.rows["apps-runner"]["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
    assert set(machine.units.values()) == {"loaded"}
    assert not (machine.app / "runtime-control" / host.PENDING).exists()
    assert host.dotenv(machine.app / ".env")["APPS_RUNNER_TOKEN"] == "preserved-secret"
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(machine.root / "systemd/agnes-chat-runtime-boot.service")
    boot_args = shlex.split(unit["Service"]["ExecStart"])[2:]
    for row in machine.rows.values():
        row["State"]["Running"] = False
    machine.rows["kai-agent"]["State"]["Running"] = True
    machine.rows["kai-agent"]["HostConfig"]["RestartPolicy"]["Name"] = "always"
    assert host.main([*boot_args, "--docker-socket", str(machine.socket)]) == 0
    assert machine.rows["caddy"]["State"]["Running"]
    for name in ("kai-agent", "kai-agent-pg"):
        assert not machine.rows[name]["State"]["Running"]
        assert machine.rows[name]["HostConfig"]["RestartPolicy"]["Name"] == "no"
    assert (machine.app / host.KAI_OVERLAY).is_file()


def test_provider_change_does_not_apply_on_boot_and_explicit_rollback_preserves_kai(machine):
    host.apply(plan_for(machine), verify_stopped=lambda: None)
    (machine.state / "instance.yaml").write_text("chat:\n  provider: kai-agent\n")
    calls = len(machine.calls)
    with pytest.raises(ValueError, match="explicit maintenance"):
        host.boot(machine.app, docker_socket=machine.socket)
    assert len(machine.calls) == calls
    for row in machine.rows.values():
        row["State"]["Running"] = False
    plan = plan_for(machine)
    host.apply(plan, verify_stopped=lambda: None)
    assert machine.rows["kai-agent"]["State"]["Running"]
    assert machine.rows["kai-agent-pg"]["HostConfig"]["RestartPolicy"]["Name"] == "always"
    assert host.dotenv(machine.app / ".env")["AGNES_CHAT_PROVIDER"] == "kai-agent"


def test_metadata_firewall_precedes_runtime_and_docker_restart(machine):
    plan = plan_for(machine)
    host.apply(plan, verify_stopped=lambda: None)
    policy = json.loads((machine.app / "runtime-control/metadata-firewall.json").read_text())
    assert "172.21.0.0/16" in policy["subnets"]
    assert "172.20.0.0/16" not in policy["subnets"]
    firewall = next(i for i, call in enumerate(machine.calls) if call[0] == "iptables-restore")
    start = next(i for i, call in enumerate(machine.calls) if call[:2] == ["docker", "compose"] and "up" in call)
    assert firewall < start
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(machine.root / "systemd/docker.service.d/80-agnes-metadata.conf")
    args = shlex.split(unit["Service"]["ExecStartPre"])[2:]
    machine.calls.clear()
    assert host.main(args) == 0
    assert machine.calls and all(
        call[0] in {"iptables", "ip6tables", "iptables-restore", "ip6tables-restore"} for call in machine.calls
    )
    machine.failures.add("iptables")
    assert host.main(args) == 78


def test_metadata_firewall_failure_prevents_starting_runtime(machine):
    plan = plan_for(machine)
    machine.failures.add("iptables")
    with pytest.raises(ValueError, match="command failed"):
        host.apply(plan, verify_stopped=lambda: None)
    assert not any(call[:2] == ["docker", "compose"] and "up" in call for call in machine.calls)
    assert not (machine.app / "runtime-control" / host.RECORD).exists()


@pytest.mark.parametrize("network", ["agnes_default", "undeclared-sandbox"])
def test_metadata_protection_refuses_uncontrolled_or_application_network(machine, network):
    document = yaml.safe_load((machine.state / "instance.yaml").read_text())
    document["chat"]["docker_network"] = network
    (machine.state / "instance.yaml").write_text(yaml.safe_dump(document))
    with pytest.raises(ValueError, match="dedicated Compose bridge"):
        plan_for(machine)
    assert not (machine.app / "runtime-control").exists()
    assert not any("up" in call or "create" in call for call in machine.calls)


def test_failed_start_leaves_private_recovery_and_cannot_boot_or_finalize(machine):
    plan = plan_for(machine)
    machine.failures.add("up")
    with pytest.raises(ValueError, match="command failed"):
        host.apply(plan, verify_stopped=lambda: None)
    control = machine.app / "runtime-control"
    with (control / host.PENDING).open() as stream:
        pending = json.load(stream)
    assert (
        host.digest(Path(pending["recovery_directory"]) / ".env")
        == hashlib.sha256(machine.original_env.encode()).hexdigest()
    )
    assert not (control / host.RECORD).exists()
    assert all(row["HostConfig"]["RestartPolicy"]["Name"] == "no" for row in machine.rows.values())
    assert host.main(["finalize", "--app-dir", str(machine.app)]) == 78
    assert host.main(["boot", "--app-dir", str(machine.app)]) == 78


def test_finalization_retries_after_unmask_failure_without_restarting_original_containers(machine):
    machine.failures.add("unmask")
    with pytest.raises(ValueError, match="command failed"):
        host.apply(plan_for(machine), verify_stopped=lambda: None)
    assert (machine.app / "runtime-control" / host.RECORD).exists()
    with (machine.app / "runtime-control" / host.PENDING).open() as stream:
        pending = json.load(stream)
    assert pending["phase"] == "healthy"
    machine.failures.clear()
    for row in machine.rows.values():
        row["State"]["Running"] = False
    assert host.main(["finalize", "--app-dir", str(machine.app), "--docker-socket", str(machine.socket)]) == 0
    assert not (machine.app / "runtime-control" / host.PENDING).exists()
    assert ["docker", "start", "kai-agent"] not in machine.calls
    assert machine.rows["app"]["HostConfig"]["RestartPolicy"]["Name"] == "always"


def test_unmanaged_restore_is_noop_and_changed_release_is_rejected(machine):
    assert host.prepare(machine.app, machine.state, IMAGE, restoring=True) is None
    assert machine.calls == []
    host.apply(plan_for(machine), verify_stopped=lambda: None)
    (machine.app / "scripts/ops/agnes-chat-runtime-reconcile.py").write_text("different release")
    with pytest.raises(ValueError, match="release files changed"):
        host.boot(machine.app, docker_socket=machine.socket)


def test_maintenance_guard_and_inherited_environment_do_not_bypass_switch(machine, monkeypatch):
    monkeypatch.setenv("AGNES_CHAT_PROVIDER", "kai-agent")
    monkeypatch.setenv("APPS_RUNNER_TOKEN", "untrusted-token")
    plan = plan_for(machine)
    assert "AGNES_CHAT_PROVIDER" not in plan["environment"]
    assert "APPS_RUNNER_TOKEN" not in plan["environment"]

    def fail():
        raise ValueError("writers restarted")

    with pytest.raises(ValueError, match="writers restarted"):
        host.apply(plan, verify_stopped=fail)
    assert not (machine.app / "runtime-control").exists()


def test_trust_check_refuses_application_owned_ancestor(tmp_path, monkeypatch):
    path = tmp_path / "record"
    path.write_text("{}")
    monkeypatch.setattr(host, "ROOT_UID", os.geteuid() + 1)
    with pytest.raises(ValueError, match="root-owned"):
        host.trusted(path)


@pytest.mark.parametrize("background", [False, True])
def test_maintenance_entrypoint_restores_only_declared_standalone_apps(machine, monkeypatch, background):
    source = Path("scripts/ops/native_runtime")
    shutil.copytree(
        source, machine.app / "native_runtime", ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True
    )
    for name, row in machine.rows.items():
        row["Name"] = "/" + name
        row["Config"]["Image"] = "legacy"
    machine.rows["data-app"] = {
        "Id": "data-app",
        "Name": "/agnes-dataapp-report",
        "Config": {"Image": "report:v1", "Labels": {}},
        "State": {"Running": False},
        "HostConfig": {"Memory": 64 * 1024**2, "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
    }
    original_stat = Path.stat
    original_read = Path.read_text
    socket_info = original_stat(machine.socket)

    def stat_host(path, *args, **kwargs):
        if path == Path("/var/run/docker.sock"):
            return socket_info
        return original_stat(path, *args, **kwargs)

    def read_host(path, *args, **kwargs):
        if path == Path("/proc/sys/kernel/random/boot_id"):
            return "captured-boot"
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_host)
    monkeypatch.setattr(Path, "read_text", read_host)
    monkeypatch.setattr(host, "SYSTEMD_ROOT", machine.root / "systemd")
    monkeypatch.setattr(host, "UPGRADE_PATH", machine.root / "usr/local/bin/agnes-auto-upgrade.sh")
    state = {
        "stopped": True,
        "backups": [{"restore_verified": True}],
        "migration": {"verified_complete": True},
        "runtime_settings_verified": True,
        "boot_hold_units": list(machine.units),
        "active_units": ["cron.service", "agnes-state-applier.timer"],
        "original_boot": "captured-boot",
        "stopped_containers": list(machine.rows),
        "scope": {
            "dedicated_host": True,
            "compose_project": "agnes",
            "owned_container_names": ["agnes-dataapp-report"],
            "owned_container_ids": {"agnes-dataapp-report": "data-app"},
            "container_names": {key: row["Name"] for key, row in machine.rows.items()},
        },
    }
    config = {
        "mode": "native",
        "application_root": str(machine.app),
        "state_root": str(machine.state),
        "application_image": IMAGE,
        "compose_project": "agnes",
        "host_memory_bytes": machine.host_info["MemTotal"],
        "host_cpus": machine.host_info["NCPU"],
        "sandbox_count": 1,
        "sandbox_memory_bytes": 128 * 1024**2,
        "sandbox_cpus": 1,
        "reserve_memory_bytes": 128 * 1024**2,
        "reserve_cpus": 1,
    }
    if background:
        inventory = [{"chat_id": "old-chat", "engine_chat_id": "old-engine", "history_sha256": "b" * 64}]
        config["workspace_migration"] = "background"
        state.pop("migration")
        state.update(
            original_provider="kai-agent",
            configuration_sha256="a" * 64,
            background_migration={
                "configuration_sha256": "a" * 64,
                "inventory": inventory,
                "inventory_sha256": hashlib.sha256(json.dumps(inventory, sort_keys=True).encode()).hexdigest(),
            },
        )
    (machine.state / "instance.yaml").write_text("chat:\n  provider: kai-agent\n")
    with pytest.raises(ValueError, match="approved maintenance target"):
        host.reconcile(maintenance_state=state, configuration=config)
    assert not (machine.app / "runtime-control").exists()
    assert not any(
        call[:2] in (["docker", "update"], ["docker", "start"], ["docker", "stop"]) for call in machine.calls
    )
    assert not any(call[0] == "systemctl" for call in machine.calls)
    (machine.state / "instance.yaml").write_text(yaml.safe_dump({"chat": {"provider": "docker", "docker_image": TAG}}))
    (machine.state / "host-memory-admission.lock").touch(mode=0o600)
    compose_path = machine.app / "docker-compose.yml"
    target = yaml.safe_load(compose_path.read_text())
    target["services"]["apps-runner"]["mem_limit"] = 1024**3
    compose_path.write_text(yaml.safe_dump(target))
    transition = []
    with pytest.raises(ValueError, match="exceed host RAM"):
        host.reconcile(
            maintenance_state=state,
            configuration=config,
            before_transition=lambda transition=transition: transition.append("started"),
        )
    assert not transition
    assert not (machine.app / "runtime-control").exists()
    target["services"]["apps-runner"]["mem_limit"] = 64 * 1024**2
    compose_path.write_text(yaml.safe_dump(target))
    machine.allocation_probe["enabled"] = True
    record = host.reconcile(
        maintenance_state=state,
        configuration=config,
        before_transition=lambda transition=transition: transition.append("started"),
    )
    assert transition == ["started"]
    assert ("up", True) in machine.allocation_probe["observations"]
    assert ("standalone", True) in machine.allocation_probe["observations"]
    assert ("health", False) in machine.allocation_probe["observations"]
    assert all("--wait" not in call for call in machine.calls if "up" in call)
    assert record["provider"] == "docker"
    assert record["workspace_migration"]["migration_verified"] is not background
    assert record["workspace_migration"]["background_migration_ready"] is background
    if background:
        assert record["workspace_migration"]["pending_conversations"] == 1
    assert machine.rows["data-app"]["State"]["Running"]
    assert machine.rows["data-app"]["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
    assert ["systemctl", "start", "agnes-state-applier.timer"] not in machine.calls
    assert host.digest(host.UPGRADE_PATH) == host.digest(machine.app / "agnes-auto-upgrade.sh")
    assert (machine.app / ".env").stat().st_mode & 0o777 == 0o640
    del machine.rows["data-app"]
    machine.rows["redeployed-app"] = {
        "Id": "redeployed-app",
        "Name": "/agnes-dataapp-report",
        "Config": {"Image": "report:v2", "Labels": {}},
        "State": {"Running": False},
        "HostConfig": {"Memory": 448 * 1024**2, "RestartPolicy": {"Name": "unless-stopped"}},
    }
    machine.rows["native-sandbox"] = {
        "Id": "native-sandbox",
        "Name": "/agnes-chat-live",
        "Config": {"Image": TAG, "Labels": {}},
        "State": {"Running": True},
        "HostConfig": {"Memory": 128 * 1024**2, "RestartPolicy": {"Name": "no"}},
    }
    before_boot = len(machine.calls)
    host.boot(machine.app, docker_socket=machine.socket)
    assert not machine.rows["redeployed-app"]["State"]["Running"]
    assert machine.rows["native-sandbox"]["State"]["Running"]
    assert not any(call[:2] == ["docker", "start"] for call in machine.calls[before_boot:])
    machine.rows["native-sandbox"]["HostConfig"]["Memory"] += 1
    before_refusal = len(machine.calls)
    with pytest.raises(ValueError, match="exceed host RAM"):
        host.boot(machine.app, docker_socket=machine.socket)
    assert not any("up" in call for call in machine.calls[before_refusal:])


def test_acme_profile_topology_stays_identical_across_repeated_boots(machine):
    shutil.rmtree(machine.state / "certs")
    host.apply(plan_for(machine), verify_stopped=lambda: None)
    before = (machine.app / ".env").read_bytes()
    for _ in range(2):
        host.boot(machine.app, docker_socket=machine.socket)
        assert (machine.app / ".env").read_bytes() == before
        assert host.read_record(machine.app)["profiles"] == ["apps"]
        assert "caddy" in host.read_record(machine.app)["selected_services"]
    assert machine.rows["caddy"]["State"]["Running"]


@pytest.mark.parametrize("selected_profile", [None, "selected"])
def test_captured_service_does_not_enable_other_profile_members(machine, selected_profile):
    compose_path = machine.app / "docker-compose.yml"
    document = yaml.safe_load(compose_path.read_text())
    document["services"]["app"]["profiles"] = ["selected", "unrelated"]
    document["services"]["other-workload"] = {"image": "other", "profiles": ["unrelated"]}
    compose_path.write_text(yaml.safe_dump(document))
    if selected_profile:
        with (machine.app / ".env").open("a") as stream:
            stream.write("COMPOSE_PROFILES=" + selected_profile + "\n")
    host.apply(plan_for(machine), verify_stopped=lambda: None)
    assert "other-workload" not in machine.rows
    assert machine.rows["app"]["State"]["Running"]
    for _ in range(2):
        host.boot(machine.app, docker_socket=machine.socket)
        assert "other-workload" not in machine.rows
        assert machine.rows["app"]["State"]["Running"]


def test_target_projection_charges_missing_dependencies_replicas_and_unrelated_containers(machine):
    plan = plan_for(machine)
    plan["target_services"]["apps-runner"]["depends_on"] = {"new-proxy": {"condition": "service_started"}}
    plan["target_services"]["new-proxy"] = {"deploy": {"replicas": 2, "resources": {"limits": {"memory": "128m"}}}}
    for name, row in machine.rows.items():
        row["Name"] = "/" + name
    projected = host.target_inventory(plan, list(machine.rows.values()))
    by_name = {row["Name"].lstrip("/"): row["HostConfig"]["Memory"] for row in projected}
    assert sum(cap for name, cap in by_name.items() if "new-proxy" in name) == 256 * 1024**2
    assert by_name["kai-agent"] == machine.rows["kai-agent"]["HostConfig"]["Memory"]
    assert by_name["agnes-planned-agnes-apps-runner-0"] == 64 * 1024**2
    with pytest.raises(ValueError, match="retired container"):
        host.target_inventory(plan, list(machine.rows.values()), retired_names=["app"])


def test_invalid_boot_configuration_refuses_before_transition_or_host_writes(machine):
    for invalid in ({"boot_hold_units": ["../invalid.service"]}, {"data_root": "/path with whitespace"}):
        plan = plan_for(machine)
        plan["record"].update(invalid)
        transition = []
        before_calls = list(machine.calls)
        with pytest.raises(ValueError):
            host.apply(
                plan,
                verify_stopped=lambda: None,
                before_transition=lambda transition=transition: transition.append("started"),
            )
        assert not transition
        assert machine.calls == before_calls
        assert not (machine.app / "runtime-control").exists()
        assert (machine.app / ".env").read_text() == machine.original_env
        assert all(row["HostConfig"]["RestartPolicy"]["Name"] == "always" for row in machine.rows.values())
