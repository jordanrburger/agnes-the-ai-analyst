#!/usr/bin/env python3

from __future__ import annotations

import argparse
import importlib.util
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

EXIT_OK = 0
EXIT_UNREADABLE = 2
TESTS_PREFIX = "tests/remote/"
MODULE_NAME = "rc_junit_tools_summarize"


def _load_summarizer() -> ModuleType:
    spec = importlib.util.spec_from_file_location(MODULE_NAME, Path(__file__).with_name("summarize_junit.py"))
    if spec is None or spec.loader is None:
        raise ImportError("summarize_junit.py not found next to junit_tools.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


summ = _load_summarizer()


def failed_node_ids(paths: Sequence[Path]) -> list[str]:
    seen: dict[str, None] = {}
    for case in summ.parse_junit_files(paths):
        if case.outcome == "failed":
            seen.setdefault(TESTS_PREFIX + case.node_id, None)
    return list(seen)


def merge(paths: Sequence[Path], out: Path) -> int:
    suite = ET.Element("testsuite", {"name": "rc-regression"})
    count = 0
    for path in paths:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError) as exc:
            raise summ.InputError(f"{path}: not readable junit XML ({type(exc).__name__})") from exc
        for testcase in root.iter("testcase"):
            suite.append(testcase)
            count += 1
    suite.set("tests", str(count))
    document = ET.Element("testsuites")
    document.append(suite)
    ET.ElementTree(document).write(out, encoding="utf-8", xml_declaration=True)
    return count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Helpers over pytest junit files. 'failed' prints the pytest node id (tests/remote/...) of every "
            "failed or errored test, one per line, without repeats. 'merge' writes the test cases of every "
            "input into one junit file. Exit 2 when an input is unreadable."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)
    failed = sub.add_parser("failed")
    failed.add_argument("junit", nargs="+", type=Path)
    merged = sub.add_parser("merge")
    merged.add_argument("--out", required=True, type=Path)
    merged.add_argument("junit", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "failed":
            for node_id in failed_node_ids(args.junit):
                print(node_id)
        else:
            merge(args.junit, args.out)
    except summ.InputError as exc:
        print(f"junit_tools: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
