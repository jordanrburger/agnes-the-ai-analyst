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


def value_of(switch, flag: dict, sections: dict) -> Any:
    if switch.kind == "bool":
        return bool(flag["effective"])
    if "value_label" in flag:
        label = flag["value_label"]
        return int(label) if switch.kind == "int" else label
    value = dig(sections, switch.config_keys)
    return switch.default if value is MISSING else value


def resolved(config: dict) -> dict[str, tuple[Any, str]]:
    flags = {f["name"]: f for f in config["feature_flags"]}
    sections = config.get("sections") or {}
    return {
        switch.name: (value_of(switch, flags[switch.name], sections), flags[switch.name].get("source", "default"))
        for switch in SWITCHES
        if switch.name in flags
    }


def inventory(config: dict) -> dict[str, tuple[Any, str]]:
    return {
        f["name"]: (f["value_label"] if "value_label" in f else bool(f["effective"]), f.get("source", "default"))
        for f in config["feature_flags"]
    }


def overlay(config: dict) -> dict:
    values = resolved(config)
    tree: dict = {}
    for switch in SWITCHES:
        if switch.name not in values:
            continue
        value, source = values[switch.name]
        if value == switch.default and source == "default":
            continue
        node = tree
        for key in switch.config_keys[:-1]:
            node = node.setdefault(key, {})
        node[switch.config_keys[-1]] = value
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
        ref = inventory(reference)
        local = inventory(json.loads(args.check.read_text(encoding="utf-8")))
        shared = sorted(name for name in ref.keys() & local.keys() if ref[name][0] != local[name][0])
        one_sided = sorted(ref.keys() ^ local.keys())
        for name in shared:
            print(f"{name}: reference={ref[name][0]!r} local={local[name][0]!r} (local source: {local[name][1]})")
        for name in one_sided:
            print(f"{name}: only on the {'reference' if name in ref else 'local instance'}")
        print(f"{len(shared)} differences, {len(one_sided)} switches on one side only")
        return 1 if shared or one_sided else 0
    if not args.out:
        parser.error("--out or --check is required")
    tree = overlay(reference)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(yaml.safe_dump(tree, sort_keys=True), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
