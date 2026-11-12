from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from capacity import memory_budget
from configure_runtime import validate_boot_hold_units, workspace_migration_mode
from migrate_workspaces import atomic_json, sha256
from rehearsal_gate import digest
from rehearsal_gate import validate as validate_rehearsal

ROOT = Path("/opt/agnes/native-rollouts")
PROJECT = "agnes"
DATA_ROOT = Path("/data")
STATE_ROOT = Path("/data/state")
LOCK_ROOT = Path("/var/lock")
RUNTIME_UID = 999
RUNTIME_GID = 999
SYSTEMCTL_UNIT_NOT_LOADED = 5
UNITS = (
    "cron.service",
    "agnes-state-applier.timer",
    "agnes-watchdog.timer",
    "agnes-db-backup.timer",
    "agnes-db-restore-full.timer",
    "agnes-db-backup-schedule.timer",
    "agnes-datadog-pg-role.timer",
)
WRITERS = {
    "app",
    "scheduler",
    "apps-runner",
    "dataapps-egress-proxy",
    "egress-proxy",
    "kai-agent",
    "caddy",
}
DATABASES = {"postgres", "kai-agent-pg"}
BOOT_HOLD = ("docker.service", "docker.socket")


def run(args, *, source=None, timeout=180, tolerated_returncodes=()):
    result = subprocess.run(
        check=False,
        args=args,
        input=source,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode and result.returncode not in tolerated_returncodes:
        raise ValueError("Operation failed; private command output withheld: " + args[0])
    return result.stdout


def containers():
    ids = run(["docker", "ps", "-aq"]).split()
    return json.loads(run(["docker", "inspect", *ids])) if ids else []


def service(row):
    return (row["Config"].get("Labels") or {}).get("com.docker.compose.service")


def application(rows):
    matches = [
        row
        for row in rows
        if service(row) == "app" and (row["Config"].get("Labels") or {}).get("com.docker.compose.project") == PROJECT
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one application container")
    return matches[0]


def temporary_limits(configuration, app):
    limits = app.get("HostConfig") or {}
    memory = configuration.get("maintenance_memory_bytes", limits.get("Memory"))
    cpus = configuration.get("maintenance_cpus", (limits.get("NanoCpus") or 0) / 1e9)
    if (
        type(memory) is not int
        or memory <= 0
        or isinstance(cpus, bool)
        or not isinstance(cpus, (int, float))
        or not cpus > 0
    ):
        raise ValueError("Maintenance helpers require explicit bounded memory and CPU limits")
    return memory, cpus


def temporary_budget(rows, info, configuration, app):
    memory, cpus = temporary_limits(configuration, app)
    inventory = {
        "memory": {"MemTotal": info["MemTotal"]},
        "cpu_count": info["NCPU"],
        "containers": [
            {"name": row["Name"], "memory_limit": row.get("HostConfig", {}).get("Memory", 0)}
            for row in rows
            if row["State"].get("Running") or row["State"].get("Paused") or row["State"].get("Restarting")
        ],
    }
    memory_budget(
        inventory,
        sandbox_count=1,
        sandbox_memory_bytes=memory,
        sandbox_cpus=cpus,
        reserve_memory_bytes=configuration["reserve_memory_bytes"],
        reserve_cpus=configuration["reserve_cpus"],
    )
    return ["--memory", str(memory), "--cpus", str(cpus)]


@contextmanager
def memory_admission_lock(configuration):
    path = Path(configuration.get("state_root", str(DATA_ROOT / "state"))) / "host-memory-admission.lock"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    else:
        os.fchown(fd, RUNTIME_UID, RUNTIME_GID)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Shared memory admission lock must be a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextmanager
def temporary_admission(configuration, app):
    with memory_admission_lock(configuration):
        info = json.loads(run(["docker", "info", "--format", "{{json .}}"]))
        yield temporary_budget(containers(), info, configuration, app)


def live_switch_budget(rows, info, configuration):
    validate_retired_containers(rows, configuration.get("retired_container_names", []))
    if info["MemTotal"] != configuration["host_memory_bytes"] or info["NCPU"] != configuration["host_cpus"]:
        raise ValueError("The current host differs from the rehearsed resources")
    inventory = {
        "memory": {"MemTotal": info["MemTotal"]},
        "cpu_count": info["NCPU"],
        "containers": [
            {
                "name": row["Name"].lstrip("/"),
                "memory_limit": row.get("HostConfig", {}).get("Memory", 0),
                "status": row["State"].get("Status"),
                "restart_policy": (row.get("HostConfig", {}).get("RestartPolicy") or {}).get("Name"),
            }
            for row in rows
        ],
    }
    return memory_budget(
        inventory,
        sandbox_count=configuration["sandbox_count"],
        sandbox_memory_bytes=configuration["sandbox_memory_bytes"],
        sandbox_cpus=configuration["sandbox_cpus"],
        reserve_memory_bytes=configuration["reserve_memory_bytes"],
        reserve_cpus=configuration["reserve_cpus"],
        retired_container_names=configuration.get("retired_container_names", []),
    )


def evidence_topology(capacity):
    rows = capacity["host_inventory"]["containers"]
    transient = {"status", "running", "paused", "restarting", "health"}
    result = {row["name"]: {key: value for key, value in row.items() if key not in transient} for row in rows}
    if len(result) != len(rows):
        raise ValueError("Host evidence contains ambiguous container names")
    return result


def refresh_preflight(state, configuration, report, capacity, rows, info, configuration_sha256, rehearsal_sha256):
    if (
        configuration["mode"] != "native"
        or not state.get("application")
        or not state.get("stopped")
        or not state.get("preflight")
    ):
        raise ValueError("Evidence refresh requires an existing stopped native capture")
    if any(state.get(key) for key in ("resumed", "switched", "transition_started")):
        raise ValueError("A closed or transitioning capture cannot refresh evidence")
    if state["configuration_sha256"] != configuration_sha256:
        raise ValueError("Evidence refresh cannot change the immutable configuration")
    validate_rehearsal(configuration, report, capacity)
    if evidence_topology(state["preflight"]) != evidence_topology(capacity):
        raise ValueError("Evidence refresh cannot change the captured host topology or allocations")
    observed = {row["Name"].lstrip("/"): row for row in rows}
    if len(observed) != len(rows) or set(observed) != set(evidence_topology(capacity)):
        raise ValueError("Fresh host evidence does not match the current container topology")
    for name, evidence in evidence_topology(capacity).items():
        current = observed[name]
        if evidence["memory_limit"] != current.get("HostConfig", {}).get("Memory", 0):
            raise ValueError("Fresh host evidence does not match current container allocations")
        checks = {
            "image": current["Config"]["Image"],
            "image_id": current.get("Image"),
            "cpu_limit": current.get("HostConfig", {}).get("NanoCpus"),
            "restart_policy": (current.get("HostConfig", {}).get("RestartPolicy") or {}).get("Name"),
            "id": current["Id"],
            "container_id": current["Id"],
        }
        if any(key in evidence and evidence[key] != value for key, value in checks.items()):
            raise ValueError("Fresh host evidence does not match current container identity or configuration")
    live_switch_budget(rows, info, configuration)
    history = [
        *state.get("preflight_refreshes", []),
        {
            "previous_preflight_sha256": digest(state["preflight"]),
            "previous_rehearsal_sha256": state["rehearsal_sha256"],
            "replacement_preflight_sha256": digest(capacity),
            "replacement_rehearsal_sha256": rehearsal_sha256,
            "collected_at": capacity["collected_at"],
        },
    ]
    return {**state, "preflight": capacity, "rehearsal_sha256": rehearsal_sha256, "preflight_refreshes": history}


def migration_environment(app):
    values = dict(value.split("=", 1) for value in app["Config"]["Env"] if "=" in value)
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in values):
        raise ValueError("Invalid captured application environment name")
    values["PYTHONPATH"] = "/app"
    if any(any(character in value for character in "\r\n\x00") for value in values.values()):
        raise ValueError("Captured application environment values cannot contain line breaks or null bytes")
    return ["--env-file", "/dev/stdin"], "".join(name + "=" + values[name] + "\n" for name in sorted(values))


def app_command(app, image, tool, args, directory, configuration):
    env_flags, environment_input = migration_environment(app)
    databases = [
        row
        for row in containers()
        if service(row) == "postgres"
        and (row["Config"].get("Labels") or {}).get("com.docker.compose.project") == PROJECT
    ]
    if len(databases) != 1:
        raise ValueError("Expected exactly one application database")
    networks = sorted(set(app["NetworkSettings"]["Networks"]) & set(databases[0]["NetworkSettings"]["Networks"]))
    if len(networks) != 1:
        raise ValueError("Expected one shared application database network")
    mounts = []
    for mount in app["Mounts"]:
        if mount["Type"] != "bind":
            raise ValueError("Migration requires the observed host bind-mount layout")
        mounts += [
            "--mount",
            "type=bind,src=" + mount["Source"] + ",dst=" + mount["Destination"] + ("" if mount["RW"] else ",readonly"),
        ]
    work = directory / "work"
    work.mkdir(mode=0o700, exist_ok=True)
    os.chown(work, RUNTIME_UID, RUNTIME_GID)
    exports = directory / "exports"
    export_mount = []
    if exports.exists():
        for path in [exports, *exports.rglob("*")]:
            if path.is_symlink():
                raise ValueError("Export directory contains a symbolic link")
            os.chown(path, RUNTIME_UID, RUNTIME_GID)
        export_mount = [
            "--mount",
            "type=bind,src=" + str(exports) + ",dst=/migration/exports,readonly",
        ]
    with temporary_admission(configuration, app) as options:
        return run(
            [
                "docker",
                "run",
                "--rm",
                *options,
                "--network",
                networks[0],
                *env_flags,
                *mounts,
                "--mount",
                "type=bind,src=" + str(Path(__file__).resolve().parent) + ",dst=/tools,readonly",
                "--mount",
                "type=bind,src=" + str(work) + ",dst=/migration/state",
                *export_mount,
                "--entrypoint",
                "python",
                image,
                "/tools/" + tool,
                *args,
            ],
            timeout=1800,
            source=environment_input,
        )


def trusted_path(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Operator-controlled paths must be absolute")
    for item in [*reversed(path.parents), path]:
        observed = item.lstat()
        if item.is_symlink() or observed.st_uid != 0 or observed.st_mode & 0o022:
            raise ValueError(
                "Operator-controlled paths and all ancestors must be root-owned and not writable by others"
            )


def validate_workspace_cutover(state, configuration):
    mode = workspace_migration_mode(configuration)
    if configuration["mode"] == "kai":
        return {"migration_verified": True, "background_migration_ready": False}
    if state.get("runtime_settings_verified") is not True:
        raise ValueError("Verified runtime settings are required")
    if mode == "offline":
        if state.get("migration", {}).get("verified_complete") is not True:
            raise ValueError("Complete workspace migration is required")
        return {"migration_verified": True, "background_migration_ready": False}
    pending = state.get("background_migration")
    if (
        not isinstance(pending, dict)
        or state.get("original_provider") != "kai-agent"
        or not isinstance(state.get("configuration_sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", state["configuration_sha256"])
        or pending.get("configuration_sha256") != state["configuration_sha256"]
    ):
        raise ValueError("Background migration requires a capture-bound source inventory from Kai")
    inventory = pending.get("inventory")
    if (
        not isinstance(inventory, list)
        or any(
            not isinstance(row, dict)
            or any(not isinstance(row.get(key), str) or not row[key] for key in ("chat_id", "engine_chat_id"))
            or not isinstance(row.get("history_sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", row["history_sha256"])
            for row in inventory
        )
        or len({row["chat_id"] for row in inventory}) != len(inventory)
        or pending.get("inventory_sha256") != digest(inventory)
    ):
        raise ValueError("The captured background migration inventory is missing or changed")
    return {
        "migration_verified": False,
        "background_migration_ready": True,
        "pending_conversations": len(inventory),
    }


def capture_scope(rows, configuration):
    if configuration.get("dedicated_host") is not True:
        raise ValueError("Maintenance requires an explicit dedicated_host acknowledgement")
    project = configuration.get("compose_project", "agnes")
    names = configuration.get("owned_container_names", [])
    if (
        not isinstance(names, list)
        or any(not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) for name in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("owned_container_names must contain unique exact Docker names")
    declared = set(names)
    seen = {}
    stop_ids = []
    pause_ids = []
    bound = {}
    for row in rows:
        name = row["Name"].lstrip("/")
        labels = row["Config"].get("Labels") or {}
        owner = labels.get("com.docker.compose.project")
        active = row["State"].get("Running") or row["State"].get("Paused") or row["State"].get("Restarting")
        if owner and owner != project and active:
            raise ValueError("Another active Compose project prevents host-wide maintenance")
        if owner == project:
            if active and service(row) not in WRITERS | DATABASES:
                raise ValueError("Unrecognized running Compose service")
            bound[row["Id"]] = row["Name"]
            if active and service(row) in WRITERS:
                stop_ids.append(row["Id"])
            continue
        if name in declared:
            if owner:
                raise ValueError("A declared container belongs to another Compose project")
            seen[name] = row["Id"]
            bound[row["Id"]] = row["Name"]
            if active:
                if row["Config"]["Image"].startswith("agnes-chat-sandbox:"):
                    pause_ids.append(row["Id"])
                else:
                    stop_ids.append(row["Id"])
        elif active and (name.startswith("agnes-dataapp-") or row["Config"]["Image"].startswith("agnes-chat-sandbox:")):
            raise ValueError("An active runtime container is not explicitly declared as owned")
    if set(seen) != declared:
        raise ValueError("Every declared owned container must exist at capture")
    return {
        "dedicated_host": True,
        "compose_project": project,
        "owned_container_names": names,
        "owned_container_ids": seen,
        "container_names": bound,
        "stop_ids": stop_ids,
        "pause_ids": pause_ids,
    }


def validate_scope(rows, state):
    original = state["scope"]
    observed = capture_scope(rows, original)
    if observed["owned_container_ids"] != original["owned_container_ids"]:
        raise ValueError("An owned container identity changed after capture")
    by_id = {row["Id"]: row for row in rows}
    if any(
        identity not in by_id or by_id[identity]["Name"] != name
        for identity, name in original["container_names"].items()
    ):
        raise ValueError("Captured container identities or names changed")
    return observed


def validate_retired_containers(rows, names):
    if not isinstance(names, list) or len(set(names)) != len(names):
        raise ValueError("Retired containers must have unique exact names")
    for name in names:
        matches = [row for row in rows if row["Name"] == "/" + name]
        if len(matches) != 1:
            raise ValueError("A retired container is missing or ambiguous")
        row = matches[0]
        state = row["State"]
        policy = (row.get("HostConfig") or {}).get("RestartPolicy") or {}
        if (
            state.get("Status") not in {"exited", "dead", "created"}
            or any(state.get(flag) for flag in ("Running", "Paused", "Restarting"))
            or policy.get("Name") != "no"
        ):
            raise ValueError("Retired containers must still be stopped with restart disabled at switch time")


def provider_pin(app):
    values = dict(value.split("=", 1) for value in app["Config"].get("Env", []) if "=" in value)
    value = values.get("AGNES_CHAT_PROVIDER", "").strip()
    return value if value in {"docker", "kai-agent"} else None


def validate_resume(state, *, pending_transition=False):
    if state.get("switched") or state.get("transition_started") or pending_transition:
        raise ValueError("A runtime transition requires operator recovery, not original-runtime resume")
    if not state.get("stopped") or state.get("resumed"):
        raise ValueError("Only a stopped original-runtime capture can resume")
    original = state.get("original_provider")
    if original is None or provider_pin(state["application"]) != original:
        raise ValueError("An unpinned original provider requires explicit operator recovery")


def assert_stopped(state):
    if Path("/proc/sys/kernel/random/boot_id").read_text().strip() != state["original_boot"]:
        raise ValueError(
            "The host rebooted during maintenance; keep the boot hold and recover the original runtime explicitly"
        )
    for unit in state.get("boot_hold_units", BOOT_HOLD):
        if run(["systemctl", "show", "--property=LoadState", "--value", unit]).strip() != "masked":
            raise ValueError("The maintenance boot hold was removed")
    for unit in state["active_units"]:
        if run(["systemctl", "show", "--property=ActiveState", "--value", unit]).strip() == "active":
            raise ValueError("A scheduled writer was restarted during maintenance")
    captured_rows = containers()
    scoped = validate_scope(captured_rows, state)
    rows = {row["Id"]: row for row in captured_rows}
    for identity in state["stopped_containers"]:
        if identity not in rows or rows[identity]["State"]["Running"]:
            raise ValueError("Writers changed or restarted during maintenance")
        expected = state.get("stopped_states", {}).get(identity)
        actual = {key: rows[identity]["State"].get(key) for key in ("StartedAt", "FinishedAt")}
        if expected is not None and actual != expected:
            raise ValueError("A writer restarted after the maintenance capture")
    if scoped["stop_ids"]:
        raise ValueError("An owned writer is still running")
    for identity in scoped["pause_ids"]:
        if not rows[identity]["State"].get("Paused"):
            raise ValueError("An owned native sandbox is still writing")


def stop(directory, state, configuration):
    if state.get("stopped"):
        assert_stopped(state)
        return
    rows = containers()
    scope = capture_scope(rows, configuration)
    app = application(rows)
    if "application" not in state:
        active = [
            unit
            for unit in UNITS
            if subprocess.run(check=False, args=["systemctl", "is-active", "--quiet", unit]).returncode == 0
        ]
        if any(
            run(["systemctl", "show", "--property=LoadState", "--value", unit]).strip() == "masked"
            for unit in BOOT_HOLD
        ):
            raise ValueError("A pre-existing boot hold requires operator resolution")
        state.update(
            application=app,
            active_units=active,
            scope=scope,
            original_provider=provider_pin(app),
            boot_hold_units=list(BOOT_HOLD),
            stopped_containers=scope["stop_ids"],
            original_boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        )
        atomic_json(directory / "state.json", state)
    validate_scope(rows, state)
    run(["systemctl", "mask", *state["boot_hold_units"]])
    for unit in state["active_units"]:
        run(["systemctl", "stop", unit])
    run(
        ["systemctl", "stop", "agnes-db-restore-full.service"],
        tolerated_returncodes=(SYSTEMCTL_UNIT_NOT_LOADED,),
    )
    pending = STATE_ROOT / "db-jobs"
    if pending.exists():
        for path in pending.glob("*.json"):
            job = json.loads(path.read_text())
            if job.get("status") in {"pending", "running"}:
                raise ValueError("State-applier jobs require operator resolution")
    ordered = sorted(
        state["stopped_containers"],
        key=lambda cid: (
            service(next(row for row in rows if row["Id"] == cid)) != "caddy",
            service(next(row for row in rows if row["Id"] == cid)) == "kai-agent",
        ),
    )
    for identity in ordered:
        run(["docker", "stop", "--time", "120", identity], timeout=150)
    current = containers()
    scoped = validate_scope(current, state)
    for row in current:
        if row["Id"] in scoped["pause_ids"] and not row["State"].get("Paused"):
            state.setdefault("paused_sandboxes", []).append(row["Id"])
            atomic_json(directory / "state.json", state)
            run(["docker", "pause", row["Id"]])
    state["paused_sandboxes"] = state.get("paused_sandboxes", [])
    state["stopped_states"] = {
        row["Id"]: {key: row["State"].get(key) for key in ("StartedAt", "FinishedAt")}
        for row in containers()
        if row["Id"] in state["stopped_containers"]
    }
    state["stopped"] = True
    atomic_json(directory / "state.json", state)
    assert_stopped(state)


def backup_database(row, directory, configuration, app):
    name = service(row)
    path = directory / (name + ".dump")
    env = dict(item.split("=", 1) for item in row["Config"]["Env"] if "=" in item)
    user, database = env["POSTGRES_USER"], env["POSTGRES_DB"]
    with path.open("wb") as output:
        result = subprocess.run(
            check=False,
            args=[
                "docker",
                "exec",
                row["Id"],
                "pg_dump",
                "-U",
                user,
                "-d",
                database,
                "-Fc",
            ],
            stdout=output,
            stderr=subprocess.DEVNULL,
            timeout=600,
        )
        if result.returncode:
            raise ValueError("Database backup failed")
        output.flush()
        os.fsync(output.fileno())
    path.chmod(0o600)
    restore = "agnes-restore-" + name + "-" + directory.name
    existing = [item for item in containers() if item["Name"].lstrip("/") == restore]
    for item in existing:
        labels = item["Config"].get("Labels") or {}
        if (
            labels.get("agnes.native-rollout.capture") != directory.name
            or labels.get("agnes.native-rollout.purpose") != "backup-verification"
        ):
            raise ValueError("An unrelated container occupies the restore verification name")
        run(["docker", "rm", "-f", item["Id"]])
    volume = restore + "-data"
    with temporary_admission(configuration, app) as options:
        if volume in run(["docker", "volume", "ls", "-q"]).split():
            raise ValueError("A retained restore verification volume requires operator recovery")
        run(["docker", "volume", "create", "--label", "agnes.native-rollout.capture=" + directory.name, volume])
        try:
            run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--label",
                    "agnes.native-rollout.capture=" + directory.name,
                    "--label",
                    "agnes.native-rollout.purpose=backup-verification",
                    "--name",
                    restore,
                    "--network",
                    "none",
                    *options,
                    "--mount",
                    "type=volume,src=" + volume + ",dst=/var/lib/postgresql/data",
                    "-e",
                    "POSTGRES_HOST_AUTH_METHOD=trust",
                    "-e",
                    "POSTGRES_USER=" + user,
                    "-e",
                    "POSTGRES_DB=" + database,
                    row["Image"],
                ]
            )
            deadline = time.monotonic() + 60
            while subprocess.run(
                check=False,
                args=["docker", "exec", restore, "pg_isready", "-h", "127.0.0.1", "-U", user, "-d", database],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode:
                if time.monotonic() > deadline:
                    raise ValueError("Backup restore database did not become ready")
                time.sleep(1)
            diagnostic = directory / (name + ".restore.log")
            with diagnostic.open("wb") as errors, path.open("rb") as source:
                diagnostic.chmod(0o600)
                result = subprocess.run(
                    check=False,
                    args=[
                        "docker",
                        "exec",
                        "-i",
                        restore,
                        "pg_restore",
                        "--exit-on-error",
                        "--no-owner",
                        "--no-privileges",
                        "-h",
                        "127.0.0.1",
                        "-U",
                        user,
                        "-d",
                        database,
                    ],
                    stdin=source,
                    stdout=subprocess.DEVNULL,
                    stderr=errors,
                    timeout=600,
                )
            if result.returncode:
                raise ValueError("Database restore verification failed; private diagnostic: " + diagnostic.name)
            count = run(
                [
                    "docker",
                    "exec",
                    restore,
                    "psql",
                    "-U",
                    user,
                    "-d",
                    database,
                    "-Atc",
                    "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'",
                ]
            ).strip()
            if not count.isdigit() or int(count) == 0:
                raise ValueError("Restored database has no application tables")
        finally:
            run(["docker", "rm", "-f", restore])
            run(["docker", "volume", "rm", volume])
    return {"file": path.name, "sha256": sha256(path), "restore_verified": True}


def runtime_arguments(config):
    return [
        "--provider",
        "docker" if config["mode"] == "native" else "kai-agent",
        "--sandbox-tag",
        config["sandbox_tag"],
        "--count",
        str(config["sandbox_count"]),
        "--memory",
        str(config["sandbox_memory_bytes"]),
        "--cpus",
        str(config["sandbox_cpus"]),
        "--reserve-memory-bytes",
        str(config["reserve_memory_bytes"]),
        "--egress-mode",
        config.get("sandbox_egress_mode", "none"),
    ]


def main():
    global ROOT, PROJECT, DATA_ROOT, STATE_ROOT, LOCK_ROOT, RUNTIME_UID, RUNTIME_GID, UNITS, BOOT_HOLD
    parser = argparse.ArgumentParser(
        description="Prepare a stopped instance for an operator-approved pinned runtime migration"
    )
    parser.add_argument(
        "action",
        choices=[
            "inventory",
            "prepare",
            "import",
            "proof",
            "switch",
            "resume",
            "preflight",
            "record-preflight",
            "refresh-preflight",
        ],
    )
    parser.add_argument("--capture-id", required=True)
    parser.add_argument("--configuration", type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid():
        raise ValueError("Maintenance requires root")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", args.capture_id):
        raise ValueError("Invalid capture identity")
    trusted_path(args.configuration)
    config = json.loads(args.configuration.read_text())
    migration_mode = workspace_migration_mode(config)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", config.get("instance", "")):
        raise ValueError("Expected an explicit instance identity")
    if socket.gethostname().split(".")[0] != config.get("hostname", config["instance"]):
        raise ValueError("Maintenance descriptor does not match this host")
    if not re.fullmatch(r"[^\s]+@sha256:[a-f0-9]{64}", config.get("application_image", "")):
        raise ValueError("Expected a digest-pinned application image")
    ROOT = Path(config.get("capture_root", "/opt/agnes/native-rollouts"))
    DATA_ROOT = Path(config.get("data_root", "/data"))
    STATE_ROOT = Path(config.get("state_root", str(DATA_ROOT / "state")))
    LOCK_ROOT = Path(config.get("lock_root", "/var/lock"))
    PROJECT = config.get("compose_project", "agnes")
    RUNTIME_UID = int(config.get("runtime_uid", 999))
    RUNTIME_GID = int(config.get("runtime_gid", 999))
    if RUNTIME_UID < 0 or RUNTIME_GID < 0:
        raise ValueError("Runtime user and group IDs must be nonnegative")
    validate_boot_hold_units(config.get("scheduled_units", UNITS))
    validate_boot_hold_units(config.get("boot_hold_units", []))
    UNITS = tuple(config.get("scheduled_units", UNITS))
    BOOT_HOLD = tuple(dict.fromkeys((*BOOT_HOLD, *config.get("boot_hold_units", []))))
    if not all(path.is_absolute() for path in (ROOT, DATA_ROOT, STATE_ROOT, LOCK_ROOT)):
        raise ValueError("Maintenance paths must be absolute")
    trusted_path(ROOT.parent)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    trusted_path(ROOT)
    if ROOT.is_symlink() or ROOT.stat().st_uid != 0:
        raise ValueError("The maintenance root must be owned by root and cannot be a symbolic link")
    directory = ROOT / args.capture_id
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != 0:
        raise ValueError("The maintenance capture must be owned by root and cannot be a symbolic link")
    directory.chmod(0o700)
    identity = sha256(args.configuration)
    state_path = directory / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"configuration_sha256": identity}
    if state["configuration_sha256"] != identity:
        raise ValueError("A maintenance capture is bound to its original configuration")
    with ExitStack() as stack:
        for name in (
            LOCK_ROOT / "agnes-native-rollout.lock",
            LOCK_ROOT / "agnes-auto-upgrade.lock",
            STATE_ROOT / "db-state-applier.lock",
        ):
            lock = stack.enter_context(open(name, "a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report_path = args.configuration.with_name("rehearsal.json")
        trusted_path(report_path)
        report = json.loads(report_path.read_text())
        if args.action == "preflight":
            valid = config["mode"] != "native"
            if not valid and state.get("preflight") and state.get("rehearsal_sha256") == sha256(report_path):
                try:
                    validate_rehearsal(config, report, state["preflight"])
                    if any(state.get(key) for key in ("resumed", "switched", "transition_started")):
                        raise ValueError("The capture cannot authorize another transition")
                    if state.get("application"):
                        assert_stopped(state)
                    valid = True
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            print(json.dumps({"preflight_valid": valid}))
            return
        if args.action == "record-preflight":
            capacity = json.load(sys.stdin)
            validate_rehearsal(config, report, capacity)
            if state.get("application"):
                raise ValueError("Started maintenance cannot replace its preflight evidence")
            state.update(preflight=capacity, rehearsal_sha256=sha256(report_path))
            atomic_json(state_path, state)
            print(json.dumps({"preflight_recorded": True}))
            return
        if args.action == "refresh-preflight":
            capacity = json.load(sys.stdin)
            with memory_admission_lock(config):
                assert_stopped(state)
                rows = containers()
                info = json.loads(run(["docker", "info", "--format", "{{json .}}"]))
                updated = refresh_preflight(state, config, report, capacity, rows, info, identity, sha256(report_path))
                assert_stopped(state)
                atomic_json(state_path, updated)
            print(json.dumps({"preflight_refreshed": True, "refresh_count": len(updated["preflight_refreshes"])}))
            return
        if args.action == "inventory":
            app = application(containers())
            result = app_command(
                app,
                config["application_image"],
                "migrate_workspaces.py",
                ["--instance", config["instance"], "--capture-id", args.capture_id, "--inventory"],
                directory,
                config,
            )
            atomic_json(directory / "inventory.json", json.loads(result))
            print(json.dumps({"inventory_saved": True}))
            return
        if args.action == "resume":
            if (
                not state.get("application")
                or Path("/proc/sys/kernel/random/boot_id").read_text().strip() != state["original_boot"]
            ):
                raise ValueError("Resume is only for the original, unreplaced VM")
            control = Path(config.get("application_root", "/opt/agnes")) / "runtime-control"
            state_root = Path(config.get("state_root", str(DATA_ROOT / "state")))
            validate_resume(
                state,
                pending_transition=any(
                    (root / "chat-runtime-host.pending.json").exists() for root in (control, state_root)
                ),
            )
            assert_stopped(state)
            run(["systemctl", "unmask", *state["boot_hold_units"]])
            for identity in reversed(state["stopped_containers"]):
                run(["docker", "start", identity])
            for identity in state.get("paused_sandboxes", []):
                run(["docker", "unpause", identity])
            for unit in state["active_units"]:
                run(["systemctl", "start", unit])
            state["stopped"] = False
            state["resumed"] = True
            atomic_json(state_path, state)
            print(json.dumps({"resumed_original_runtime": True}))
            return
        if state.get("resumed"):
            raise ValueError("A resumed capture is closed; create a fresh capture")
        if args.action in {"prepare", "import", "proof", "switch"} and config["mode"] == "native":
            if not state.get("preflight") or state.get("rehearsal_sha256") != sha256(report_path):
                raise ValueError("Native maintenance requires capture-bound rehearsal and demand evidence")
            validate_rehearsal(config, report, state["preflight"])
        if args.action == "prepare":
            capture_scope(containers(), config)
            run(["docker", "pull", config["application_image"]], timeout=1200)
            metadata = json.loads(run(["docker", "image", "inspect", config["application_image"]]))[0]
            if (metadata["Config"].get("Labels") or {}).get("agnes.native-runtime.bundle") != "1":
                raise ValueError("Application does not contain the verified sandbox bundle")
            probe = run(["docker", "create", config["application_image"], "true"]).strip()
            try:
                helper = directory / "bundle-loader.py"
                run(
                    [
                        "docker",
                        "cp",
                        probe + ":/opt/agnes-host/scripts/ops/agnes-native-runtime-bundle.py",
                        str(helper),
                    ]
                )
                run(["python3", str(helper), config["application_image"]], timeout=900)
            finally:
                run(["docker", "rm", probe])
            if config["mode"] == "native":
                app_command(
                    application(containers()),
                    config["application_image"],
                    "configure_runtime.py",
                    runtime_arguments(config) + ["--verify"],
                    directory,
                    config,
                )
            stop(directory, state, config)
            if not state.get("backups"):
                state["backups"] = [
                    backup_database(row, directory, config, state["application"])
                    for row in containers()
                    if service(row) in DATABASES
                    and row["State"]["Running"]
                    and (row["Config"].get("Labels") or {}).get("com.docker.compose.project") == PROJECT
                ]
                if not state["backups"]:
                    raise ValueError("No database backups were produced")
                atomic_json(state_path, state)
            if migration_mode == "background":
                inventory = json.loads(
                    app_command(
                        state["application"],
                        config["application_image"],
                        "migrate_workspaces.py",
                        ["--instance", config["instance"], "--capture-id", args.capture_id, "--inventory"],
                        directory,
                        config,
                    )
                )
                pending = {
                    "configuration_sha256": state["configuration_sha256"],
                    "inventory": inventory,
                    "inventory_sha256": digest(inventory),
                }
                if state.get("background_migration") not in (None, pending):
                    raise ValueError("Background migration inventory changed after capture")
                state["background_migration"] = pending
                state["runtime_settings_verified"] = True
                validate_workspace_cutover(state, config)
                atomic_json(state_path, state)
            print(
                json.dumps(
                    {
                        "writers_stopped": True,
                        "database_restore_verified": True,
                        "requires_data_snapshot": True,
                    }
                )
            )
            return
        assert_stopped(state)
        if args.action == "import":
            if migration_mode == "background":
                raise ValueError("Use prepare_chat_runtime.py --background after switching the instance")
            if config["mode"] != "native":
                raise ValueError("Workspace import is only for a native cutover")
            result = app_command(
                state["application"],
                config["application_image"],
                "migrate_workspaces.py",
                [
                    "--instance",
                    config["instance"],
                    "--capture-id",
                    args.capture_id,
                    "--exports",
                    "/migration/exports",
                    "--journal",
                    "/migration/state/migration.json",
                    "--writers-stopped",
                ],
                directory,
                config,
            )
            state["migration"] = json.loads(result)
            settings = json.loads(
                app_command(
                    state["application"],
                    config["application_image"],
                    "configure_runtime.py",
                    runtime_arguments(config) + ["--verify"],
                    directory,
                    config,
                )
            )
            state["runtime_settings_verified"] = settings["runtime_settings_verified"]
            atomic_json(state_path, state)
            print(json.dumps(state["migration"]))
            return
        if config["mode"] == "native":
            app_command(
                state["application"],
                config["application_image"],
                "configure_runtime.py",
                runtime_arguments(config) + ["--verify"],
                directory,
                config,
            )
        if not state.get("backups") or not all(
            item["restore_verified"] and sha256(directory / item["file"]) == item["sha256"] for item in state["backups"]
        ):
            raise ValueError("Verified backups are required")
        migration_status = validate_workspace_cutover(state, config)
        if args.action == "switch":
            helper_root = Path(config.get("application_root", "/opt/agnes"))
            helper = helper_root / "scripts/ops/agnes-chat-runtime-reconcile.py"
            if not helper_root.is_absolute() or helper.is_symlink():
                raise ValueError("Expected an installed root-owned reconciliation helper")
            if helper.stat().st_uid != 0 or helper.stat().st_mode & 0o022:
                raise ValueError("Reconciliation helper must be root-owned and not writable by other users")
            spec = importlib.util.spec_from_file_location("agnes_runtime_reconcile", helper)
            if spec is None or spec.loader is None:
                raise ValueError("Cannot load installed runtime reconciliation helper")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            def before_transition():
                state["transition_started"] = True
                atomic_json(state_path, state)

            module.reconcile(maintenance_state=state, configuration=config, before_transition=before_transition)
            state["switched"] = True
            atomic_json(state_path, state)
            print(json.dumps({"runtime_switched": True, "configuration_sha256": state["configuration_sha256"]}))
            return
        print(
            json.dumps(
                {
                    "writers_stopped": True,
                    "configuration_sha256": state["configuration_sha256"],
                    "database_restore_verified": True,
                    **migration_status,
                }
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "reason": str(exc)
                    if isinstance(exc, ValueError)
                    else "Inspect the retained private maintenance state",
                }
            )
        )
        raise SystemExit(1) from None
