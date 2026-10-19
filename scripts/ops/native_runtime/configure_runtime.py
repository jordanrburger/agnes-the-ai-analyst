from __future__ import annotations

import argparse
import json
import math
import re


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


def main():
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
