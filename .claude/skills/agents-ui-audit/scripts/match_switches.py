from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from app.switches import SWITCHES

MISSING = object()


def dig(sections: dict, keys: tuple[str, ...]) -> Any:
    node: Any = sections
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return MISSING
        node = node[key]
    return node


def wanted(config: dict) -> dict[str, Any]:
    flags = {f["name"]: f for f in config["feature_flags"]}
    sections = config.get("sections") or {}
    out: dict[str, Any] = {}
    for switch in SWITCHES:
        flag = flags.get(switch.name)
        if flag is None:
            continue
        if switch.kind == "bool":
            out[switch.name] = bool(flag["effective"])
        elif flag.get("source") == "config":
            value = dig(sections, switch.config_keys)
            if value is not MISSING:
                out[switch.name] = value
    return out


def overlay(config: dict) -> dict:
    values = wanted(config)
    tree: dict = {}
    for switch in SWITCHES:
        if switch.name not in values or values[switch.name] == switch.default:
            continue
        node = tree
        for key in switch.config_keys[:-1]:
            node = node.setdefault(key, {})
        node[switch.config_keys[-1]] = values[switch.name]
    return tree


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Write a live overlay whose switches match a reference instance, or compare two instances."
    )
    parser.add_argument("reference", type=Path, help="GET /api/admin/server-config of the instance to match, as JSON")
    parser.add_argument("--out", type=Path, help="overlay to write, <run dir>/state/data/state/instance.yaml")
    parser.add_argument("--check", type=Path, help="GET /api/admin/server-config of the local instance, as JSON")
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    if args.check:
        ref = wanted(reference)
        local = wanted(json.loads(args.check.read_text(encoding="utf-8")))
        diffs = sorted(name for name in ref.keys() | local.keys() if ref.get(name) != local.get(name))
        for name in diffs:
            print(f"{name}: reference={ref.get(name)!r} local={local.get(name)!r}")
        print(f"{len(diffs)} differences")
        return 1 if diffs else 0
    if not args.out:
        parser.error("--out or --check is required")
    tree = overlay(reference)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(yaml.safe_dump(tree, sort_keys=True), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
