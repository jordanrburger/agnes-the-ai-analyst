from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path


def runtime_patch(sandbox_tag, count, memory, cpus, egress_mode="none", reserve_memory_bytes=0, provider="docker"):
    if provider not in {"docker", "kai-agent"}:
        raise ValueError("Unknown runtime provider")
    if not re.fullmatch(r"agnes-chat-sandbox:native-[a-f0-9]{64}", sandbox_tag):
        raise ValueError("Expected a release-bound sandbox image")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("Sandbox count must be an explicit positive integer")
    if not re.fullmatch(r"[1-9][0-9]*(?:[bkmgBKMG])?", memory):
        raise ValueError("Expected a positive Docker memory limit")
    if not math.isfinite(cpus) or cpus <= 0:
        raise ValueError("Sandbox CPU allocation must be positive")
    if egress_mode not in {"none", "allowlist", "open"}:
        raise ValueError("Unknown sandbox egress mode")
    if isinstance(reserve_memory_bytes, bool) or reserve_memory_bytes <= 0:
        raise ValueError("An explicit positive host memory reserve is required")
    return {
        "data_apps": {"host_memory_reserve_bytes": reserve_memory_bytes},
        "chat": {
            "provider": provider,
            "docker_image": sandbox_tag,
            "docker_mem_limit": memory,
            "docker_cpus": cpus,
            "docker_max_total_sandboxes": count,
            "docker_egress_mode": egress_mode,
        },
    }


def verify_settings(patch, overlay):
    if any(
        overlay.get(section, {}).get(key) != value for section, values in patch.items() for key, value in values.items()
    ):
        raise ValueError("Apply the runtime patch through agnes admin config apply before maintenance")
    return {"runtime_settings_verified": True, "sandbox_count": patch["chat"]["docker_max_total_sandboxes"]}


def validate_boot_hold_units(units):
    if not isinstance(units, (list, tuple)) or any(
        not isinstance(unit, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]*\.(?:service|socket|timer)", unit)
        for unit in units
    ):
        raise ValueError("Boot holds require explicit systemd service, socket or timer names")


def workspace_migration_mode(configuration):
    mode = configuration.get("workspace_migration", "offline")
    if mode not in ("offline", "background") or configuration.get("mode") not in ("kai", "native"):
        raise ValueError("Expected an explicit supported workspace migration mode")
    if mode == "background" and configuration["mode"] != "native":
        raise ValueError("Background migration is only supported for a native cutover")
    return mode


def configuration(
    release,
    tag,
    mode,
    *,
    instance,
    boot_hold_units,
    sandbox_count,
    sandbox_memory_bytes,
    sandbox_cpus,
    host_memory_bytes,
    host_cpus,
    reserve_memory_bytes,
    reserve_cpus,
    host_file_sha256,
    dedicated_host,
    owned_container_names,
    maintenance_memory_bytes,
    maintenance_cpus,
    capture_root="/opt/agnes/native-rollouts",
    background=False,
):
    if type(background) is not bool:
        raise ValueError("Background migration requires an explicit boolean")
    migration_mode = workspace_migration_mode(
        {"mode": mode, "workspace_migration": "background" if background else "offline"}
    )
    if any(
        not re.fullmatch(r"[0-9a-f]{64}", host_file_sha256.get(name, ""))
        for name in ("docker-compose.host-mount.yml", "docker-compose.kai-agent.yml")
    ):
        raise ValueError("Reviewed generated compose hashes are required")
    if dedicated_host is not True:
        raise ValueError("Global Docker holds require explicit dedicated-host acknowledgement")
    if not all(math.isfinite(value) and value > 0 for value in (maintenance_memory_bytes, maintenance_cpus)):
        raise ValueError("Explicit positive maintenance resource caps are required")
    if not isinstance(owned_container_names, list) or any(
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) for name in owned_container_names
    ):
        raise ValueError("Owned containers require exact reviewed names")
    if (
        not Path(capture_root).is_absolute()
        or ".." in Path(capture_root).parts
        or Path(capture_root).is_relative_to("/data")
    ):
        raise ValueError("Capture root must be an absolute trusted host directory")
    if mode not in {"kai", "native"}:
        raise ValueError("Expected kai or native rollout mode")
    if not re.fullmatch(r"native-runtime-[0-9]+-[0-9]+", tag):
        raise ValueError("Expected a native runtime release variant tag")
    image = release["application_image"]
    if not re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", image):
        raise ValueError("An immutable application variant is required")
    if release.get("base_application_image") == image or not release.get("base_application_image"):
        raise ValueError("Expected a published bundled application variant")
    if not re.fullmatch(r"agnes-chat-sandbox:native-[0-9a-f]{64}", release["sandbox_tag"]):
        raise ValueError("Expected a verified sandbox tag")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", instance):
        raise ValueError("An explicit instance identity is required")
    validate_boot_hold_units(boot_hold_units)
    resources = (sandbox_memory_bytes, sandbox_cpus, host_memory_bytes, host_cpus, reserve_memory_bytes, reserve_cpus)
    if (
        type(sandbox_count) is not int
        or sandbox_count < 1
        or not all(not isinstance(value, bool) and math.isfinite(value) and value > 0 for value in resources)
    ):
        raise ValueError("Explicit positive sandbox and host resources are required")
    return {
        "format": 1,
        "host_file_sha256": host_file_sha256,
        "dedicated_host": dedicated_host,
        "owned_container_names": owned_container_names,
        "maintenance_memory_bytes": maintenance_memory_bytes,
        "maintenance_cpus": maintenance_cpus,
        "capture_root": capture_root,
        "instance": instance,
        "mode": mode,
        "workspace_migration": migration_mode,
        "image_tag": tag + "@" + image.split("@", 1)[1],
        "application_image": image,
        "application_revision": release["application_revision"],
        "sandbox_tag": release["sandbox_tag"],
        "sandbox_config_digest": release["sandbox_config_digest"],
        "sandbox_archive_sha256": release["sandbox_archive_sha256"],
        "sandbox_count": sandbox_count,
        "sandbox_memory_bytes": sandbox_memory_bytes,
        "sandbox_cpus": sandbox_cpus,
        "host_memory_bytes": host_memory_bytes,
        "host_cpus": host_cpus,
        "reserve_memory_bytes": reserve_memory_bytes,
        "reserve_cpus": reserve_cpus,
        "retired_container_names": [],
        "boot_hold_units": boot_hold_units,
    }


def descriptor_main(arguments):
    parser = argparse.ArgumentParser(description="Generate a portable release-bound migration descriptor")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--boot-hold-unit", action="append", default=[])
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--mode", choices=["kai", "native"], required=True)
    parser.add_argument(
        "--background", action="store_true", help="Allow native startup before old chats are imported; old chats wait"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sandbox-count", type=int, required=True)
    parser.add_argument("--sandbox-memory-bytes", type=int, required=True)
    parser.add_argument("--sandbox-cpus", type=float, required=True)
    parser.add_argument("--host-memory-bytes", type=int, required=True)
    parser.add_argument("--host-cpus", type=int, required=True)
    parser.add_argument("--reserve-memory-bytes", type=int, required=True)
    parser.add_argument("--reserve-cpus", type=float, required=True)
    parser.add_argument("--host-file-sha256", type=Path, required=True)
    parser.add_argument("--dedicated-host", action="store_true", required=True)
    parser.add_argument("--owned-container", action="append", default=[])
    parser.add_argument("--maintenance-memory-bytes", type=int, required=True)
    parser.add_argument("--maintenance-cpus", type=float, required=True)
    parser.add_argument("--capture-root", default="/opt/agnes/native-rollouts")
    args = parser.parse_args(arguments)
    result = configuration(
        json.loads(args.release.read_text()),
        args.tag,
        args.mode,
        instance=args.instance,
        boot_hold_units=args.boot_hold_unit,
        sandbox_count=args.sandbox_count,
        sandbox_memory_bytes=args.sandbox_memory_bytes,
        sandbox_cpus=args.sandbox_cpus,
        host_memory_bytes=args.host_memory_bytes,
        host_cpus=args.host_cpus,
        reserve_memory_bytes=args.reserve_memory_bytes,
        reserve_cpus=args.reserve_cpus,
        host_file_sha256=json.loads(args.host_file_sha256.read_text()),
        dedicated_host=args.dedicated_host,
        owned_container_names=args.owned_container,
        maintenance_memory_bytes=args.maintenance_memory_bytes,
        maintenance_cpus=args.maintenance_cpus,
        capture_root=args.capture_root,
        background=args.background,
    )
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps(result))


def main():
    if sys.argv[1:2] == ["descriptor"]:
        descriptor_main(sys.argv[2:])
        return

    parser = argparse.ArgumentParser(
        description="Emit a runtime YAML patch for agnes admin config apply, or verify its persisted settings"
    )
    parser.add_argument("--provider", choices=["docker", "kai-agent"], default="docker")
    parser.add_argument("--sandbox-tag", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--memory", required=True)
    parser.add_argument("--cpus", type=float, required=True)
    parser.add_argument("--egress-mode", default="none", choices=["none", "allowlist", "open"])
    parser.add_argument("--reserve-memory-bytes", type=int, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    patch = runtime_patch(
        args.sandbox_tag, args.count, args.memory, args.cpus, args.egress_mode, args.reserve_memory_bytes, args.provider
    )
    if args.verify:
        import yaml

        from app.secrets import _state_dir

        overlay = yaml.safe_load((_state_dir() / "instance.yaml").read_text()) or {}
        print(json.dumps(verify_settings(patch, overlay)))
    else:
        print(json.dumps(patch, indent=2))


if __name__ == "__main__":
    main()
