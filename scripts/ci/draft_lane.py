#!/usr/bin/env python3

from __future__ import annotations

import argparse
import sys

from scripts.ci.ci_scope import FULL, IMPACTED, SAMPLE

NARROWABLE = (FULL, IMPACTED, SAMPLE)


def parse(text: str) -> tuple[dict[str, str], list[str]]:
    values: dict[str, str] = {}
    notes: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            notes.append(line)
        elif "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values, notes


def narrow(values: dict[str, str]) -> dict[str, str]:
    if values.get("scope") not in NARROWABLE:
        return values
    narrowed = dict(values)
    narrowed["tests"] = ""
    narrowed["main_groups"] = "[]"
    narrowed["pg_groups"] = "[]"
    narrowed["web"] = "false"
    narrowed["light"] = "true"
    return narrowed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Narrow a pull request CI scope to the light lane a draft runs.")
    parser.parse_args(argv)
    values, notes = parse(sys.stdin.read())
    narrowed = narrow(values)
    for key, value in narrowed.items():
        print(f"{key}={value}")
    for note in notes:
        print(note)
    if narrowed is not values:
        print(
            "# draft pull request: lint and the guards lane only, no test shards and no web checks; "
            "ready for review runs the full pull-request lane"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
