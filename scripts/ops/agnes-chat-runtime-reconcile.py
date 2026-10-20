from __future__ import annotations

import argparse
import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

import yaml

OVERLAY = "docker-compose.chat-runtime.yml"
RECORD = "chat-runtime-host.json"
PENDING = "chat-runtime-host.pending.json"
KAI_OVERLAY = "docker-compose.kai-agent.yml"
KAI_SERVICES = {"kai-agent", "kai-agent-pg", "kai-agent-migrate"}
ROOT_UID = 0
SYSTEMD_ROOT = Path("/etc/systemd/system")
UPGRADE_PATH = Path("/usr/local/bin/agnes-auto-upgrade.sh")
METADATA_POLICY = "metadata-firewall.json"


def command(args, *, directory, environment=None, timeout=300, input_text=None):
    result = subprocess.run(
        args,
        cwd=directory,
        env=environment,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise ValueError("Host runtime command failed: " + " ".join(args[:2]))
    return result.stdout


def trusted(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Host control paths must be absolute")
    for item in [*reversed(path.parents), path]:
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != ROOT_UID or info.st_mode & 0o022:
            raise ValueError("Host control files and ancestors must be root-owned and not group/world-writable")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_env(path):
    trusted(path.parent)
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or info.st_uid not in {ROOT_UID, 999} or info.st_mode & 0o022:
        raise ValueError("Legacy environment file must belong to root or the instance runtime uid")
    return info


def atomic(path, content, mode=0o600, *, adopt_env=False):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    trusted(path.parent)
    previous = None
    if path.exists() or path.is_symlink():
        if adopt_env:
            previous = legacy_env(path)
        else:
            trusted(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".chat-runtime-")
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), mode)
            if previous is not None:
                os.fchown(stream.fileno(), ROOT_UID, previous.st_gid)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_record(app_dir, *, verify_files=True):
    path = app_dir / "runtime-control" / RECORD
    if not path.exists() and not path.is_symlink():
        return None
    trusted(path)
    record = json.loads(path.read_text())
    if record.get("schema") != 1 or record.get("provider") not in {"docker", "kai-agent"}:
        raise ValueError("Invalid runtime reconciliation record")
    if not re.fullmatch(r"[^\s]+@sha256:[0-9a-f]{64}", record.get("application_image", "")):
        raise ValueError("Completed runtime requires an immutable application image digest")
    for filename, checksum in (record["host_files"] if verify_files else {}).items():
        path = app_dir / filename
        if Path(filename).is_absolute() or ".." in Path(filename).parts:
            raise ValueError("Invalid managed host file")
        trusted(path)
        if digest(path) != checksum:
            raise ValueError("Managed host release files changed; explicit maintenance is required")
    return record


def dotenv(path):
    result = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator and re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and key not in result:
            result[key] = value.strip().strip("\"'")
    return result


def update_env(text, values):
    lines = []
    remaining = dict(values)
    for line in text.splitlines():
        key = line.partition("=")[0]
        if key in values:
            if key in remaining:
                lines.append(key + "=" + remaining.pop(key))
        else:
            lines.append(line)
    return "\n".join([*lines, *(key + "=" + value for key, value in remaining.items())]) + "\n"


def desired(state_dir):
    document = yaml.safe_load((state_dir / "instance.yaml").read_text())
    chat = document.get("chat") if isinstance(document, dict) else None
    if not isinstance(chat, dict) or chat.get("provider") not in {"docker", "kai-agent"}:
        raise ValueError("Set chat.provider explicitly through the admin configuration API first")
    selected = {key: value for key, value in chat.items() if key == "provider" or key.startswith("docker_")}
    fingerprint = hashlib.sha256(json.dumps(selected, sort_keys=True).encode()).hexdigest()
    return chat, fingerprint


def compose_files(app_dir, env, record, provider):
    candidate = env.get("COMPOSE_FILE") or "docker-compose.yml:docker-compose.prod.yml:docker-compose.host-mount.yml"
    files = [name for name in candidate.split(":") if name and name != OVERLAY]
    if provider == "docker":
        files = [name for name in files if name != KAI_OVERLAY]
    elif record and record.get("kai_overlay") and KAI_OVERLAY not in files:
        files.append(KAI_OVERLAY)
    if provider == "kai-agent" and KAI_OVERLAY not in files:
        raise ValueError("No preserved Kai topology is available for rollback")
    for name in files:
        if Path(name).is_absolute() or ".." in Path(name).parts or not (app_dir / name).is_file():
            raise ValueError("A required Compose file is missing or outside the application directory")
        trusted(app_dir / name)
    return list(dict.fromkeys(files))


def compose_args(app_dir, files, profiles):
    args = ["docker", "compose", "--project-directory", str(app_dir), "--env-file", str(app_dir / ".env")]
    for filename in files:
        args += ["-f", str(app_dir / filename)]
    for profile in profiles:
        args += ["--profile", profile]
    return args


def containers(app_dir, project):
    ids = command(
        ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + project], directory=app_dir
    ).split()
    rows = json.loads(command(["docker", "inspect", *ids], directory=app_dir)) if ids else []
    if any((row["Config"].get("Labels") or {}).get("com.docker.compose.project") != project for row in rows):
        raise ValueError("Container ownership does not match the approved Compose project")
    return rows


def service(row):
    return (row["Config"].get("Labels") or {}).get("com.docker.compose.service")


def metadata_networks(config, chat, record):
    networks = {entry["name"]: entry for entry in config.get("networks", {}).values()}
    native = str(chat.get("docker_network") or "agnes-apps")
    runner = config["services"].get("apps-runner", {}).get("environment") or {}
    kai = runner.get("KAI_SANDBOX_NETWORK") or "agnes-kai-sandbox"
    required = {native, *(record or {}).get("metadata_networks", [])}
    if runner.get("KAI_SANDBOX_GATEWAY_KEY"):
        required.add(kai)
    selected = required | ({"agnes-apps", native + "-internal", "agnes-dataapps-internal", kai} & networks.keys())
    default = config.get("networks", {}).get("default", {}).get("name")
    if default in selected or any(
        name not in networks or networks[name].get("driver", "bridge") != "bridge" for name in selected
    ):
        raise ValueError("Sandbox metadata protection requires dedicated Compose bridge networks")
    return sorted(selected)


def restore_metadata_firewall(app_dir):
    path = app_dir / "runtime-control" / METADATA_POLICY
    trusted(path)
    policy = json.loads(path.read_text())
    subnets = policy.get("subnets")
    if policy.get("schema") != 1 or not isinstance(subnets, list) or not subnets:
        raise ValueError("Missing managed sandbox metadata firewall policy")
    parsed = [ipaddress.ip_network(value) for value in subnets]
    if any(network.prefixlen == 0 for network in parsed):
        raise ValueError("Metadata firewall cannot cover the default route")
    chain = "AGNES-METADATA"
    for version, binary in ((4, "iptables"), (6, "ip6tables")):
        networks = [network for network in parsed if network.version == version]
        prefix = [binary, "-w", "10", "-t", "raw"]
        if not networks:
            try:
                command([*prefix, "-S", chain], directory=app_dir)
            except (OSError, ValueError):
                continue
        targets = ["169.254.0.0/16"] if version == 4 else ["fe80::/10", "fd00:ec2::254/128", "fd20:ce::254/128"]
        rules = [f"-A {chain} -s {network} -d {target} -j DROP" for network in networks for target in targets]
        command(
            [binary + "-restore", "--wait", "10", "--noflush"],
            directory=app_dir,
            input_text="\n".join(["*raw", f":{chain} - [0:0]", f"-F {chain}", *rules, "COMMIT", ""]),
        )
        jump = ["PREROUTING", "-j", chain]
        try:
            command([*prefix, "-C", *jump], directory=app_dir)
        except ValueError:
            command([*prefix, "-I", *jump], directory=app_dir)
        command([*prefix, "-C", *jump], directory=app_dir)


def protect_metadata_before_start(plan, args):
    command(
        [*args, "create", *plan["record"]["selected_services"]],
        directory=plan["app_dir"],
        environment=plan["environment"],
        timeout=600,
    )
    names = plan["record"]["metadata_networks"]
    rows = json.loads(command(["docker", "network", "inspect", *names], directory=plan["app_dir"]))
    if {row["Name"] for row in rows} != set(names):
        raise ValueError("Managed sandbox networks are missing")
    subnets = set()
    for row in rows:
        entries = row.get("IPAM", {}).get("Config") or []
        if row.get("Driver") != "bridge" or not entries:
            raise ValueError("Sandbox metadata protection requires bridge subnets")
        for entry in entries:
            subnets.add(str(ipaddress.ip_network(entry["Subnet"])))
    atomic(plan["control"] / METADATA_POLICY, json.dumps({"schema": 1, "subnets": sorted(subnets)}) + "\n")
    restore_metadata_firewall(plan["app_dir"])


def prepare(
    app_dir,
    state_dir,
    image,
    *,
    docker_socket=Path("/var/run/docker.sock"),
    restoring=False,
    captured_ids=(),
    completing=False,
):
    control = app_dir / "runtime-control"
    if (control / PENDING).exists() and not completing:
        raise ValueError("An incomplete runtime transition requires operator recovery")
    record = read_record(app_dir, verify_files=restoring)
    if restoring and record is None:
        return None
    trusted(app_dir)
    legacy_env(app_dir / ".env")
    if not re.fullmatch(r"[^\s]+@sha256:[0-9a-f]{64}", image):
        raise ValueError("Use an immutable application image digest")
    chat, fingerprint = desired(state_dir)
    provider = chat["provider"]
    if restoring and (
        record["provider"] != provider
        or record["configuration_sha256"] != fingerprint
        or record["application_image"] != image
    ):
        raise ValueError("Pending runtime settings require an explicit maintenance reconciliation")
    env = dotenv(app_dir / ".env")
    files = compose_files(app_dir, env, record, provider)
    profiles = list(
        (record or {}).get("profiles", [value for value in env.get("COMPOSE_PROFILES", "").split(",") if value])
    )
    if all(
        path.is_file() and path.stat().st_size
        for path in (state_dir / "certs/fullchain.pem", state_dir / "certs/privkey.pem", app_dir / "Caddyfile")
    ):
        profiles.append("tls")
        if "docker-compose.tls.yml" not in files:
            files.append("docker-compose.tls.yml")
            trusted(app_dir / files[-1])
    legacy_profiles = (record or {}).get("legacy_profiles", list(profiles))
    if provider == "docker":
        profiles.append("apps")
        if chat.get("docker_egress_mode") == "allowlist":
            profiles.append("chat-docker-egress")
    elif record:
        profiles = list(legacy_profiles)
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in env
        and key
        not in {
            "COMPOSE_FILE",
            "COMPOSE_PROFILES",
            "COMPOSE_PROJECT_NAME",
            "APPS_RUNNER_TOKEN",
            "DOCKER_GID",
            "AGNES_INTERNAL_URL",
            "AGNES_CHAT_PROVIDER",
        }
    }
    config = json.loads(
        command(
            [*compose_args(app_dir, files, ["*"]), "config", "--format", "json"],
            directory=app_dir,
            environment=environment,
        )
    )
    project = config["name"]
    rows = containers(app_dir, project)
    captured = [row for row in rows if row["Id"] in captured_ids]
    if len(captured) != len(set(captured_ids)):
        raise ValueError("Captured writers are missing from the Compose project")
    services = config["services"]
    captured_services = {service(row) for row in captured}
    preserved_services = set((record or {}).get("selected_services", (record or {}).get("required_services", [])))
    selected_services = captured_services | preserved_services
    if provider == "docker":
        selected_services -= KAI_SERVICES
    profiles = list(dict.fromkeys(profiles))
    if not record:
        legacy_profiles = [
            value for value in profiles if value not in {"apps", "chat-docker-egress"} or value in legacy_profiles
        ]
    active = {
        name: entry
        for name, entry in services.items()
        if not entry.get("profiles") or set(entry["profiles"]) & set(profiles) or name in selected_services
    }
    roles = [
        name
        for name, entry in active.items()
        if name in {"app", "scheduler", "gateway", "worker"}
        or (entry.get("environment") or {}).get("AGNES_ROLE") in {"api", "gateway", "worker"}
    ]
    if not roles:
        raise ValueError("No application services found in the preserved Compose topology")
    updates = {
        "AGNES_CHAT_PROVIDER": provider,
        "COMPOSE_FILE": ":".join([*files, OVERLAY]),
        "COMPOSE_PROFILES": ",".join(profiles),
        "UPGRADE_MODE": "manual",
    }
    internal = (
        env.get("AGNES_INTERNAL_URL")
        or "http://"
        + next((name for name in roles if (services[name].get("environment") or {}).get("AGNES_ROLE") == "api"), "app")
        + ":8000"
    )
    host_files = list(files) + ["scripts/ops/agnes-chat-runtime-reconcile.py", "agnes-auto-upgrade.sh"]
    if provider == "docker":
        if "apps-runner" not in active:
            raise ValueError("The release lacks the apps-runner service")
        tag = chat.get("docker_image", "")
        if not re.fullmatch(r"agnes-chat-sandbox:native-[0-9a-f]{64}", tag):
            raise ValueError("A release-pinned native sandbox image is required")
        socket_info = docker_socket.stat()
        if not stat.S_ISSOCK(socket_info.st_mode):
            raise ValueError("The configured Docker socket is not a socket")
        updates.update(
            APPS_RUNNER_TOKEN=env.get("APPS_RUNNER_TOKEN") or secrets.token_hex(32),
            DOCKER_GID=str(socket_info.st_gid),
            AGNES_INTERNAL_URL=internal,
        )
        host_files.append("scripts/ops/agnes-native-runtime-bundle.py")
        metadata = json.loads(command(["docker", "image", "inspect", image], directory=app_dir))[0]
        if (metadata["Config"].get("Labels") or {}).get("agnes.native-runtime.bundle") != "1":
            raise ValueError("The selected release has no verified native sandbox bundle")
    overlay_services = {name: {"restart": entry.get("restart", "no")} for name, entry in active.items()}
    for name in roles:
        overlay_services[name].update(image=image, environment={"AGNES_CHAT_PROVIDER": provider})
        if provider == "docker":
            overlay_services[name]["environment"].update(
                AGNES_INTERNAL_URL=internal, APPS_RUNNER_TOKEN="${APPS_RUNNER_TOKEN}"
            )
    if provider == "docker":
        overlay_services["apps-runner"].update(
            image=image, environment={"KAI_SANDBOX_GATEWAY_KEY": "", "KAI_SANDBOX_WARM_POOL": "0"}
        )
    for name in host_files:
        trusted(app_dir / name)
    new_record = {
        "schema": 1,
        "provider": provider,
        "configuration_sha256": fingerprint,
        "application_image": image,
        "legacy_profiles": legacy_profiles,
        "profiles": profiles,
        "selected_services": sorted(active),
        "project": project,
        "state_dir": str(state_dir),
        "metadata_networks": metadata_networks(config, chat, record),
        "kai_overlay": (record or {}).get("kai_overlay", KAI_OVERLAY in env.get("COMPOSE_FILE", "").split(":")),
        "host_files": {name: digest(app_dir / name) for name in host_files},
        "final_overlay": {"services": overlay_services},
    }
    return {
        "app_dir": app_dir,
        "state_dir": state_dir,
        "control": control,
        "provider": provider,
        "image": image,
        "files": files,
        "profiles": profiles,
        "environment": environment,
        "updates": updates,
        "overlay": {"services": overlay_services},
        "record": new_record,
        "sandbox_tag": chat.get("docker_image"),
        "restoring": restoring,
        "captured": captured,
        "target_services": services,
        "rows": rows,
        "required_services": [
            service(row) for row in captured if service(row) in active and service(row) not in KAI_SERVICES
        ],
    }


def install(plan):
    app_dir = plan["app_dir"]
    if plan["provider"] == "docker":
        command(
            [
                sys.executable,
                str(app_dir / "scripts/ops/agnes-native-runtime-bundle.py"),
                plan["image"],
                plan["sandbox_tag"],
            ],
            directory=app_dir,
            timeout=900,
        )
    atomic(app_dir / OVERLAY, json.dumps(plan["overlay"], indent=2) + "\n")
    atomic(app_dir / ".env", update_env((app_dir / ".env").read_text(), plan["updates"]), 0o640, adopt_env=True)
    plan["record"]["host_files"][".env"] = digest(app_dir / ".env")
    args = compose_args(app_dir, [*plan["files"], OVERLAY], plan["profiles"])
    command([*args, "--profile", "*", "config", "--quiet"], directory=app_dir, environment=plan["environment"])
    return args


def disable_restart(plan, rows):
    for row in rows:
        command(["docker", "update", "--restart=no", row["Id"]], directory=plan["app_dir"])


def stop_kai(plan):
    rows = [row for row in containers(plan["app_dir"], plan["record"]["project"]) if service(row) in KAI_SERVICES]
    disable_restart(plan, rows)
    for row in rows:
        if row["State"].get("Running") or row["State"].get("Restarting"):
            command(["docker", "stop", "--time", "120", row["Id"]], directory=plan["app_dir"], timeout=150)


def healthy(plan):
    rows = containers(plan["app_dir"], plan["record"]["project"])
    if plan["provider"] == "docker" and any(
        service(row) in KAI_SERVICES
        and (
            row["State"].get("Running")
            or row["State"].get("Restarting")
            or row["HostConfig"]["RestartPolicy"]["Name"] != "no"
        )
        for row in rows
    ):
        raise ValueError("Kai containers remain enabled in the native topology")
    for name in plan["record"]["required_services"]:
        matching = [row for row in rows if service(row) == name]
        if not matching or any(
            not row["State"].get("Running") or row["State"].get("Health", {}).get("Status", "healthy") != "healthy"
            for row in matching
        ):
            raise ValueError("A required runtime service is not healthy: " + name)


def finish(plan):
    healthy(plan)
    record = plan["record"]
    command(["systemctl", "unmask", *record["boot_hold_units"]], directory=plan["app_dir"])
    command(["systemctl", "daemon-reload"], directory=plan["app_dir"])
    for unit in record["active_units"]:
        if unit not in [*record["boot_hold_units"], "agnes-state-applier.timer", "agnes-state-applier.service"]:
            command(["systemctl", "start", unit], directory=plan["app_dir"])
    for unit in record["boot_hold_units"]:
        if (
            command(["systemctl", "show", "--property=LoadState", "--value", unit], directory=plan["app_dir"]).strip()
            == "masked"
        ):
            raise ValueError("Maintenance boot holds remain masked")
    atomic(plan["app_dir"] / OVERLAY, json.dumps(record["final_overlay"], indent=2) + "\n")
    (plan["control"] / PENDING).unlink(missing_ok=True)
    for row in containers(plan["app_dir"], record["project"]):
        name = service(row)
        if name in record["final_overlay"]["services"] and not (
            record["provider"] == "docker" and name in KAI_SERVICES
        ):
            policy = record["final_overlay"]["services"][name]["restart"]
            command(["docker", "update", "--restart=" + policy, row["Id"]], directory=plan["app_dir"])
    for original in record.get("standalone_writers", []):
        current = json.loads(command(["docker", "inspect", original["Id"]], directory=plan["app_dir"]))[0]
        if current["Name"] != original["Name"] or current["Config"]["Image"] != original["Config"]["Image"]:
            raise ValueError("Standalone writer identity changed")
        if not current["State"].get("Running"):
            raise ValueError("Standalone writer stopped before finalization")
        policy = original["HostConfig"]["RestartPolicy"]
        value = policy["Name"]
        if value == "on-failure" and policy.get("MaximumRetryCount"):
            value += ":" + str(policy["MaximumRetryCount"])
        command(["docker", "update", "--restart=" + value, original["Id"]], directory=plan["app_dir"])
    return record


def validate_boot_installation(plan):
    for value in (
        plan["app_dir"],
        plan["state_dir"],
        plan["control"],
        plan["record"].get("data_root", str(plan["state_dir"].parent)),
    ):
        if not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(value)):
            raise ValueError("Systemd runtime paths must be absolute and contain no whitespace")
    configuration = load_runtime_tool(plan["app_dir"], "configure_runtime")
    configuration.validate_boot_hold_units(plan["record"]["boot_hold_units"])


def install_boot_units(plan):
    validate_boot_installation(plan)
    root = Path(plan.get("systemd_root", SYSTEMD_ROOT))
    app_dir, state_dir, control = plan["app_dir"], plan["state_dir"], plan["control"]
    data_root = plan["record"].get("data_root", str(state_dir.parent))
    for unit in [*plan["record"]["boot_hold_units"], "agnes-state-applier.service"]:
        if unit in {"docker.service", "docker.socket"}:
            continue
        atomic(
            root / (unit + ".d") / "80-agnes-chat-runtime.conf",
            "[Unit]\nRequiresMountsFor="
            + str(app_dir)
            + "\nConditionPathExists=!"
            + str(control / RECORD)
            + "\nConditionPathExists=!"
            + str(control / PENDING)
            + "\n",
            0o644,
        )
    helper = app_dir / "scripts/ops/agnes-chat-runtime-reconcile.py"
    unit = (
        "[Unit]\nDescription=Restore the reconciled Agnes chat runtime\nAfter=network-online.target docker.service\nWants=network-online.target\nRequires=docker.service\nPartOf=docker.service\nRequiresMountsFor="
        + str(app_dir)
        + " "
        + str(state_dir)
        + " "
        + data_root
        + "\nConditionPathExists="
        + str(control / RECORD)
        + "\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/bin/python3 "
        + str(helper)
        + " boot --app-dir "
        + str(app_dir)
        + "\n[Install]\nWantedBy=multi-user.target\n"
    )
    atomic(root / "agnes-chat-runtime-boot.service", unit, 0o644)
    atomic(
        root / "docker.service.d/80-agnes-metadata.conf",
        "[Unit]\nRequiresMountsFor="
        + str(app_dir)
        + "\n[Service]\nExecStartPre=/usr/bin/python3 "
        + str(helper)
        + " firewall --app-dir "
        + str(app_dir)
        + "\n",
        0o644,
    )
    command(["systemctl", "daemon-reload"], directory=app_dir)
    command(["systemctl", "enable", "agnes-chat-runtime-boot.service"], directory=app_dir)


def start_standalone(plan):
    for original in plan["record"].get("standalone_writers", []):
        current = json.loads(command(["docker", "inspect", original["Id"]], directory=plan["app_dir"]))[0]
        if current["Name"] != original["Name"] or current["Config"]["Image"] != original["Config"]["Image"]:
            raise ValueError("Standalone writer identity changed")
        if not current["State"].get("Running"):
            command(["docker", "start", original["Id"]], directory=plan["app_dir"])


def wait_healthy(plan):
    deadline = time.monotonic() + 180
    while True:
        try:
            healthy(plan)
            return
        except ValueError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def apply(plan, *, verify_stopped, before_transition=None):
    validate_boot_installation(plan)
    with plan.get("allocation_lock", nullcontext)():
        verify_stopped()
        if before_transition is not None:
            before_transition()
        app_dir, control = plan["app_dir"], plan["control"]
        control.mkdir(mode=0o700, exist_ok=True)
        trusted(control)
        recovery = control / ("recovery-" + uuid4().hex)
        recovery.mkdir(mode=0o700)
        for name in (".env", OVERLAY):
            if (app_dir / name).exists():
                atomic(recovery / name, (app_dir / name).read_text())
        plan["record"]["restart_policies"] = {row["Id"]: row["HostConfig"]["RestartPolicy"] for row in plan["rows"]}
        plan["record"]["required_services"] = list(
            dict.fromkeys(
                [
                    *plan["required_services"],
                    *[name for name, entry in plan["overlay"]["services"].items() if "image" in entry],
                ]
            )
        )
        pending = dict(plan["record"], recovery_directory=str(recovery), phase="starting")
        atomic(control / PENDING, json.dumps(pending) + "\n")
        disable_restart(plan, plan["captured"])
        upgrade = Path(plan.get("upgrade_path", UPGRADE_PATH))
        if upgrade.exists():
            trusted(upgrade)
            atomic(recovery / "agnes-auto-upgrade.sh", upgrade.read_text())
        atomic(upgrade, (app_dir / "agnes-auto-upgrade.sh").read_text(), 0o755)
        plan["overlay"] = json.loads(json.dumps(plan["overlay"]))
        for entry in plan["overlay"]["services"].values():
            entry["restart"] = "no"
        args = install(plan)
        if plan["provider"] == "docker":
            stop_kai(plan)
        protect_metadata_before_start(plan, args)
        install_boot_units(plan)
        command(
            [*args, "up", "-d", *plan["record"].get("selected_services", [])],
            directory=app_dir,
            environment=plan["environment"],
            timeout=600,
        )
        start_standalone(plan)
    wait_healthy(plan)
    atomic(control / RECORD, json.dumps(plan["record"], indent=2) + "\n")
    pending.update(plan["record"], phase="healthy")
    atomic(control / PENDING, json.dumps(pending) + "\n")
    return finish(plan)


def target_inventory(plan, rows, retired_names=()):
    projected = [dict(row, HostConfig=dict(row.get("HostConfig") or {})) for row in rows]
    targets = set(plan["record"]["selected_services"])
    services = plan["target_services"]
    pending = list(targets)
    while pending:
        name = pending.pop()
        for dependency in services[name].get("depends_on", {}):
            if dependency not in targets:
                targets.add(dependency)
                pending.append(dependency)
    if plan["provider"] == "docker" and targets & KAI_SERVICES:
        raise ValueError("Native target topology depends on Kai")
    names = {row["Name"].lstrip("/") for row in projected}
    for name in sorted(targets):
        entry = services[name]
        limits = entry.get("deploy", {}).get("resources", {}).get("limits", {})
        value = entry.get("mem_limit", limits.get("memory", 0))
        match = re.fullmatch(r"([1-9][0-9]*)([bkmgBKMG]?)(?:[bB])?", str(value))
        if match is None:
            raise ValueError("Target service requires an explicit positive memory limit: " + name)
        cap = int(match[1]) * 1024 ** {"": 0, "b": 0, "k": 1, "m": 2, "g": 3}[match[2].lower()]
        replicas = entry.get("scale", entry.get("deploy", {}).get("replicas", 1))
        if type(replicas) is not int or replicas < 1:
            raise ValueError("Target service requires a positive replica count: " + name)
        matching = [
            row
            for row in projected
            if service(row) == name
            and (row["Config"].get("Labels") or {}).get("com.docker.compose.project") == plan["record"]["project"]
        ]
        for row in matching:
            if row["Name"].lstrip("/") in retired_names:
                raise ValueError("Target service would restart an explicitly retired container")
            row["HostConfig"]["Memory"] = max(row["HostConfig"].get("Memory", 0), cap)
        for index in range(len(matching), replicas):
            identity = "agnes-planned-" + plan["record"]["project"] + "-" + name + "-" + str(index)
            if identity in names:
                raise ValueError("Planned target container identity collides with an observed container")
            names.add(identity)
            projected.append(
                {
                    "Name": "/" + identity,
                    "Config": {
                        "Labels": {
                            "com.docker.compose.project": plan["record"]["project"],
                            "com.docker.compose.service": name,
                        }
                    },
                    "HostConfig": {"Memory": cap, "RestartPolicy": {"Name": "no"}},
                    "State": {"Status": "created"},
                }
            )
    return projected


def load_runtime_tool(app_dir, name):
    module_path = app_dir / "native_runtime" / (name + ".py")
    trusted(module_path)
    sys.path.insert(0, str(module_path.parent))
    spec = importlib.util.spec_from_file_location("agnes_runtime_" + name, module_path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def load_maintenance(app_dir):
    return load_runtime_tool(app_dir, "maintenance")


def reconcile(*, maintenance_state, configuration, before_transition=None):
    if not maintenance_state.get("stopped") or maintenance_state.get("resumed"):
        raise ValueError("A stopped, unrestarted maintenance capture is required")
    if not maintenance_state.get("backups") or not all(
        row.get("restore_verified") for row in maintenance_state["backups"]
    ):
        raise ValueError("Restore-verified backups are required")
    if configuration["mode"] == "native" and (
        not maintenance_state.get("migration", {}).get("verified_complete")
        or not maintenance_state.get("runtime_settings_verified")
    ):
        raise ValueError("Verified complete migration and runtime settings are required")
    app_dir = Path(configuration.get("application_root", "/opt/agnes"))
    state_dir = Path(configuration.get("state_root", str(Path(configuration.get("data_root", "/data")) / "state")))
    maintenance = load_maintenance(app_dir)
    maintenance.PROJECT = configuration.get("compose_project", "agnes")
    maintenance.BOOT_HOLD = tuple(maintenance_state["boot_hold_units"])
    all_rows = {row["Id"]: row for row in maintenance.containers()}
    compose_ids, standalone = [], []
    owned = maintenance_state["scope"]["owned_container_ids"]
    for identity in maintenance_state["stopped_containers"]:
        row = all_rows[identity]
        owner = (row["Config"].get("Labels") or {}).get("com.docker.compose.project")
        if owner == maintenance.PROJECT:
            compose_ids.append(identity)
        elif (
            owner is None
            and owned.get(row["Name"].lstrip("/")) == identity
            and not row["Config"]["Image"].startswith("agnes-chat-sandbox:")
        ):
            standalone.append(row)
        else:
            raise ValueError("A stopped writer is not an approved standalone application")
    plan = prepare(app_dir, state_dir, configuration["application_image"], captured_ids=compose_ids)
    plan["captured"].extend(standalone)
    plan["rows"].extend(standalone)
    plan["record"]["standalone_writers"] = [
        {
            "Id": row["Id"],
            "Name": row["Name"],
            "Config": {"Image": row["Config"]["Image"]},
            "HostConfig": {"RestartPolicy": row["HostConfig"]["RestartPolicy"]},
        }
        for row in standalone
    ]
    expected = "docker" if configuration["mode"] == "native" else "kai-agent"
    if plan["provider"] != expected or plan["record"]["project"] != maintenance.PROJECT:
        raise ValueError("Runtime topology does not match the approved maintenance target")
    units = maintenance_state["boot_hold_units"]
    if not set(units) - {"docker.service", "docker.socket"}:
        raise ValueError("Identify the existing bootstrap service in boot_hold_units before switching")
    plan["record"].update(
        boot_hold_units=units,
        active_units=maintenance_state["active_units"],
        data_root=configuration.get("data_root", "/data"),
    )

    plan["record"]["memory_configuration"] = {
        key: configuration[key]
        for key in (
            "host_memory_bytes",
            "host_cpus",
            "sandbox_count",
            "sandbox_memory_bytes",
            "sandbox_cpus",
            "reserve_memory_bytes",
            "reserve_cpus",
        )
    }
    plan["record"]["memory_configuration"]["retired_container_names"] = configuration.get("retired_container_names", [])
    plan["allocation_lock"] = lambda: maintenance.memory_admission_lock(configuration)

    def verify_target():
        maintenance.assert_stopped(maintenance_state)
        verify_budget(plan, maintenance, configuration)

    return apply(plan, verify_stopped=verify_target, before_transition=before_transition)


def verify_budget(plan, maintenance, configuration, *, future_capacity=True):
    rows = maintenance.containers()
    retired = configuration.get("retired_container_names", [])
    if not future_capacity:
        observed = {row["Name"].lstrip("/") for row in rows}
        retired = [name for name in retired if name in observed]
        maintenance.validate_retired_containers(rows, retired)
    projected = target_inventory(plan, rows, retired)
    info = json.loads(maintenance.run(["docker", "info", "--format", "{{json .}} "]))
    if future_capacity:
        maintenance.live_switch_budget(projected, info, configuration)
        return
    if info["MemTotal"] != configuration["host_memory_bytes"] or info["NCPU"] != configuration["host_cpus"]:
        raise ValueError("The current host differs from the rehearsed resources")
    caps = [row.get("HostConfig", {}).get("Memory", 0) for row in projected if row["Name"].lstrip("/") not in retired]
    caps.append(configuration["reserve_memory_bytes"])
    if any(type(cap) is not int or cap <= 0 for cap in caps):
        raise ValueError("Every planned container and host reserve must have a positive memory cap")
    if sum(caps) > info["MemTotal"]:
        raise ValueError("Planned container caps and host reserve exceed host RAM")


def start_recorded_runtime(plan, args, *, restore_standalone=False):
    configuration = plan["record"].get("memory_configuration")
    maintenance = load_maintenance(plan["app_dir"]) if configuration is not None else None
    if configuration is not None:
        configuration = dict(configuration, state_root=plan["record"]["state_dir"])
    allocation_lock = maintenance.memory_admission_lock(configuration) if maintenance else nullcontext()
    with allocation_lock:
        if maintenance is not None:
            verify_budget(plan, maintenance, configuration, future_capacity=False)
        if plan["provider"] == "docker":
            stop_kai(plan)
        protect_metadata_before_start(plan, args)
        command(
            [*args, "up", "-d", *plan["record"].get("selected_services", [])],
            directory=plan["app_dir"],
            environment=plan["environment"],
            timeout=600,
        )
        if restore_standalone:
            start_standalone(plan)
    wait_healthy(plan)


def boot(app_dir, *, finalize=False, docker_socket=Path("/var/run/docker.sock")):
    record = read_record(app_dir)
    if record is None:
        raise ValueError("No completed runtime transition is available")
    control = app_dir / "runtime-control"
    if finalize:
        if (control / PENDING).exists():
            trusted(control / PENDING)
            pending = json.loads((control / PENDING).read_text())
            if pending.get("phase") != "healthy" or any(pending.get(key) != value for key, value in record.items()):
                raise ValueError("Only a completed healthy transition may be finalized")
        command(["systemctl", "unmask", "docker.service", "docker.socket"], directory=app_dir)
        command(["systemctl", "start", "docker.service"], directory=app_dir)
        plan = prepare(
            app_dir,
            Path(record["state_dir"]),
            record["application_image"],
            docker_socket=docker_socket,
            restoring=True,
            completing=True,
        )
        plan["record"] = record
        plan["overlay"] = json.loads(json.dumps(record["final_overlay"]))
        for entry in plan["overlay"]["services"].values():
            entry["restart"] = "no"
        args = install(plan)
        start_recorded_runtime(plan, args, restore_standalone=True)
        return finish(plan)
    plan = prepare(
        app_dir, Path(record["state_dir"]), record["application_image"], docker_socket=docker_socket, restoring=True
    )
    plan["record"] = record
    args = install(plan)
    start_recorded_runtime(plan, args)
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prepare or restore a controlled host chat-runtime reconciliation")
    parser.add_argument("action", choices=["prepare", "boot", "finalize", "firewall"])
    parser.add_argument("--app-dir", type=Path, default=Path("/opt/agnes"))
    parser.add_argument("--state-dir", type=Path, default=Path("/data/state"))
    parser.add_argument("--image")
    parser.add_argument("--docker-socket", type=Path, default=Path("/var/run/docker.sock"))
    args = parser.parse_args(argv)
    try:
        if os.geteuid() != ROOT_UID:
            raise ValueError("Host runtime reconciliation requires root")
        if args.action == "firewall":
            restore_metadata_firewall(args.app_dir)
            return 0
        if args.action in {"boot", "finalize"}:
            record = boot(args.app_dir, finalize=args.action == "finalize", docker_socket=args.docker_socket)
            print(json.dumps({"reconciled": True, "provider": record["provider"]}))
            return 0
        if not args.image:
            raise ValueError("An application image is required")
        plan = prepare(args.app_dir, args.state_dir, args.image, docker_socket=args.docker_socket)
        print(
            json.dumps(
                {
                    "provider": plan["provider"],
                    "application_image": args.image,
                    "compose_files": [*plan["files"], OVERLAY],
                    "changes_applied": False,
                }
            )
        )
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        print("Runtime reconciliation refused: " + str(exc), file=sys.stderr)
        return 78


if __name__ == "__main__":
    raise SystemExit(main())
