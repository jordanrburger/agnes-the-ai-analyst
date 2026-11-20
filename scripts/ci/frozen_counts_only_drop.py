#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

Counts = dict[str, dict[str, int]]


def load(path: Path) -> Counts:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected an object of kinds")
    for kind, files in data.items():
        if not isinstance(files, dict):
            raise ValueError(f"{path}: {kind!r} is not an object of files")
        for file, count in files.items():
            if type(count) is not int or count < 0:
                raise ValueError(f"{path}: {kind!r} {file!r} has count {count!r}")
    return data


def raised(before: Counts, after: Counts) -> list[str]:
    problems = [f"{kind!r}: kind added" for kind in sorted(after.keys() - before.keys())]
    problems += [f"{kind!r}: kind removed" for kind in sorted(before.keys() - after.keys())]
    for kind in sorted(after.keys() & before.keys()):
        for file, count in sorted(after[kind].items()):
            was = before[kind].get(file, 0)
            if count > was:
                problems.append(f"{kind!r} {file!r}: {was} -> {count}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Accept a change to the frozen test-value counts only when no count rises."
    )
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        problems = raised(load(args.before), load(args.after))
    except (OSError, ValueError) as error:
        print(f"::error title=Frozen counts::{error!r}")
        return 1
    for problem in problems:
        print(f"::error title=Frozen counts::{problem} raises frozen debt")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
